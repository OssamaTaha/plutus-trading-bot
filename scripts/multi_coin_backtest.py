#!/usr/bin/env python3
"""Multi-coin backtest: BTC, ETH, top trending from CoinGecko"""
import sys
sys.path.append('/home/vladni/trading-bot/scripts')
from decision_engine import PlutusDecisionEngine
from public_data_fetcher import PublicDataFetcher
import json

fetcher = PublicDataFetcher()
engine = PlutusDecisionEngine(capital=20.0, daily_target=2.0, stop_loss_pct=0.03)

# Get trending coins
trending = fetcher.get_coingecko_trending()
coins_to_test = ["BTCUSDT", "ETHUSDT"]
if trending:
    for c in trending[:3]:
        symbol = c['symbol'] + "USDT"
        if symbol not in coins_to_test:
            coins_to_test.append(symbol)

print("=== Multi-Coin Backtest (30d each) ===")
results = {}
for symbol in coins_to_test:
    engine = PlutusDecisionEngine(capital=20.0, daily_target=2.0, stop_loss_pct=0.03)
    result = engine.run_backtest(symbol=symbol, days=30, use_sentiment=False)
    results[symbol] = result
    print(f"{symbol:12} Avg Daily: ${result.get('avg_daily_profit', 0):.2f} | Win Rate: {result.get('win_rate', 0):.1f}% | Profit: ${result.get('total_profit', 0):.2f}")

# Save combined results
with open('/home/vladni/trading-bot/backtest_data/multi_coin_results.json', 'w') as f:
    json.dump(results, f, indent=2)
print("\n[INFO] Saved multi-coin results to backtest_data/multi_coin_results.json")
