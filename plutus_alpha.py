#!/usr/bin/env python3
"""
Plutus Alpha — Crypto Trading Tool
Mean Reversion Strategy with DuckDB logging and 2% risk management.

Usage:
    python3 plutus_alpha.py --mode paper --pair BTC/USDT
    python3 plutus_alpha.py --mode live --pair ETH/USDT
    python3 plutus_alpha.py --mode backtest --pair BTC/USDT --days 30
    python3 plutus_alpha.py --mode monitor  # continuous monitoring loop
"""

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import ccxt
import duckdb
import pandas as pd

# ── Configuration ──────────────────────────────────────────────────────────────

BOT_DIR = Path("/home/vladni/trading-bot")
DB_PATH = BOT_DIR / "plutus_alpha.duckdb"
LOG_DIR = BOT_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

# Risk management
MAX_RISK_PER_TRADE = 0.02  # 2% of total balance
LOOKBACK_PERIODS = 20      # 20-period MA
STD_DEV_MULTIPLIER = 2.0   # 2 standard deviations
TIMEFRAME = "1h"           # 1-hour candles
CANDLE_LIMIT = 200         # How many candles to fetch

# Exchange config
EXCHANGE_ID = "binance"
EXCHANGE_CONFIG = {
    "apiKey": os.environ.get("BINANCE_API_KEY", ""),
    "secret": os.environ.get("BINANCE_API_SECRET", ""),
    "options": {"defaultType": "spot"},
    "enableRateLimit": True,
}

# ── DuckDB Schema ──────────────────────────────────────────────────────────────

SCHEMA_SQL = """
-- Trade log: every action the bot takes
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    pair VARCHAR NOT NULL,
    action VARCHAR NOT NULL,          -- BUY, SELL, HOLD, SKIP
    entry_price DOUBLE,
    exit_price DOUBLE,
    quantity DOUBLE,
    cost DOUBLE,                      -- total cost in quote currency
    pnl DOUBLE,                       -- profit/loss for this trade
    pnl_pct DOUBLE,                   -- P&L as percentage
    balance_before DOUBLE,
    balance_after DOUBLE,
    reasoning_hash VARCHAR,           -- SHA256 of the reasoning JSON
    reasoning_json VARCHAR,           -- full reasoning as JSON
    signal_strength DOUBLE,           -- how strong the signal was (0-1)
    ma20 DOUBLE,                      -- 20-period MA at time of trade
    std_dev DOUBLE,                   -- standard deviation at time of trade
    price_vs_ma_pct DOUBLE,           -- how far price was from MA (%)
    mode VARCHAR DEFAULT 'paper',     -- paper or live
    exchange VARCHAR DEFAULT 'binance',
    order_id VARCHAR,                 -- exchange order ID if applicable
    status VARCHAR DEFAULT 'pending', -- pending, filled, failed, cancelled
    error_msg VARCHAR                 -- error message if failed
);

-- Bot state: tracks the bot's "memory" between runs
CREATE TABLE IF NOT EXISTS bot_state (
    key VARCHAR PRIMARY KEY,
    value VARCHAR,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Performance summary: materialized view refreshed on demand
CREATE TABLE IF NOT EXISTS performance_log (
    id INTEGER PRIMARY KEY,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    total_trades INTEGER,
    winning_trades INTEGER,
    losing_trades INTEGER,
    total_pnl DOUBLE,
    max_drawdown_pct DOUBLE,
    win_rate DOUBLE,
    avg_pnl_per_trade DOUBLE,
    consecutive_losses INTEGER,
    last_3_trades_result VARCHAR,     -- e.g. "W,L,L"
    should_pause BOOLEAN DEFAULT FALSE,
    pause_reason VARCHAR
);

-- Create sequences if they don't exist
CREATE SEQUENCE IF NOT EXISTS trades_id_seq START 1;
CREATE SEQUENCE IF NOT EXISTS perf_id_seq START 1;
"""

# ── Database Functions ─────────────────────────────────────────────────────────

def init_db() -> duckdb.DuckDBPyConnection:
    """Initialize DuckDB with schema."""
    conn = duckdb.connect(str(DB_PATH), read_only=False)
    conn.execute(SCHEMA_SQL)
    return conn

def log_trade(conn: duckdb.DuckDBPyConnection, trade_data: dict):
    """Log a trade to DuckDB."""
    columns = ", ".join(trade_data.keys())
    placeholders = ", ".join(["?"] * len(trade_data))
    sql = f"INSERT INTO trades ({columns}) VALUES ({placeholders})"
    conn.execute(sql, list(trade_data.values()))

def get_last_n_trades(conn: duckdb.DuckDBPyConnection, n: int = 10) -> list:
    """Get the last N trades."""
    result = conn.execute(
        f"""SELECT * FROM trades 
        WHERE action IN ('BUY','SELL') AND status = 'filled'
        ORDER BY timestamp DESC LIMIT {n}"""
    ).fetchall()
    columns = ["id","timestamp","pair","action","entry_price","exit_price",
               "quantity","cost","pnl","pnl_pct","balance_before","balance_after",
               "reasoning_hash","reasoning_json","signal_strength","ma20","std_dev",
               "price_vs_ma_pct","mode","exchange","order_id","status","error_msg"]
    return [dict(zip(columns, row)) for row in result]

def check_loss_streak(conn: duckdb.DuckDBPyConnection, threshold: int = 3) -> tuple:
    """
    Check if the last N trades were all losses.
    Returns (should_pause: bool, reason: str, last_3: list)
    """
    trades = get_last_n_trades(conn, threshold)
    if len(trades) < threshold:
        return False, "", trades
    
    recent = trades[:threshold]
    all_losses = all(t["pnl"] is not None and t["pnl"] < 0 for t in recent)
    
    if all_losses:
        reason = f"Last {threshold} trades were all losses. Pausing 24h for safety."
        return True, reason, recent
    
    return False, "", recent

def get_trade_stats(conn: duckdb.DuckDBPyConnection) -> dict:
    """Get aggregate trade statistics."""
    result = conn.execute("""
        SELECT 
            COUNT(*) as total,
            COALESCE(SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END), 0) as wins,
            COALESCE(SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END), 0) as losses,
            COALESCE(SUM(pnl), 0) as total_pnl,
            COALESCE(AVG(pnl), 0) as avg_pnl
        FROM trades 
        WHERE action IN ('BUY','SELL') AND status = 'filled' AND pnl IS NOT NULL
    """).fetchone()
    
    total, wins, losses, total_pnl, avg_pnl = result
    win_rate = (wins / (wins + losses) * 100) if (wins + losses) > 0 else 0
    
    return {
        "total_trades": total or 0,
        "wins": wins or 0,
        "losses": losses or 0,
        "total_pnl": total_pnl or 0,
        "avg_pnl": avg_pnl or 0,
        "win_rate": round(win_rate, 1),
    }

def get_open_positions(conn: duckdb.DuckDBPyConnection) -> dict:
    """Get currently open positions from trade history.
    Returns dict of {symbol: quantity} for positions with more buys than sells."""
    result = conn.execute("""
        SELECT pair, 
               SUM(CASE WHEN action = 'BUY' THEN quantity ELSE 0 END) as bought,
               SUM(CASE WHEN action = 'SELL' THEN quantity ELSE 0 END) as sold
        FROM trades 
        WHERE action IN ('BUY', 'SELL') AND status IN ('filled', 'simulated')
        GROUP BY pair
    """).fetchall()
    
    positions = {}
    for pair, bought, sold in result:
        net = (bought or 0) - (sold or 0)
        if net > 0:
            positions[pair] = net
    return positions


def set_bot_state(conn: duckdb.DuckDBPyConnection, key: str, value: str):
    """Set a bot state value."""
    conn.execute("""
        INSERT INTO bot_state (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
    """, [key, value])

def get_bot_state(conn: duckdb.DuckDBPyConnection, key: str) -> str:
    """Get a bot state value."""
    result = conn.execute(
        "SELECT value FROM bot_state WHERE key = ?", [key]
    ).fetchone()
    return result[0] if result else None

# ── Exchange Functions ─────────────────────────────────────────────────────────

def create_exchange() -> ccxt.Exchange:
    """Create and configure the exchange."""
    exchange_class = getattr(ccxt, EXCHANGE_ID)
    exchange = exchange_class(EXCHANGE_CONFIG)
    
    # Enable sandbox/testnet if no API keys
    if not EXCHANGE_CONFIG["apiKey"]:
        print("⚠️  No API keys found. Running in read-only / paper mode.")
        exchange.set_sandbox_mode(True)
    
    return exchange

def fetch_ohlcv(exchange: ccxt.Exchange, symbol: str, limit: int = CANDLE_LIMIT) -> pd.DataFrame:
    """Fetch OHLCV data and return as DataFrame."""
    ohlcv = exchange.fetch_ohlcv(symbol, TIMEFRAME, limit=limit)
    df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    return df

def get_balance(exchange: ccxt.Exchange, currency: str = "USDT") -> float:
    """Get available balance for a currency."""
    try:
        balance = exchange.fetch_balance()
        return float(balance["free"].get(currency, 0))
    except Exception as e:
        print(f"⚠️  Could not fetch balance: {e}")
        return 0.0

# ── Strategy: Mean Reversion ───────────────────────────────────────────────────

def calculate_signals(df: pd.DataFrame) -> pd.DataFrame:
    """
    Mean Reversion Strategy:
    - Calculate 20-period MA
    - Calculate 20-period standard deviation
    - If price < MA - 2*STD → BUY signal (price is oversold)
    - If price > MA + 2*STD → SELL signal (price is overbought)
    """
    df = df.copy()
    df["ma20"] = df["close"].rolling(window=LOOKBACK_PERIODS).mean()
    df["std_dev"] = df["close"].rolling(window=LOOKBACK_PERIODS).std()
    df["lower_band"] = df["ma20"] - (STD_DEV_MULTIPLIER * df["std_dev"])
    df["upper_band"] = df["ma20"] + (STD_DEV_MULTIPLIER * df["std_dev"])
    df["price_vs_ma_pct"] = ((df["close"] - df["ma20"]) / df["ma20"]) * 100
    
    # Signal generation
    df["signal"] = "HOLD"
    df.loc[df["close"] < df["lower_band"], "signal"] = "BUY"
    df.loc[df["close"] > df["upper_band"], "signal"] = "SELL"
    
    # Signal strength: how many std devs from MA
    df["signal_strength"] = abs(df["close"] - df["ma20"]) / df["std_dev"]
    
    return df

def generate_reasoning(row: pd.Series, pair: str, balance: float) -> dict:
    """Generate structured reasoning for a trade decision."""
    return {
        "strategy": "mean_reversion",
        "pair": pair,
        "timestamp": datetime.now().isoformat(),
        "price": float(row["close"]),
        "ma20": float(row["ma20"]),
        "std_dev": float(row["std_dev"]),
        "lower_band": float(row["lower_band"]),
        "upper_band": float(row["upper_band"]),
        "price_vs_ma_pct": float(row["price_vs_ma_pct"]),
        "signal": row["signal"],
        "signal_strength": float(row["signal_strength"]),
        "balance_usdt": float(balance),
        "max_risk_usdt": float(balance * MAX_RISK_PER_TRADE),
        "rationale": (
            f"Price {row['close']:.2f} is {abs(row['price_vs_ma_pct']):.2f}% "
            f"{'below' if row['price_vs_ma_pct'] < 0 else 'above'} the 20-period MA "
            f"({row['ma20']:.2f}). {'Oversold' if row['signal'] == 'BUY' else 'Overbought'} "
            f"condition detected ({row['signal_strength']:.2f} std devs from MA)."
        ),
    }

def hash_reasoning(reasoning: dict) -> str:
    """Create SHA256 hash of reasoning for quick comparison."""
    return hashlib.sha256(json.dumps(reasoning, sort_keys=True, default=str).encode()).hexdigest()[:16]

# ── Risk Management ────────────────────────────────────────────────────────────

def calculate_position_size(balance: float, price: float) -> tuple:
    """
    Calculate position size with 2% risk management.
    Returns (quantity_in_base, cost_in_quote)
    """
    max_cost = balance * MAX_RISK_PER_TRADE
    quantity = max_cost / price
    return quantity, max_cost

# ── Trade Execution ────────────────────────────────────────────────────────────

def execute_trade(
    exchange: ccxt.Exchange,
    conn: duckdb.DuckDBPyConnection,
    symbol: str,
    signal: str,
    df: pd.DataFrame,
    mode: str = "paper",
) -> dict:
    """
    Execute a trade based on signal.
    Returns trade result dict.
    """
    latest = df.iloc[-1]
    price = float(latest["close"])
    balance = get_balance(exchange, "USDT") if mode == "live" else float(
        get_bot_state(conn, "paper_balance") or "10000"
    )
    
    reasoning = generate_reasoning(latest, symbol, balance)
    reasoning_hash = hash_reasoning(reasoning)
    
    # Check loss streak before trading
    should_pause, pause_reason, recent = check_loss_streak(conn, 3)
    if should_pause:
        print(f"🛑 {pause_reason}")
        trade_data = {
            "id": conn.execute("SELECT nextval('trades_id_seq')").fetchone()[0],
            "pair": symbol,
            "action": "SKIP",
            "entry_price": price,
            "balance_before": balance,
            "balance_after": balance,
            "reasoning_hash": reasoning_hash,
            "reasoning_json": json.dumps(reasoning, default=str),
            "signal_strength": float(latest["signal_strength"]),
            "ma20": float(latest["ma20"]),
            "std_dev": float(latest["std_dev"]),
            "price_vs_ma_pct": float(latest["price_vs_ma_pct"]),
            "mode": mode,
            "exchange": EXCHANGE_ID,
            "status": "skipped",
            "error_msg": pause_reason,
        }
        log_trade(conn, trade_data)
        return trade_data
    
    if signal == "HOLD":
        print(f"⏸  {symbol}: HOLD — price {price:.2f} within normal range")
        return {"action": "HOLD", "reason": "No signal"}
    
    # Calculate position size
    quantity, cost = calculate_position_size(balance, price)
    
    if signal == "BUY":
        # Check if we already have a position in this symbol
        positions = get_open_positions(conn)
        if symbol in positions:
            msg = f"Already holding {symbol} ({positions[symbol]:.6f}). Skipping duplicate BUY."
            print(f"⏸  {msg}")
            return {"action": "SKIP", "reason": msg}
        
        if balance < cost:
            msg = f"Insufficient balance: {balance:.2f} USDT (need {cost:.2f})"
            print(f"⚠️  {msg}")
            return {"action": "SKIP", "reason": msg}
        
        print(f"🟢 BUY {symbol}: {quantity:.6f} @ {price:.2f} (cost: {cost:.2f} USDT)")
        
        order_id = None
        status = "simulated"
        
        if mode == "live":
            try:
                order = exchange.create_market_buy_order(symbol, quantity)
                order_id = str(order["id"])
                status = "filled"
                print(f"   ✅ Order filled: {order_id}")
            except Exception as e:
                status = "failed"
                print(f"   ❌ Order failed: {e}")
        
        trade_data = {
            "id": conn.execute("SELECT nextval('trades_id_seq')").fetchone()[0],
            "pair": symbol,
            "action": "BUY",
            "entry_price": price,
            "quantity": quantity,
            "cost": cost,
            "balance_before": balance,
            "balance_after": balance - cost if mode == "paper" else balance,
            "reasoning_hash": reasoning_hash,
            "reasoning_json": json.dumps(reasoning, default=str),
            "signal_strength": float(latest["signal_strength"]),
            "ma20": float(latest["ma20"]),
            "std_dev": float(latest["std_dev"]),
            "price_vs_ma_pct": float(latest["price_vs_ma_pct"]),
            "mode": mode,
            "exchange": EXCHANGE_ID,
            "order_id": order_id,
            "status": status,
        }
        log_trade(conn, trade_data)
        
        # Update paper balance
        if mode == "paper":
            set_bot_state(conn, "paper_balance", str(balance - cost))
        
        return trade_data
    
    elif signal == "SELL":
        # Only sell if we have a position
        positions = get_open_positions(conn)
        if symbol not in positions:
            msg = f"No open position in {symbol}. Skipping SELL."
            print(f"⏸  {msg}")
            return {"action": "SKIP", "reason": msg}
        
        # Sell the full position quantity
        quantity = positions[symbol]
        cost = quantity * price
        
        print(f"🔴 SELL {symbol}: {quantity:.6f} @ {price:.2f} (revenue: {cost:.2f} USDT)")
        
        order_id = None
        status = "simulated"
        
        if mode == "live":
            try:
                order = exchange.create_market_sell_order(symbol, quantity)
                order_id = str(order["id"])
                status = "filled"
            except Exception as e:
                status = "failed"
                print(f"   ❌ Sell failed: {e}")
        
        trade_data = {
            "id": conn.execute("SELECT nextval('trades_id_seq')").fetchone()[0],
            "pair": symbol,
            "action": "SELL",
            "entry_price": price,
            "quantity": quantity,
            "cost": cost,
            "balance_before": balance,
            "balance_after": balance + cost if mode == "paper" else balance,
            "reasoning_hash": reasoning_hash,
            "reasoning_json": json.dumps(reasoning, default=str),
            "signal_strength": float(latest["signal_strength"]),
            "ma20": float(latest["ma20"]),
            "std_dev": float(latest["std_dev"]),
            "price_vs_ma_pct": float(latest["price_vs_ma_pct"]),
            "mode": mode,
            "exchange": EXCHANGE_ID,
            "order_id": order_id,
            "status": status,
        }
        log_trade(conn, trade_data)
        
        if mode == "paper":
            set_bot_state(conn, "paper_balance", str(balance + cost))
        
        return trade_data

# ── Main Operations ────────────────────────────────────────────────────────────

def run_single_check(exchange, conn, symbol: str, mode: str = "paper"):
    """Run a single check on a pair."""
    print(f"\n{'='*60}")
    print(f"🔍 Checking {symbol} @ {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    
    # Fetch data
    df = fetch_ohlcv(exchange, symbol)
    df = calculate_signals(df)
    
    latest = df.iloc[-1]
    signal = latest["signal"]
    
    print(f"   Price: {latest['close']:.2f}")
    print(f"   MA20: {latest['ma20']:.2f}")
    print(f"   Lower Band: {latest['lower_band']:.2f}")
    print(f"   Upper Band: {latest['upper_band']:.2f}")
    print(f"   Price vs MA: {latest['price_vs_ma_pct']:.2f}%")
    print(f"   Signal: {signal} (strength: {latest['signal_strength']:.2f})")
    
    # Execute if signal
    if signal in ("BUY", "SELL"):
        result = execute_trade(exchange, conn, symbol, signal, df, mode)
        return result
    else:
        print(f"   → No trade. Holding.")
        return {"action": "HOLD"}

def run_monitor(exchange, conn, symbols: list, mode: str = "paper", interval: int = 3600):
    """Continuous monitoring loop."""
    import os
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_HOME_CHANNEL", "5518612137")
    
    def notify(msg):
        if not bot_token:
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={"chat_id": chat_id, "text": msg, "parse_mode": "HTML"},
                timeout=15,
            )
        except Exception as e:
            print(f"Telegram error: {e}")
    
    print(f"🦉 Plutus Alpha Monitor started")
    print(f"   Mode: {mode}")
    print(f"   Pairs: {', '.join(symbols)}")
    print(f"   Interval: {interval}s")
    print(f"   Strategy: Mean Reversion (20 MA, 2σ)")
    print(f"   Risk: {MAX_RISK_PER_TRADE*100}% per trade")
    
    # Load env for Telegram
    _env_file = BOT_DIR / ".env"
    if _env_file.exists():
        with open(_env_file) as _f:
            for _line in _f:
                _line = _line.strip()
                if "=" in _line and not _line.startswith("#"):
                    _k, _v = _line.split("=", 1)
                    os.environ.setdefault(_k.strip(), _v.strip())
    
    notify(f"🦉 <b>Plutus Monitor Started</b>\nMode: {mode}\nPairs: {len(symbols)}\nInterval: {interval}s\nStrategy: Mean Reversion (20 MA, 2σ)")
    
    while True:
        for symbol in symbols:
            try:
                result = run_single_check(exchange, conn, symbol, mode)
                # If a trade was executed, send notification
                if result and result.get("action") in ("BUY", "SELL"):
                    notify(
                        f"🔔 <b>Trade Signal: {result['action']}</b>\n"
                        f"Pair: {symbol}\n"
                        f"Price: {result.get('entry_price', 'N/A')}\n"
                        f"Qty: {result.get('quantity', 'N/A')}\n"
                        f"Cost: {result.get('cost', 'N/A')} USDT"
                    )
            except Exception as e:
                print(f"❌ Error checking {symbol}: {e}")
        
        # Print stats
        stats = get_trade_stats(conn)
        print(f"\n📊 Stats: {stats['total_trades']} trades | "
              f"WR: {stats['win_rate']}% | "
              f"P&L: {stats['total_pnl']:.2f} USDT")
        
        print(f"\n⏰ Next check in {interval}s...")
        time.sleep(interval)

def run_backtest(exchange, conn, symbol: str, days: int = 30):
    """Run a backtest over historical data."""
    print(f"📈 Backtesting {symbol} over {days} days...")
    
    # Fetch more candles for backtest
    df = fetch_ohlcv(exchange, symbol, limit=days * 24)
    df = calculate_signals(df)
    
    paper_balance = 10000.0
    position = None
    trades = []
    
    for i in range(LOOKBACK_PERIODS, len(df)):
        row = df.iloc[i]
        signal = row["signal"]
        price = row["close"]
        
        if signal == "BUY" and position is None:
            cost = paper_balance * MAX_RISK_PER_TRADE
            qty = cost / price
            position = {"entry": price, "qty": qty, "cost": cost}
            paper_balance -= cost
            trades.append({"action": "BUY", "price": price, "balance": paper_balance})
        
        elif signal == "SELL" and position is not None:
            revenue = position["qty"] * price
            pnl = revenue - position["cost"]
            paper_balance += revenue
            trades.append({
                "action": "SELL", "price": price, "pnl": pnl, "balance": paper_balance
            })
            position = None
    
    # Close any open position at the end
    if position:
        revenue = position["qty"] * df.iloc[-1]["close"]
        pnl = revenue - position["cost"]
        paper_balance += revenue
        trades.append({"action": "CLOSE", "price": df.iloc[-1]["close"], "pnl": pnl})
    
    # Results
    total_pnl = paper_balance - 10000
    wins = sum(1 for t in trades if t.get("pnl", 0) > 0)
    losses = sum(1 for t in trades if t.get("pnl", 0) < 0)
    total_trades = wins + losses
    win_rate = (wins / total_trades * 100) if total_trades > 0 else 0
    
    print(f"\n{'='*40}")
    print(f"📊 Backtest Results: {symbol}")
    print(f"   Starting balance: 10,000 USDT")
    print(f"   Ending balance: {paper_balance:.2f} USDT")
    print(f"   Total P&L: {total_pnl:.2f} USDT ({total_pnl/100:.2f}%)")
    print(f"   Trades: {total_trades} (W: {wins}, L: {losses})")
    print(f"   Win rate: {win_rate:.1f}%")
    print(f"{'='*40}")
    
    return {
        "symbol": symbol,
        "starting_balance": 10000,
        "ending_balance": paper_balance,
        "total_pnl": total_pnl,
        "total_trades": total_trades,
        "win_rate": win_rate,
    }

# ── CLI ─────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Plutus Alpha — Mean Reversion Trading Bot")
    parser.add_argument("--mode", choices=["paper", "live", "backtest", "monitor"], 
                       default="paper", help="Trading mode")
    parser.add_argument("--pair", type=str, default="BTC/USDT", help="Trading pair")
    parser.add_argument("--pairs", type=str, nargs="+", 
                       default=["BTC/USDT", "ETH/USDT", "SOLUSDT"],
                       help="Multiple pairs for monitor mode")
    parser.add_argument("--days", type=int, default=30, help="Backtest days")
    parser.add_argument("--interval", type=int, default=3600, help="Monitor interval (seconds)")
    parser.add_argument("--stats", action="store_true", help="Show trade stats and exit")
    parser.add_argument("--reset", action="store_true", help="Reset paper balance to 10000")
    
    args = parser.parse_args()
    
    # Initialize
    conn = init_db()
    exchange = create_exchange()
    
    if args.reset:
        set_bot_state(conn, "paper_balance", "10000")
        print("✅ Paper balance reset to 10,000 USDT")
        return
    
    if args.stats:
        stats = get_trade_stats(conn)
        print(f"📊 Trade Statistics:")
        print(f"   Total trades: {stats['total_trades']}")
        print(f"   Win rate: {stats['win_rate']}%")
        print(f"   Total P&L: {stats['total_pnl']:.2f} USDT")
        print(f"   Avg P&L: {stats['avg_pnl']:.2f} USDT")
        
        should_pause, reason, _ = check_loss_streak(conn, 3)
        if should_pause:
            print(f"\n🛑 {reason}")
        return
    
    if args.mode == "backtest":
        run_backtest(exchange, conn, args.pair, args.days)
    elif args.mode == "monitor":
        run_monitor(exchange, conn, args.pairs, "paper", args.interval)
    else:
        run_single_check(exchange, conn, args.pair, args.mode)

if __name__ == "__main__":
    main()
