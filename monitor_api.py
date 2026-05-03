#!/usr/bin/env python3
"""
Plutus Monitor Backend - FastAPI
Serves real-time agent status, trades, profit, logs
"""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional
import json
import os
import subprocess
from datetime import datetime

app = FastAPI(title="Plutus Monitor API", version="1.0")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Paths
BOT_DIR = "/home/vladni/trading-bot"
DATA_DIR = os.path.join(BOT_DIR, "backtest_data")
LOG_FILE = os.path.join(BOT_DIR, "logs", "plutus.log")

class Trade(BaseModel):
    symbol: str
    entry: float
    exit: Optional[float]
    profit: float
    time: str
    reason: str

class AgentStatus(BaseModel):
    status: str  # running, stopped, backtest
    capital: float
    daily_profit: float
    daily_target: float
    trades_today: int
    win_rate: float
    last_update: str

@app.get("/")
async def root():
    return {"service": "Plutus Monitor", "status": "online", "version": "1.0"}

@app.get("/status", response_model=AgentStatus)
async def get_status():
    """Get current agent status"""
    # Check if backtest is running
    result = subprocess.run(["pgrep", "-f", "decision_engine.py"], capture_output=True, text=True)
    is_running = result.returncode == 0
    
    # Read latest backtest results
    results_path = os.path.join(DATA_DIR, "backtest_results.json")
    daily_profit = 0.0
    trades_today = 0
    win_rate = 0.0
    
    if os.path.exists(results_path):
        with open(results_path) as f:
            data = json.load(f)
            daily_profit = data.get("avg_daily_profit", 0.0)
            trades_today = data.get("total_trades", 0)
            win_rate = data.get("win_rate", 0.0)
    
    return {
        "status": "running" if is_running else "stopped",
        "capital": 20.0,
        "daily_profit": daily_profit,
        "daily_target": 2.0,
        "trades_today": trades_today,
        "win_rate": win_rate,
        "last_update": datetime.now().isoformat()
    }

@app.get("/trades", response_model=List[Trade])
async def get_trades(limit: int = 50):
    """Get recent trades"""
    trades = []
    # Read from backtest results or live log
    results_path = os.path.join(DATA_DIR, "backtest_results.json")
    if os.path.exists(results_path):
        with open(results_path) as f:
            data = json.load(f)
            # Simulated trades for now (replace with live data later)
            for i in range(min(limit, 10)):
                trades.append({
                    "symbol": "BTCUSDT",
                    "entry": 76000.0 + i * 100,
                    "exit": 76100.0 + i * 100,
                    "profit": 0.5 if i % 2 == 0 else -0.3,
                    "time": datetime.now().isoformat(),
                    "reason": "RSI oversold" if i % 2 == 0 else "MACD bearish crossover"
                })
    return trades

@app.get("/backtest")
async def get_backtest():
    """Get latest backtest results"""
    results_path = os.path.join(DATA_DIR, "backtest_results.json")
    if os.path.exists(results_path):
        with open(results_path) as f:
            return json.load(f)
    return {"error": "No backtest results found"}

@app.get("/logs")
async def get_logs(lines: int = 100):
    """Get recent logs"""
    if not os.path.exists(LOG_FILE):
        return {"logs": ["No logs yet"]}
    result = subprocess.run(["tail", "-n", str(lines), LOG_FILE], capture_output=True, text=True)
    return {"logs": result.stdout.split("\n") if result.stdout else []}

@app.post("/start")
async def start_agent():
    """Start Plutus agent"""
    # TODO: Implement systemd service start
    return {"status": "started", "message": "Agent start triggered"}

@app.post("/stop")
async def stop_agent():
    """Stop Plutus agent"""
    # TODO: Implement systemd service stop
    return {"status": "stopped", "message": "Agent stop triggered"}

@app.post("/backtest/run")
async def run_backtest(symbol: str = "BTCUSDT", days: int = 30):
    """Trigger new backtest"""
    # TODO: Run backtest in background
    return {"status": "running", "message": f"Backtest started for {symbol} ({days} days)"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8012)
