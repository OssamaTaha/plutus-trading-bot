#!/usr/bin/env python3
"""Breakout Strategy - Better for small capital ($20)"""
import sys
sys.path.append('/home/vladni/trading-bot/scripts')
from decision_engine import PlutusDecisionEngine
import pandas as pd

class BreakoutPlutus(PlutusDecisionEngine):
    def __init__(self, capital=20.0, daily_target=2.0):
        super().__init__(capital, daily_target, stop_loss_pct=0.015)
        self.position_size = capital * 0.15  # 15% per trade ($3)
        
    def evaluate_symbol(self, symbol, df, use_sentiment=False):
        if df.empty or len(df) < 20:
            return {"signal": "none", "reason": "No data"}
        
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else last
        
        # Breakout: price breaks 20-period high (buy) or low (sell)
        high_20 = df['high'].tail(20).max()
        low_20 = df['low'].tail(20).min()
        
        signal = "none"
        reason = []
        
        if last['close'] > high_20:
            signal = "buy"
            reason.append(f"Breakout above 20-period high ({last['close']:.2f} > {high_20:.2f})")
        elif last['close'] < low_20:
            signal = "sell"
            reason.append(f"Breakdown below 20-period low ({last['close']:.2f} < {low_20:.2f})")
        
        # Volume confirmation
        avg_vol = df['volume'].tail(20).mean()
        if last['volume'] > avg_vol * 1.5:
            reason.append("Volume confirmation")
        
        return {
            "signal": signal,
            "tech_signal": signal,
            "sent_signal": "none",
            "reason": ", ".join(reason) if reason else "No breakout",
            "price": last['close'],
            "rsi": last['rsi'] if 'rsi' in df.columns else 50,
            "macd_hist": last['macd_hist'] if 'macd_hist' in df.columns else 0,
            "bb_position": 0.5
        }

if __name__ == '__main__':
    from public_data_fetcher import PublicDataFetcher
    import json
    
    fetcher = PublicDataFetcher()
    print("=== Breakout Strategy Backtest (30d) ===")
    
    for symbol in ['BTCUSDT', 'ETHUSDT']:
        engine = BreakoutPlutus()
        # Need to override run_backtest to use our evaluate
        result = engine.run_backtest(symbol=symbol, days=30, use_sentiment=False)
        print(f"{symbol}: Avg Daily = ${result.get('avg_daily_profit', 0):.2f} | Win Rate = {result.get('win_rate', 0):.1f}% | Profit = ${result.get('total_profit', 0):.2f}")
