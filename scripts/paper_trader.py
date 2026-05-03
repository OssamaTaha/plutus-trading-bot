#!/usr/bin/env python3
"""
Plutus Paper Trading Runner
Runs the supercharged engine in paper trading mode on a schedule.
Designed to be called by cron every 15 minutes.
"""
import sys
import os
import json
import subprocess
from datetime import datetime

BOT_DIR = "/home/vladni/trading-bot"
LOG_DIR = os.path.join(BOT_DIR, "logs")
DATA_DIR = os.path.join(BOT_DIR, "backtest_data")


def run_paper_cycle():
    """Run a single paper trading cycle."""
    print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Starting paper trade cycle...")

    result = subprocess.run(
        [os.path.join(BOT_DIR, "venv", "bin", "python"),
         os.path.join(BOT_DIR, "scripts", "supercharged_engine.py"),
         "--mode", "paper"],
        capture_output=True, text=True, timeout=120,
        cwd=BOT_DIR
    )

    if result.returncode == 0:
        print(result.stdout[-500:] if len(result.stdout) > 500 else result.stdout)
        print("[OK] Paper cycle complete")
    else:
        print(f"[ERROR] Paper cycle failed:\n{result.stderr[-500:]}")

    return result.returncode == 0


def get_status():
    """Get current bot status."""
    status_file = os.path.join(DATA_DIR, "supercharged_results.json")
    if os.path.exists(status_file):
        with open(status_file) as f:
            return json.load(f)
    return {}


if __name__ == "__main__":
    success = run_paper_cycle()

    # Print status
    status = get_status()
    if status:
        print(f"\nStatus: Capital=${status.get('capital_end', 'N/A')} | "
              f"PnL=${status.get('total_profit', 'N/A')} | "
              f"Trades={status.get('total_trades', 0)}")

    sys.exit(0 if success else 1)
