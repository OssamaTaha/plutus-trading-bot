#!/usr/bin/env python3
"""Plutus Monitor API — v2.2 (realtime paper trading)"""
from http.server import HTTPServer, BaseHTTPRequestHandler
import json, os, subprocess, sys, urllib.request, urllib.parse
from datetime import datetime
from urllib.parse import urlparse, parse_qs

BOT_DIR = "/home/vladni/trading-bot"
DATA_DIR = os.path.join(BOT_DIR, "backtest_data")
LOG_DIR = os.path.join(BOT_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "plutus_runner.log")
PAPER_LOG = os.path.join(LOG_DIR, "paper_trading.log")
DB_PATH = os.path.join(BOT_DIR, "plutus_alpha.duckdb")
RUNNER_PID_FILE = os.path.join(BOT_DIR, ".runner.pid")

running_processes = {}

SYMBOLS = [
    "BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","XRPUSDT",
    "DOGEUSDT","ADAUSDT","AVAXUSDT","DOTUSDT","MATICUSDT",
    "LINKUSDT","UNIUSDT","ATOMUSDT","NEARUSDT","APTUSDT",
    "LTCUSDT","FILUSDT","TRXUSDT","ARBUSDT","OPUSDT",
]

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        p = urlparse(self.path)
        routes = {
            "/api/status": self.h_status,
            "/api/trades": self.h_trades,
            "/api/backtest": self.h_backtest,
            "/api/backtest/latest": self.h_latest_backtest,
            "/api/logs": self.h_logs,
            "/api/paper-logs": self.h_paper_logs,
            "/api/results": self.h_results,
            "/api/prices": self.h_prices,
            "/api/equity": self.h_equity,
            "/api/signals": self.h_signals,
            "/api/positions": self.h_positions,
            "/api/scan_results": self.h_scan_results,
        }
        h = routes.get(p.path)
        if h:
            h(p)
        else:
            self.send_json({"error": "Not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path)
        if p.path == "/backtest/run":
            self.h_backtest_run(p)
        elif p.path == "/paper/start":
            self.h_paper_start()
        elif p.path == "/paper/stop":
            self.h_paper_stop()
        elif p.path == "/kill":
            self.h_kill()
        elif p.path == "/api/control":
            self.h_api_control(p)
        else:
            self.send_json({"error": "Not found"}, 404)

    def send_json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data, default=str).encode())

    # ── Status ─────────────────────────────────────────────────────────────
    def h_status(self, p):
        # Check if runner is running
        runner_running = False
        runner_pid = None
        if os.path.exists(RUNNER_PID_FILE):
            with open(RUNNER_PID_FILE) as f:
                runner_pid = f.read().strip()
            if runner_pid:
                r = subprocess.run(["ps", "-p", runner_pid, "-o", "pid="], capture_output=True, text=True)
                runner_running = r.returncode == 0

        # Also check for old engine processes
        r2 = subprocess.run(["pgrep", "-f", "supercharged_engine.py"], capture_output=True, text=True)
        old_running = r2.returncode == 0

        running = runner_running or old_running

        # Get latest state from DuckDB
        capital, profit, trades_count, wr, open_pos = 20.0, 0.0, 0, 0.0, 0
        try:
            import duckdb
            conn = duckdb.connect(DB_PATH, read_only=True)
            # Latest equity
            row = conn.execute("SELECT capital, total_profit, open_positions FROM equity_curve ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                capital, profit, open_pos = row[0], row[1], row[2]
            # Trade count
            row2 = conn.execute("SELECT COUNT(*) FROM trades").fetchone()
            if row2:
                trades_count = row2[0]
            # Win rate
            row3 = conn.execute("SELECT COUNT(CASE WHEN pnl_usd > 0 THEN 1 END), COUNT(*) FROM trades").fetchone()
            if row3 and row3[1] > 0:
                wr = round(row3[0] / row3[1] * 100, 1)
            conn.close()
        except Exception:
            pass

        self.send_json({
            "status": "running" if running else "stopped",
            "runner_pid": runner_pid,
            "capital": capital,
            "daily_profit": profit,
            "daily_target": 1.0,
            "total_trades": trades_count,
            "win_rate": wr,
            "open_positions": open_pos,
            "target_met": bool(profit >= 1.0),
            "last_update": datetime.now().isoformat(),
        })

    # ── Trades ──────────────────────────────────────────────────────────────
    def h_trades(self, p):
        params = parse_qs(p.query)
        limit = int(params.get("limit", ["50"])[0])
        trades = []
        try:
            import duckdb
            conn = duckdb.connect(DB_PATH, read_only=True)
            rows = conn.execute("""
                SELECT symbol, strategy, entry_price, exit_price, size_usd,
                       pnl_usd, pnl_pct, exit_reason, timestamp
                FROM trades ORDER BY id DESC LIMIT ?
            """, [limit]).fetchall()
            for r in rows:
                trades.append({
                    "symbol": r[0], "strategy": r[1],
                    "entry_price": r[2], "exit_price": r[3],
                    "size_usd": r[4], "pnl_usd": r[5], "pnl_pct": r[6],
                    "exit_reason": r[7], "exit_time": str(r[8])
                })
            conn.close()
        except Exception:
            pass
        self.send_json({"trades": trades})

    # ── Equity Curve ───────────────────────────────────────────────────────
    def h_equity(self, p):
        params = parse_qs(p.query)
        limit = int(params.get("limit", ["100"])[0])
        curve = []
        try:
            import duckdb
            conn = duckdb.connect(DB_PATH, read_only=True)
            rows = conn.execute("""
                SELECT timestamp, capital, total_profit, unrealized_pnl, open_positions
                FROM equity_curve ORDER BY id DESC LIMIT ?
            """, [limit]).fetchall()
            for r in rows:
                curve.append({
                    "time": str(r[0]), "capital": r[1],
                    "total_profit": r[2], "unrealized_pnl": r[3],
                    "open_positions": r[4]
                })
            conn.close()
        except Exception:
            pass
        curve.reverse()
        self.send_json({"equity_curve": curve})

    # ── Signals Log ────────────────────────────────────────────────────────
    def h_signals(self, p):
        params = parse_qs(p.query)
        limit = int(params.get("limit", ["50"])[0])
        signals = []
        try:
            import duckdb
            conn = duckdb.connect(DB_PATH, read_only=True)
            rows = conn.execute("""
                SELECT timestamp, symbol, strategy, signal, confidence, reason, trend_bias, price, rsi
                FROM signals_log ORDER BY id DESC LIMIT ?
            """, [limit]).fetchall()
            for r in rows:
                signals.append({
                    "time": str(r[0]), "symbol": r[1], "strategy": r[2],
                    "signal": r[3], "confidence": r[4], "reason": r[5],
                    "trend_bias": r[6], "price": r[7], "rsi": r[8]
                })
            conn.close()
        except Exception:
            pass
        self.send_json({"signals": signals})

    # ── Positions ──────────────────────────────────────────────────────────
    def h_positions(self, p):
        # Read from live state file
        state_file = os.path.join(DATA_DIR, "live_paper_state.json")
        positions = []
        if os.path.exists(state_file):
            try:
                with open(state_file) as f:
                    d = json.load(f)
                positions = d.get("positions", [])
            except Exception:
                pass
        self.send_json({"positions": positions})

    # ── Scan Results ───────────────────────────────────────────────────────
    def h_scan_results(self, p):
        params = parse_qs(p.query)
        symbol = params.get("symbol", [None])[0]
        results = []
        try:
            import duckdb
            conn = duckdb.connect(DB_PATH, read_only=True)
            if symbol:
                rows = conn.execute("""
                    SELECT timestamp, symbol, strategy, signal, confidence, reason, trend_bias, price, rsi
                    FROM signals_log WHERE symbol = ? ORDER BY id DESC LIMIT 20
                """, [symbol]).fetchall()
            else:
                rows = conn.execute("""
                    SELECT timestamp, symbol, strategy, signal, confidence, reason, trend_bias, price, rsi
                    FROM signals_log ORDER BY id DESC LIMIT 20
                """).fetchall()
            for r in rows:
                results.append({
                    "time": str(r[0]), "symbol": r[1], "strategy": r[2],
                    "signal": r[3], "confidence": r[4], "reason": r[5],
                    "trend_bias": r[6], "price": r[7], "rsi": r[8]
                })
            conn.close()
        except Exception:
            pass
        self.send_json({"scan_results": results})

    # ── Backtest ───────────────────────────────────────────────────────────
    def h_backtest(self, p):
        params = parse_qs(p.query)
        days = int(params.get("days", ["7"])[0])
        cap = float(params.get("capital", ["20.0"])[0])
        r = subprocess.run(
            [sys.executable, os.path.join(BOT_DIR, "scripts", "supercharged_engine.py"),
             "--mode", "backtest", "--days", str(days), "--capital", str(cap)],
            capture_output=True, text=True, timeout=300
        )
        if r.returncode == 0:
            self.send_json({"status": "complete", "results": self._latest()})
        else:
            self.send_json({"status": "error", "stderr": r.stderr[-500:]}, 500)

    def h_latest_backtest(self, p):
        self.send_json(self._latest())

    def h_results(self, p):
        self.send_json(self._latest())

    # ── Logs ───────────────────────────────────────────────────────────────
    def h_logs(self, p):
        params = parse_qs(p.query)
        n = int(params.get("lines", ["100"])[0])
        log_file = LOG_FILE if os.path.exists(LOG_FILE) else os.path.join(LOG_DIR, "plutus.log")
        if not os.path.exists(log_file):
            self.send_json({"logs": ["No logs yet"]})
            return
        r = subprocess.run(["tail", "-n", str(n), log_file], capture_output=True, text=True)
        self.send_json({"logs": r.stdout.split("\n") if r.stdout else []})

    def h_paper_logs(self, p):
        params = parse_qs(p.query)
        n = int(params.get("lines", ["200"])[0])
        if not os.path.exists(PAPER_LOG):
            self.send_json({"logs": ["No paper trading logs yet. Start the engine first."]})
            return
        r = subprocess.run(["tail", "-n", str(n), PAPER_LOG], capture_output=True, text=True)
        self.send_json({"logs": r.stdout.split("\n") if r.stdout else []})

    # ── Prices ─────────────────────────────────────────────────────────────
    def h_prices(self, p):
        prices = []
        for sym in SYMBOLS:
            try:
                url = f"https://api.binance.com/api/v3/ticker/24hr?symbol={sym}"
                req = urllib.request.Request(url, headers={"User-Agent": "Plutus/2.2"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    item = json.loads(resp.read())
                    prices.append({
                        "symbol": item["symbol"], "price": float(item["lastPrice"]),
                        "change_24h": float(item["priceChangePercent"]),
                        "volume_24h": float(item["quoteVolume"]),
                        "high_24h": float(item["highPrice"]),
                        "low_24h": float(item["lowPrice"]),
                    })
            except:
                continue
        self.send_json(prices)

    # ── Control ────────────────────────────────────────────────────────────
    def h_backtest_run(self, p):
        params = parse_qs(p.query)
        days = params.get("days", ["7"])[0]
        cmd = [sys.executable, os.path.join(BOT_DIR, "scripts", "supercharged_engine.py"),
               "--mode", "backtest", "--days", days]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        running_processes["backtest"] = proc
        self.send_json({"status": "started", "pid": proc.pid, "message": f"Backtest started ({days}d)"})

    def h_paper_start(self):
        if os.path.exists(RUNNER_PID_FILE):
            with open(RUNNER_PID_FILE) as f:
                pid = f.read().strip()
            r = subprocess.run(["ps", "-p", pid, "-o", "pid="], capture_output=True, text=True)
            if r.returncode == 0:
                self.send_json({"status": "already_running", "pid": int(pid)})
                return

        cmd = [sys.executable, os.path.join(BOT_DIR, "scripts", "plutus_runner.py"),
               "--capital", "20.0", "--target", "1.0", "--interval", "900"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with open(RUNNER_PID_FILE, "w") as f:
            f.write(str(proc.pid))
        self.send_json({"status": "started", "pid": proc.pid, "message": "Paper trading v2.0 started"})

    def h_paper_stop(self):
        if not os.path.exists(RUNNER_PID_FILE):
            self.send_json({"status": "not_running", "message": "No paper trading running"})
            return
        with open(RUNNER_PID_FILE) as f:
            pid = f.read().strip()
        subprocess.run(["kill", pid])
        os.remove(RUNNER_PID_FILE)
        self.send_json({"status": "stopped", "message": "Paper trading stopped"})

    def h_kill(self):
        killed = []
        for n, proc in list(running_processes.items()):
            proc.terminate()
            killed.append(n)
            del running_processes[n]
        # Also stop runner
        if os.path.exists(RUNNER_PID_FILE):
            with open(RUNNER_PID_FILE) as f:
                pid = f.read().strip()
            subprocess.run(["kill", pid], capture_output=True)
            os.remove(RUNNER_PID_FILE)
            killed.append("runner")
        self.send_json({"status": "killed", "processes": killed})

    def h_api_control(self, p):
        params = parse_qs(p.query)
        action = params.get("action", ["start"])[0]
        if action == "start":
            return self.h_paper_start()
        elif action == "stop":
            return self.h_paper_stop()
        elif action == "backtest":
            self.h_backtest_run(p)
        else:
            self.send_json({"error": "Unknown action"}, 400)

    def _latest(self):
        p = os.path.join(DATA_DIR, "supercharged_results.json")
        if os.path.exists(p):
            with open(p) as f:
                return json.load(f)
        return {}

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    s = HTTPServer(("0.0.0.0", 8012), Handler)
    print("Plutus Monitor API v2.2 on :8012")
    s.serve_forever()
