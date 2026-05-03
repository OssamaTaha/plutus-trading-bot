#!/usr/bin/env python3
"""
Plutus LIVE Paper Trader — REAL prices, NO real money
=======================================================
Fetches live prices from Binance public API.
Runs the full multi-strategy scan.
Simulates trades with real entry/exit prices.
Logs P&L to track profitability over time.

No API key needed — uses only public Binance endpoints.
No real orders are placed. Purely simulated.

Usage:
  venv/bin/python scripts/live_paper_trader.py
"""
import sys
import os
import json
import time
import requests
import pandas as pd
from datetime import datetime

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)

from technical_indicators import TechnicalIndicators
from supercharged_engine import StrategyScorer, RiskManager, Position, StrategyConfig, RiskConfig, TradeLogger


# ─── Config ──────────────────────────────────────────────────────────────────

CAPITAL = 20.0
DAILY_TARGET = 1.0
SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "DOTUSDT", "MATICUSDT",
    "LINKUSDT", "UNIUSDT", "ATOMUSDT", "NEARUSDT", "APTUSDT",
    "LTCUSDT", "FILUSDT", "TRXUSDT", "ARBUSDT", "OPUSDT"
]
INTERVAL = "15m"
CANDLE_LIMIT = 96  # 24 hours of 15m data


# ─── Live Data Fetcher ────────────────────────────────────────────────────────

class LiveDataFetcher:
    """Fetches real-time data from Binance public API."""

    def __init__(self):
        self.session = requests.Session()
        self.base = "https://api.binance.com/api/v3"

    def get_klines(self, symbol, interval="15m", limit=96):
        """Fetch live klines from Binance."""
        url = f"{self.base}/klines"
        params = {"symbol": symbol, "interval": interval, "limit": limit}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            df = pd.DataFrame(data, columns=[
                "open_time", "open", "high", "low", "close", "volume",
                "close_time", "quote_vol", "trades", "taker_base", "taker_quote", "ignore"
            ])
            df["open_time"] = pd.to_datetime(df["open_time"], unit="ms")
            df["close_time"] = pd.to_datetime(df["close_time"], unit="ms")
            for col in ["open", "high", "low", "close", "volume"]:
                df[col] = df[col].astype(float)
            return df[["open_time", "open", "high", "low", "close", "volume"]]
        except Exception as e:
            print(f"  [ERROR] {symbol}: {e}")
            return pd.DataFrame()

    def get_24h_ticker(self, symbol):
        """Get 24h ticker with price change."""
        url = f"{self.base}/ticker/24hr"
        params = {"symbol": symbol}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            resp.raise_for_status()
            return resp.json()
        except:
            return {}


# ─── Live Paper Trader ───────────────────────────────────────────────────────

class LivePaperTrader:
    """
    Real-time paper trader using live Binance prices.
    Fully simulated — no real money involved.
    """

    def __init__(self, capital=20.0, daily_target=1.0):
        self.capital = capital
        self.initial_capital = capital
        self.daily_target = daily_target
        self.fetcher = LiveDataFetcher()
        self.scorer = StrategyScorer()
        self.risk_mgr = RiskManager(capital)
        self.logger = TradeLogger()

        self.positions = []  # List of Position objects
        self.completed_trades = []
        self.total_profit = 0.0
        self.wins = 0
        self.losses = 0
        self._cooldown = {}  # symbol -> cooldown_until

    def fetch_all_data(self, symbols):
        """Fetch live data for all symbols."""
        data = {}
        for sym in symbols:
            df = self.fetcher.get_klines(sym, INTERVAL, CANDLE_LIMIT)
            if not df.empty and len(df) > 30:
                df = TechnicalIndicators.add_all_indicators(df)
                data[sym] = df
        return data

    def check_positions(self, live_prices: dict):
        """Check open positions against live prices."""
        closed = []

        for pos in self.positions:
            if pos.symbol not in live_prices:
                continue

            price = live_prices[pos.symbol]
            exit_reason = pos.check_exit(price)

            # Strategy-specific exit logic
            if not exit_reason:
                df = self.fetcher.get_klines(pos.symbol, "5m", 20)
                if not df.empty and len(df) > 5:
                    df = TechnicalIndicators.add_all_indicators(df)
                    last = df.iloc[-1]
                    rsi = last.get("rsi", 50)

                    if pos.strategy == "dip_buy" and rsi > 65:
                        exit_reason = "rsi_overbought"
                    elif pos.strategy == "momentum":
                        sma_fast = df["close"].tail(10).mean()
                        sma_slow = df["close"].tail(20).mean()
                        if price < sma_fast < sma_slow:
                            exit_reason = "momentum_faded"

            if exit_reason:
                closed.append((pos, price, exit_reason))

        for pos, exit_price, reason in closed:
            self._close_position(pos, exit_price, reason)

    def _close_position(self, pos, exit_price, reason):
        """Close a position."""
        pnl_usd = pos.pnl_usd(exit_price)
        pnl_pct = pos.pnl_pct(exit_price)
        self.capital += pnl_usd
        self.total_profit += pnl_usd
        if pnl_usd > 0:
            self.wins += 1
        else:
            self.losses += 1

        trade = {
            "symbol": pos.symbol,
            "strategy": pos.strategy,
            "entry_price": pos.entry_price,
            "exit_price": exit_price,
            "size_usd": pos.size_usd,
            "pnl_usd": round(pnl_usd, 4),
            "pnl_pct": round(pnl_pct, 2),
            "exit_reason": reason,
            "entry_time": pos.entry_time.isoformat(),
            "exit_time": datetime.now().isoformat(),
            "capital_after": round(self.capital, 2)
        }
        self.completed_trades.append(trade)
        self.positions.remove(pos)
        self.logger.log_trade(trade)
        self._cooldown[pos.symbol] = time.time() + 1800  # 30 min cooldown

        emoji = "✅" if pnl_usd > 0 else "❌"
        sign = "+" if pnl_usd >= 0 else ""
        print(f"  {emoji} CLOSE {pos.symbol} | ${pos.entry_price:.4f} → ${exit_price:.4f} | "
              f"{sign}${pnl_usd:.2f} ({sign}{pnl_pct:.1f}%) | {reason}")

    def scan_and_trade(self, all_dfs: dict):
        """Run multi-strade scan and open best signal."""
        if not self.risk_mgr.can_open_position(self.positions):
            return

        best_signal = None
        best_confidence = 0

        for sym, df in all_dfs.items():
            # Skip cooldown symbols
            if sym in self._cooldown and time.time() < self._cooldown[sym]:
                continue
            # Skip symbols we already have a position in
            if any(p.symbol == sym for p in self.positions):
                continue

            signals = self.scorer.evaluate_all(df)
            for sig in signals:
                sig["symbol"] = sym
                if sig["confidence"] > best_confidence:
                    best_confidence = sig["confidence"]
                    best_signal = sig

        if best_signal and best_confidence >= 0.3:
            self._open_position(best_signal)

    def _open_position(self, signal):
        """Open a paper position."""
        sym = signal["symbol"]
        price = signal["price"]
        confidence = signal["confidence"]
        strategy = signal["strategy"]

        if any(p.symbol == sym for p in self.positions):
            return

        # Estimate ATR
        df = self.fetcher.get_klines(sym, "15m", 20)
        atr = 0
        if not df.empty and len(df) >= 14:
            df = TechnicalIndicators.add_all_indicators(df)
            atr = df["atr"].iloc[-1] if "atr" in df.columns else price * 0.01
        else:
            atr = price * 0.01

        size_usd = self.risk_mgr.calculate_position_size(confidence, atr, price)
        if size_usd > self.capital:
            size_usd = self.capital * 0.9
        if size_usd < 1.0:
            return

        stop_loss = self.risk_mgr.get_stop_loss(price, atr)
        take_profit = self.risk_mgr.get_take_profit(price, atr)

        pos = Position(
            symbol=sym, entry_price=price, size_usd=size_usd,
            stop_loss=stop_loss, take_profit=take_profit,
            strategy=strategy, confidence=confidence, atr=atr
        )
        self.positions.append(pos)

        print(f"  📈 OPEN {sym} | ${price:.4f} | Size: ${size_usd:.0f} | "
              f"SL: ${stop_loss:.4f} | TP: ${take_profit:.4f} | "
              f"{strategy} (conf: {confidence})")

    def get_live_prices(self, symbols):
        """Get current live prices for all symbols."""
        url = "https://api.binance.com/api/v3/ticker/price"
        try:
            resp = self.session.get(url, params={"symbols": json.dumps(symbols)}, timeout=10)
            resp.raise_for_status()
            prices = {}
            for item in resp.json():
                prices[item["symbol"]] = float(item["price"])
            return prices
        except:
            return {}

    def run_cycle(self):
        """Run a single live paper trading cycle."""
        # Use session from fetcher
        self.session = self.fetcher.session

        print(f"\n  [{datetime.now().strftime('%H:%M:%S')}] Fetching live data...")

        # Fetch data for all symbols
        all_dfs = self.fetch_all_data(SYMBOLS)
        if not all_dfs:
            print("  [ERROR] No data fetched")
            return {}

        print(f"  Loaded {len(all_dfs)} tokens")

        # Get live prices for position management
        live_prices = {}
        for sym in SYMBOLS:
            url = f"{self.fetcher.base}/ticker/price"
            try:
                resp = self.session.get(url, params={"symbol": sym}, timeout=5)
                if resp.status_code == 200:
                    live_prices[sym] = float(resp.json()["price"])
            except:
                pass

        # Check existing positions
        if self.positions:
            print(f"\n  Checking {len(self.positions)} open positions...")
            self.check_positions(live_prices)

        # Scan for new opportunities
        print(f"\n  Scanning for signals...")
        self.scan_and_trade(all_dfs)

        # Print status
        unrealized = 0
        for pos in self.positions:
            if pos.symbol in live_prices:
                unrealized += pos.pnl_usd(live_prices[pos.symbol])

        status = {
            "time": datetime.now().isoformat(),
            "capital": round(self.capital, 2),
            "total_profit": round(self.total_profit, 2),
            "unrealized": round(unrealized, 2),
            "open_positions": len(self.positions),
            "total_trades": len(self.completed_trades),
            "win_rate": round(self.wins / max(1, len(self.completed_trades)) * 100, 1)
        }

        print(f"\n  ── STATUS ──")
        print(f"  Capital: ${status['capital']:.2f} (was ${self.initial_capital:.2f})")
        print(f"  Total PnL: ${status['total_profit']:.2f}")
        print(f"  Unrealized: ${status['unrealized']:.2f}")
        print(f"  Open: {status['open_positions']} | Trades: {status['total_trades']} | WR: {status['win_rate']}%")

        # Show open positions
        if self.positions:
            print(f"\n  Open positions:")
            for pos in self.positions:
                if pos.symbol in live_prices:
                    cp = live_prices[pos.symbol]
                    pnl = pos.pnl_usd(cp)
                    emoji = "🟢" if pnl >= 0 else "🔴"
                    print(f"    {emoji} {pos.symbol} | Entry: ${pos.entry_price:.4f} | Now: ${cp:.4f} | "
                          f"PnL: ${pnl:.2f} | {pos.strategy}")

        self.logger.log_event("live_cycle", status)
        return status


# ─── Main ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    trader = LivePaperTrader(capital=CAPITAL, daily_target=DAILY_TARGET)

    print(f"\n{'='*60}")
    print(f"  PLUTUS LIVE PAPER TRADER")
    print(f"  Real prices | Simulated trades | Zero risk")
    print(f"  Capital: ${CAPITAL:.2f} | Target: ${DAILY_TARGET}/day")
    print(f"  Tokens: {len(SYMBOLS)} | Interval: {INTERVAL}")
    print(f"{'='*60}")

    status = trader.run_cycle()

    # Save state
    state_file = os.path.join(BOT_DIR, "backtest_data", "live_paper_state.json")
    os.makedirs(os.path.dirname(state_file), exist_ok=True)
    with open(state_file, "w") as f:
        json.dump({
            "status": status,
            "positions": [p.to_dict() for p in trader.positions],
            "trades_count": len(trader.completed_trades),
            "capital": trader.capital
        }, f, indent=2, default=str)

    print(f"\n  State saved to {state_file}")
