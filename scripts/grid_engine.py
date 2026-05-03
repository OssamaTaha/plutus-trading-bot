#!/usr/bin/env python3
"""Grid Trading - Passive, works in sideways markets"""
import sys
sys.path.append('/home/vladni/trading-bot/scripts')
from decision_engine import PlutusDecisionEngine
import pandas as pd

class GridPlutus(PlutusDecisionEngine):
    def __init__(self, capital=20.0, daily_target=2.0):
        super().__init__(capital, daily_target, stop_loss_pct=0.02)  # 2% stop loss
        self.grid_levels = 10  # 10 buy/sell levels
        self.grid_profit_per_trade = capital * 0.005  # 0.5% per grid level
        self.position_size = capital * 0.05  # 5% per grid order ($1)
        
    def evaluate_symbol(self, symbol, df, use_sentiment=False):
        if df.empty or len(df) < 50:
            return {"signal": "none", "reason": "No data"}
        
        last = df.iloc[-1]
        
        # Grid: buy at support, sell at resistance
        low_50 = df['low'].tail(50).min()
        high_50 = df['high'].tail(50).max()
        grid_step = (high_50 - low_50) / self.grid_levels
        
        # Find nearest grid levels
        buy_level = low_50
        sell_level = high_50
        for i in range(self.grid_levels):
            level = low_50 + (i * grid_step)
            if last['close'] <= level and (i > 0 and last['close'] > low_50 + ((i-1) * grid_step)):
                buy_level = level
                sell_level = level + grid_step
                break
        
        signal = "none"
        reason = []
        
        if last['close'] <= buy_level * 1.001:  # 0.1% buffer
            signal = "buy"
            reason.append(f"Grid buy level ${buy_level:.2f}")
        elif last['close'] >= sell_level * 0.999:  # 0.1% buffer
            signal = "sell"
            reason.append(f"Grid sell level ${sell_level:.2f}")
        
        return {
            "signal": signal,
            "tech_signal": signal,
            "sent_signal": "none",
            "reason": ", ".join(reason),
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
        print(f"{symbol}: Avg Daily = ${result.get('avg_daily_profit', 0):.2f} | Win Rate = {result.get('win_rate', 0):.1f}% | Profit = ${result.get('total_profit', 0):.2f}")
