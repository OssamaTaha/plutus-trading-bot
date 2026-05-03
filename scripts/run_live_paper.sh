#!/bin/bash
# Plutus Live Paper Trader — Continuous Loop
# Runs every 15 minutes with real prices
cd /home/vladni/trading-bot

while true; do
    echo "====== $(date '+%Y-%m-%d %H:%M:%S') ======" >> logs/live_paper.log
    venv/bin/python scripts/live_paper_trader.py >> logs/live_paper.log 2>&1
    echo "" >> logs/live_paper.log
    sleep 900  # 15 minutes
done
