#!/usr/bin/env python3
"""
Plutus Health Monitor v2.0
===========================
Monitors the paper trading engine and restarts if needed.
Send alerts via Telegram on issues.

Usage:
  venv/bin/python scripts/health_check.py

Cron:
  */5 * * * * cd /home/vladni/trading-bot && venv/bin/python scripts/health_check.py >> logs/health.log 2>&1
"""

import os
import sys
import json
import time
import subprocess
import urllib.request
from datetime import datetime

BOT_DIR = "/home/vladni/trading-bot"
LOG_DIR = os.path.join(BOT_DIR, "logs")
DATA_DIR = os.path.join(BOT_DIR, "backtest_data")
DB_PATH = os.path.join(BOT_DIR, "plutus_alpha.duckdb")
RUNNER_PID_FILE = os.path.join(BOT_DIR, ".runner.pid")
HEALTH_LOG = os.path.join(LOG_DIR, "health.log")
STATE_FILE = os.path.join(DATA_DIR, "health_state.json")

# Thresholds
MAX_CYCLE_AGE = 1800       # 30 min without a cycle = problem
MAX_API_ERRORS = 5          # Telegram alerts after this many consecutive errors
DISK_WARNING_PCT = 85        # Disk usage warning threshold
DISK_CRITICAL_PCT = 95       # Disk usage critical threshold


def log(msg):
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    line = f"[{ts}] {msg}"
    print(line)
    with open(HEALTH_LOG, 'a') as f:
        f.write(line + '\n')


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return {"consecutive_errors": 0, "last_alert": 0, "restart_count": 0}


def save_state(state):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f)


def send_telegram_alert(msg):
    """Send alert via Telegram."""
    try:
        sys.path.insert(0, os.path.join(BOT_DIR, 'scripts'))
        from telegram_notifier import PlutusTelegram
        notifier = PlutusTelegram()
        notifier.send_message(f"⚠️ **Plutus Health Alert**\n\n{msg}")
    except Exception as e:
        log(f"Telegram alert failed: {e}")


def check_disk():
    """Check disk usage."""
    try:
        stat = os.statvfs(BOT_DIR)
        used = (stat.f_blocks - stat.f_bavail) / stat.f_blocks * 100
        return used
    except Exception:
        return 0


def check_runner():
    """Check if the runner process is alive."""
    if not os.path.exists(RUNNER_PID_FILE):
        return False, "No PID file found"
    with open(RUNNER_PID_FILE) as f:
        pid = f.read().strip()
    if not pid:
        return False, "Empty PID file"
    result = subprocess.run(["ps", "-p", pid, "-o", "pid="], capture_output=True, text=True)
    if result.returncode != 0:
        return False, f"Process {pid} not running"
    return True, pid


def check_api():
    """Check if the API is responding."""
    try:
        req = urllib.request.Request("http://localhost:8012/api/status", headers={"User-Agent": "PlutusHealth/2.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
            return True, data
    except Exception as e:
        return False, str(e)


def check_dashboard():
    """Check if the dashboard is responding."""
    try:
        req = urllib.request.Request("http://localhost:3010/", headers={"User-Agent": "PlutusHealth/2.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            return True, resp.status
    except Exception as e:
        return False, str(e)


def restart_runner():
    """Restart the paper trading runner."""
    log("Attempting to restart runner...")
    # Stop existing
    if os.path.exists(RUNNER_PID_FILE):
        with open(RUNNER_PID_FILE) as f:
            pid = f.read().strip()
        if pid:
            subprocess.run(["kill", pid], capture_output=True)
        os.remove(RUNNER_PID_FILE)
    time.sleep(2)
    # Start new
    cmd = [
        os.path.join(BOT_DIR, "venv/bin/python"),
        os.path.join(BOT_DIR, "scripts/plutus_runner.py"),
        "--capital", "20.0", "--target", "1.0", "--interval", "900"
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(RUNNER_PID_FILE, 'w') as f:
        f.write(str(proc.pid))
    log(f"Runner restarted with PID {proc.pid}")
    return proc.pid


def main():
    log("═══ Health Check Start ═══")
    state = load_state()
    issues = []
    alerts = []

    # 1. Check disk
    disk_pct = check_disk()
    log(f"Disk usage: {disk_pct:.1f}%")
    if disk_pct > DISK_CRITICAL_PCT:
        issues.append(f"Disk critical: {disk_pct:.1f}%")
        alerts.append(f"💾 Disk CRITICAL: {disk_pct:.1f}% used")
    elif disk_pct > DISK_WARNING_PCT:
        issues.append(f"Disk warning: {disk_pct:.1f}%")

    # 2. Check runner
    runner_ok, runner_info = check_runner()
    log(f"Runner: {'OK' if runner_ok else 'DOWN'} ({runner_info})")
    if not runner_ok:
        issues.append(f"Runner down: {runner_info}")
        new_pid = restart_runner()
        alerts.append(f"🔄 Runner was down ({runner_info}). Restarted with PID {new_pid}")
        state["restart_count"] += 1

    # 3. Check API
    api_ok, api_data = check_api()
    log(f"API: {'OK' if api_ok else 'DOWN'} ({api_data if not api_ok else 'responding'})")
    if not api_ok:
        issues.append(f"API down: {api_data}")
        alerts.append(f"🔌 API is not responding: {api_data}")

    # 4. Check dashboard
    dash_ok, dash_info = check_dashboard()
    log(f"Dashboard: {'OK' if dash_ok else 'DOWN'} ({dash_info})")
    if not dash_ok:
        issues.append(f"Dashboard down: {dash_info}")

    # 5. Check cycle age (if API is up)
    if api_ok and isinstance(api_data, dict):
        last_update = api_data.get("last_update", "")
        if last_update:
            try:
                cycle_time = datetime.fromisoformat(last_update)
                age = (datetime.now() - cycle_time).total_seconds()
                log(f"Last cycle: {age:.0f}s ago")
                if age > MAX_CYCLE_AGE and api_data.get("status") == "running":
                    issues.append(f"Stale cycles: {age:.0f}s since last update")
                    alerts.append(f"⏰ No cycle for {age:.0f}s. Engine may be stuck.")
            except Exception:
                pass

    # Report
    if issues:
        log(f"Issues found: {len(issues)}")
        for issue in issues:
            log(f"  ⚠ {issue}")
        state["consecutive_errors"] += 1
    else:
        log("All systems OK")
        state["consecutive_errors"] = 0

    # Send alerts if needed
    if alerts and (time.time() - state.get("last_alert", 0)) > 300:  # Max 1 alert per 5 min
        send_telegram_alert("\n".join(alerts))
        state["last_alert"] = time.time()
        log(f"Telegram alert sent ({len(alerts)} issues)")

    save_state(state)
    log("═══ Health Check Complete ═══\n")


if __name__ == "__main__":
    main()
