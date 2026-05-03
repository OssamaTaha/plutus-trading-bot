#!/usr/bin/env python3
"""3-Day Backtest with LLM Sentiment (OpenRouter free model)"""
import sys
import os
import json
import pandas as pd
from datetime import datetime

sys.path.append('/home/vladni/trading-bot/scripts')

from decision_engine import PlutusDecisionEngine
from technical_indicators import TechnicalIndicators

# 3-day test with LLM sentiment
engine = PlutusDecisionEngine(capital=20.0, daily_target=0.50, stop_loss_atr_mult=2.0)

print("=== 3-Day Backtest with LLM Sentiment (OpenRouter free model) ===")
print("This will take ~5-10 minutes (72 API calls to OpenRouter)...\n")

# Fetch 3 days of data
df = engine.fetcher.get_binance_klines('BTCUSDT', '1h', 3*24)
if df.empty:
    print("[ERROR] No data fetched")
    sys.exit(1)

df = TechnicalIndicators.add_all_indicators(df)
print(f"Data loaded: {len(df)} hourly candles\n")

# Run backtest WITH LLM sentiment
results = engine.run_backtest(symbol='BTCUSDT', days=3, use_sentiment=True)

print("\n=== Results (WITH LLM Sentiment) ===")
print(json.dumps(results, indent=2))

# Compare with WITHOUT LLM
engine2 = PlutusDecisionEngine(capital=20.0, daily_target=0.50)
results_no_llm = engine2.run_backtest(symbol='BTCUSDT', days=3, use_sentiment=False)

print("\n=== Results (WITHOUT LLM Sentiment) ===")
print(json.dumps(results_no_llm, indent=2))

# Save comparison
comparison = {
    "with_llm": results,
    "without_llm": results_no_llm,
    "improvement": {
        "win_rate_delta": results.get('win_rate', 0) - results_no_llm.get('win_rate', 0),
        "profit_delta": results.get('total_profit', 0) - results_no_llm.get('total_profit', 0)
    }
}

output_path = '/home/vladni/trading-bot/backtest_data/llm_sentiment_comparison.json'
with open(output_path, 'w') as f:
    json.dump(comparison, f, indent=2)

print(f"\n[INFO] Saved comparison to {output_path}")

# Summary
print("\n=== SUMMARY ===")
print(f"WITH LLM    - Win Rate: {results.get('win_rate', 0)}%, Profit: ${results.get('total_profit', 0)}")
print(f"WITHOUT LLM - Win Rate: {results_no_llm.get('win_rate', 0)}%, Profit: ${results_no_llm.get('total_profit', 0)}")
print(f"Improvement   - Win Rate: {comparison['improvement']['win_rate_delta']:+.1f}%, Profit: ${comparison['improvement']['profit_delta']:+.2f}")
