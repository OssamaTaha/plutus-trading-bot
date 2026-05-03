#!/usr/bin/env python3
"""Grid Trading - Fixed"""
import sys
sys.path.append('/home/vladni/trading-bot/scripts')
from decision_engine import PlutusDecisionEngine
import pandas as pd

class GridPlutus(PlutusDecisionEngine):
    def __init__(self, capital=20.0, daily_target=2.0):
        super().__init__(capital, daily_target, stop_loss_pct=0.02)
        self.grid_levels = 10
        self.position_size = capital * 0.05
        
    def evaluate_symbol(self, symbol, df, use_sentiment=False):
        if df.empty or len(df) < 50:
            return {"signal": "none", "reason": "No data", "symbol": symbol, "price": 0, "rsi": 50, "macd_hist": 0, "bb_position": 0.5}
        
        last = df.iloc[-1]
        low_50 = df['low'].tail(50).min()
        high_50 = df['high'].tail(50).max()
        grid_step = (high_50 - low_50) / self.grid_levels
        
        signal = "none"
        reason = []
        
        # Simple grid: buy if price near low_50, sell if near high_50
        if last['close'] <= low_50 * 1.002:
            signal = "buy"
            reason.append(f"Grid buy near low ${low_50:.2f}")
        elif last['close'] >= high_50 * 0.998:
            signal = "sell"
            reason.append(f"Grid sell near high ${high_50:.2f}")
        
        return {
            "signal": signal,
            "tech_signal": signal,
            "sent_signal": "none",
            "reason": ", ".join(reason),
            "symbol": symbol,
            "price": last['close'],
            "rsi": last['rsi'] if 'rsi' in df.columns else 50,
            "macd_hist": last['macd_hist'] if 'macd_hist' in df.columns else 0,
            "bb_position": 0.5
        }

if __name__ == '__main__':
    import json
    print("=== Grid Trading Backtest (30d) ===")
    for symbol in ['BTCUSDT', 'ETHUSDT']:
        engine = GridPlutus()
        result = engine.run_backtest(symbol=symbol, days=30, use_sentiment=False)
        print(f"{symbol}: Avg Daily = ${result.get('avg_daily_profit', 0):.2f} | Win Rate = {result.get('win_rate', 0):.1f}%")
