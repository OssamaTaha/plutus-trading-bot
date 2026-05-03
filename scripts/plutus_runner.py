#!/usr/bin/env python3
"""
Plutus Realtime Paper Trading Runner v2.0
==========================================
Orchestrates:
  - Supercharged multi-strategy engine (paper mode)
  - WebSocket live feed on :8013
  - Telegram trade alerts + commands
  - DuckDB persistence (trades, equity curve, signals log)
  - Health monitoring

Usage:
  venv/bin/python scripts/plutus_runner.py
"""

import asyncio
import json
import logging
import os
import signal
import sys
import time
import threading
from datetime import datetime
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────────────────
BOT_DIR = Path("/home/vladni/trading-bot")
SCRIPTS_DIR = BOT_DIR / "scripts"
LOG_DIR = BOT_DIR / "logs"
DATA_DIR = BOT_DIR / "backtest_data"
DB_PATH = BOT_DIR / "plutus_alpha.duckdb"

sys.path.insert(0, str(SCRIPTS_DIR))

# ── Imports ───────────────────────────────────────────────────────────────────
import duckdb
import websockets
from dotenv import load_dotenv

from supercharged_engine import (
    PlutusSupercharged, StrategyScorer, StrategyConfig,
    RiskManager, Position, TradeLogger, TradingMode
)
from telegram_notifier import PlutusTelegram

# ── Load env ──────────────────────────────────────────────────────────────────
load_dotenv('/home/vladni/Projects/wa-order-bot/.env')
load_dotenv(BOT_DIR / '.env', override=True)

# ── Logging ───────────────────────────────────────────────────────────────────
LOG_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(LOG_DIR / "plutus_runner.log"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger("plutus_runner")

# ── DuckDB Setup ──────────────────────────────────────────────────────────────
def init_duckdb():
    """Initialize DuckDB with all required tables."""
    conn = duckdb.connect(str(DB_PATH), read_only=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            symbol VARCHAR NOT NULL,
            action VARCHAR NOT NULL,
            strategy VARCHAR,
            confidence DOUBLE,
            entry_price DOUBLE,
            exit_price DOUBLE,
            size_usd DOUBLE,
            pnl_usd DOUBLE,
            pnl_pct DOUBLE,
            exit_reason VARCHAR,
            capital_after DOUBLE,
            mode VARCHAR DEFAULT 'paper'
        );
        CREATE SEQUENCE IF NOT EXISTS trades_id_seq START 1;

        CREATE TABLE IF NOT EXISTS equity_curve (
            id INTEGER PRIMARY KEY,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            capital DOUBLE,
            total_profit DOUBLE,
            unrealized_pnl DOUBLE,
            open_positions INTEGER,
            total_trades INTEGER,
            win_rate DOUBLE
        );
        CREATE SEQUENCE IF NOT EXISTS equity_id_seq START 1;

        CREATE TABLE IF NOT EXISTS signals_log (
            id INTEGER PRIMARY KEY,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            symbol VARCHAR,
            strategy VARCHAR,
            signal VARCHAR,
            confidence DOUBLE,
            reason VARCHAR,
            trend_bias VARCHAR,
            price DOUBLE,
            rsi DOUBLE
        );
        CREATE SEQUENCE IF NOT EXISTS signals_id_seq START 1;

        CREATE TABLE IF NOT EXISTS bot_state (
            key VARCHAR PRIMARY KEY,
            value VARCHAR,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    return conn


def log_trade_db(conn, trade: dict):
    """Log a completed trade to DuckDB."""
    conn.execute("""
        INSERT INTO trades (id, symbol, action, strategy, confidence,
            entry_price, exit_price, size_usd, pnl_usd, pnl_pct,
            exit_reason, capital_after, mode)
        VALUES (nextval('trades_id_seq'), ?, 'CLOSE', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'paper')
    """, [
        trade["symbol"], trade["strategy"], trade.get("confidence", 0),
        trade["entry_price"], trade["exit_price"], trade.get("size_usd", 0),
        trade.get("pnl_usd", 0), trade.get("pnl_pct", 0),
        trade.get("exit_reason", ""), trade.get("capital_after", 0)
    ])


def log_equity_db(conn, status: dict):
    """Log equity snapshot to DuckDB."""
    conn.execute("""
        INSERT INTO equity_curve (id, capital, total_profit, unrealized_pnl,
            open_positions, total_trades, win_rate)
        VALUES (nextval('equity_id_seq'), ?, ?, ?, ?, ?, ?)
    """, [
        status.get("capital", 0), status.get("total_profit", 0),
        status.get("unrealized_pnl", 0), status.get("open_positions", 0),
        status.get("total_trades", 0), status.get("win_rate", 0)
    ])


def log_signal_db(conn, signal: dict):
    """Log a signal evaluation to DuckDB."""
    conn.execute("""
        INSERT INTO signals_log (id, symbol, strategy, signal, confidence,
            reason, trend_bias, price, rsi)
        VALUES (nextval('signals_id_seq'), ?, ?, ?, ?, ?, ?, ?, ?)
    """, [
        signal.get("symbol", ""), signal.get("strategy", ""),
        signal.get("signal", "none"), signal.get("confidence", 0),
        signal.get("reason", "")[:200], signal.get("trend_bias", ""),
        signal.get("price", 0), signal.get("rsi", 50)
    ])


# ── WebSocket Server ──────────────────────────────────────────────────────────
WS_CLIENTS = set()
WS_LOCK = asyncio.Lock()


async def ws_handler(websocket, path=None):
    """Handle WebSocket client connections."""
    async with WS_LOCK:
        WS_CLIENTS.add(websocket)
    try:
        await websocket.wait_closed()
    except Exception:
        pass
    finally:
        async with WS_LOCK:
            WS_CLIENTS.discard(websocket)


async def ws_broadcast(data: dict):
    """Broadcast a message to all connected WebSocket clients."""
    if not WS_CLIENTS:
        return
    msg = json.dumps(data, default=str)
    async with WS_LOCK:
        disconnected = set()
        for client in WS_CLIENTS:
            try:
                await client.send(msg)
            except Exception:
                disconnected.add(client)
        WS_CLIENTS -= disconnected


def ws_broadcast_sync(data: dict):
    """Synchronous wrapper for broadcasting from non-async code."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.ensure_future(ws_broadcast(data))
        else:
            loop.run_until_complete(ws_broadcast(data))
    except Exception:
        pass


async def ws_server():
    """Start WebSocket server."""
    server = await websockets.serve(ws_handler, "0.0.0.0", 8013)
    log.info("WebSocket server started on :8013")
    await server.wait_closed()


# ── Main Runner ───────────────────────────────────────────────────────────────
class PlutusRunner:
    """Orchestrates the paper trading engine with all integrations."""

    def __init__(self, capital=20.0, target=1.0, interval=900):
        self.capital = capital
        self.target = target
        self.interval = interval  # seconds between cycles
        self.running = False
        self.cycle_count = 0
        self.last_trade_time = time.time()

        # Initialize components
        self.engine = PlutusSupercharged(capital=capital, mode="paper", daily_target=target)
        self.telegram = PlutusTelegram()
        self.db_conn = init_duckdb()
        self.logger = TradeLogger()

        # Set initial paper balance in bot state
        self._set_state("paper_balance", str(capital))
        self._set_state("engine_status", "initialized")
        self._set_state("started_at", datetime.now().isoformat())

        log.info(f"PlutusRunner initialized: capital=${capital}, target=${target}/day, interval={interval}s")

    def _set_state(self, key, value):
        self.db_conn.execute("""
            INSERT INTO bot_state (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """, [key, value])

    def _get_state(self, key):
        result = self.db_conn.execute("SELECT value FROM bot_state WHERE key = ?", [key]).fetchone()
        return result[0] if result else None

    def run_cycle(self):
        """Run a single trading cycle."""
        self.cycle_count += 1
        cycle_start = time.time()

        log.info(f"═══ Cycle #{self.cycle_count} — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ═══")

        # Broadcast cycle start
        ws_broadcast_sync({"type": "cycle_start", "cycle": self.cycle_count, "time": datetime.now().isoformat()})

        try:
            # Run the engine cycle
            status = self.engine.run_paper_trade_cycle()

            # Log equity to DuckDB
            log_equity_db(self.db_conn, status)

            # Log all signals from this cycle
            for sym, df_data in self._get_last_scan_signals().items():
                for sig in df_data:
                    log_signal_db(self.db_conn, sig)

            # Check for new trades
            new_trades = self.engine.completed_trades
            if new_trades:
                latest_trade = new_trades[-1]
                # Only alert on trades we haven't seen
                trade_key = f"{latest_trade['symbol']}_{latest_trade.get('exit_time', '')}"
                last_alerted = self._get_state("last_alerted_trade")
                if trade_key != last_alerted:
                    self._alert_trade(latest_trade)
                    self._set_state("last_alerted_trade", trade_key)
                    log_trade_db(self.db_conn, latest_trade)
                    self.last_trade_time = time.time()

            # Update state
            self._set_state("engine_status", "running")
            self._set_state("last_cycle", datetime.now().isoformat())
            self._set_state("capital", str(status.get("capital", self.capital)))
            self._set_state("total_profit", str(status.get("total_profit", 0)))
            self._set_state("open_positions", str(status.get("open_positions", 0)))

            # Broadcast status update
            ws_broadcast_sync({
                "type": "status_update",
                "status": status,
                "cycle": self.cycle_count
            })

            # Check if we should lower thresholds (no trades for 4 hours)
            time_since_trade = time.time() - self.last_trade_time
            if time_since_trade > 14400:  # 4 hours
                self._relax_thresholds()

            cycle_time = time.time() - cycle_start
            log.info(f"Cycle #{self.cycle_count} complete in {cycle_time:.1f}s | "
                     f"Capital=${status.get('capital', 0):.2f} | "
                     f"PnL=${status.get('total_profit', 0):.2f} | "
                     f"Open={status.get('open_positions', 0)}")

        except Exception as e:
            log.error(f"Cycle #{self.cycle_count} error: {e}", exc_info=True)
            ws_broadcast_sync({"type": "error", "error": str(e), "cycle": self.cycle_count})
            self._set_state("engine_status", f"error: {str(e)[:100]}")

    def _get_last_scan_signals(self):
        """Get signals from the last scan for logging."""
        # This is a simplified version — in production we'd capture from the engine
        return {}

    def _alert_trade(self, trade: dict):
        """Send trade alert via Telegram."""
        is_open = "exit_price" not in trade or trade.get("exit_price") is None
        try:
            msg = self.telegram.format_trade_alert(trade, is_open=is_open)
            self.telegram.send_message(msg)
            log.info(f"Telegram alert sent: {trade['symbol']} {trade.get('strategy', '')}")
        except Exception as e:
            log.error(f"Telegram alert failed: {e}")

    def _relax_thresholds(self):
        """Gradually lower thresholds if no trades for extended period."""
        config = self.engine.scorer.config
        if config.bb_entry_threshold < 0.45:
            config.bb_entry_threshold = min(0.45, config.bb_entry_threshold + 0.05)
            config.paper_single_strategy_min_conf = max(0.50, config.paper_single_strategy_min_conf - 0.05)
            log.info(f"Thresholds relaxed: bb={config.bb_entry_threshold:.2f}, "
                     f"single_conf={config.paper_single_strategy_min_conf:.2f}")
            ws_broadcast_sync({
                "type": "threshold_relax",
                "bb_threshold": config.bb_entry_threshold,
                "single_conf": config.paper_single_strategy_min_conf
            })

    def get_status(self) -> dict:
        """Get current engine status for API."""
        return {
            "status": "running" if self.running else "stopped",
            "capital": self.engine.capital,
            "initial_capital": self.engine.initial_capital,
            "total_profit": self.engine.total_profit,
            "open_positions": len(self.engine.positions),
            "total_trades": len(self.engine.completed_trades),
            "win_rate": round(self.engine.wins / max(1, len(self.engine.completed_trades)) * 100, 1),
            "cycle_count": self.cycle_count,
            "daily_target": self.target,
            "target_met": self.engine.total_profit >= self.target,
            "positions": [p.to_dict() for p in self.engine.positions],
            "last_update": datetime.now().isoformat()
        }

    def run(self):
        """Main loop."""
        self.running = True
        log.info(f"Starting paper trading loop (interval={self.interval}s)")

        # Send startup notification
        try:
            self.telegram.send_message(
                f"🟢 **Plutus v2.0 Started**\n\n"
                f"💰 Capital: `${self.capital:.2f}`\n"
                f"🎯 Target: `${self.target:.2f}/day`\n"
                f"⏱ Interval: `{self.interval}s`\n"
                f"📊 Mode: `PAPER (no real money)`\n"
                f"🕐 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
        except Exception as e:
            log.warning(f"Startup Telegram notification failed: {e}")

        while self.running:
            try:
                self.run_cycle()
            except KeyboardInterrupt:
                break
            except Exception as e:
                log.error(f"Main loop error: {e}", exc_info=True)

            # Sleep with interrupt handling
            for _ in range(self.interval):
                if not self.running:
                    break
                time.sleep(1)

        # Shutdown
        self._shutdown()

    def _shutdown(self):
        """Graceful shutdown."""
        log.info("Shutting down PlutusRunner...")
        self._set_state("engine_status", "stopped")
        self._set_state("stopped_at", datetime.now().isoformat())

        try:
            self.telegram.send_message(
                f"🔴 **Plutus v2.0 Stopped**\n\n"
                f"💰 Final Capital: `${self.engine.capital:.2f}`\n"
                f"📊 Total PnL: `${self.engine.total_profit:.2f}`\n"
                f"📈 Trades: {len(self.engine.completed_trades)}\n"
                f"🕐 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
        except Exception:
            pass

        self.db_conn.close()
        log.info("Shutdown complete.")

    def stop(self):
        """Stop the runner."""
        self.running = False


# ── Entry Point ───────────────────────────────────────────────────────────────

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Plutus Realtime Paper Trading Runner v2.0")
    parser.add_argument("--capital", type=float, default=20.0, help="Starting capital")
    parser.add_argument("--target", type=float, default=1.0, help="Daily profit target")
    parser.add_argument("--interval", type=int, default=900, help="Scan interval in seconds")
    args = parser.parse_args()

    runner = PlutusRunner(capital=args.capital, target=args.target, interval=args.interval)

    # Handle signals
    def signal_handler(sig, frame):
        log.info(f"Received signal {sig}")
        runner.stop()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Start WebSocket server in a background thread
    ws_thread = threading.Thread(target=lambda: asyncio.new_event_loop().run_until_complete(ws_server()), daemon=True)
    ws_thread.start()

    # Run the main loop
    runner.run()


if __name__ == "__main__":
    main()
