#!/usr/bin/env python3
"""Momentum Scalping - 5m timeframe"""
import sys
sys.path.append('/home/vladni/trading-bot/scripts')
from decision_engine import PlutusDecisionEngine
import pandas as pd

class ScalpPlutus(PlutusDecisionEngine):
    def __init__(self, capital=20.0, daily_target=2.0):
        super().__init__(capital, daily_target, stop_loss_pct=0.01)
        self.position_size = capital * 0.20  # 20% per trade
        
    def evaluate_symbol(self, symbol, df, use_sentiment=False):
        if df.empty or len(df) < 5:
            return {"signal": "none", "reason": "No data", "symbol": symbol, "price": 0, "rsi": 50, "macd_hist": 0, "bb_position": 0.5}
        
        last = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else last
        
        signal = "none"
        reason = []
        
        # Extreme RSI
        if 'rsi' in df.columns:
            if last['rsi'] < 5:
                signal = "buy"
                reason.append(f"RSI extreme oversold ({last['rsi']:.2f})")
            elif last['rsi'] > 95:
                signal = "sell"
                reason.append(f"RSI extreme overbought ({last['rsi']:.2f})")
        
        # Quick MACD
        if 'macd' in df.columns and 'macd_signal' in df.columns:
            if last['macd'] > last['macd_signal'] and prev['macd'] <= prev['macd_signal']:
                signal = "buy" if signal != "sell" else "none"
                reason.append("MACD bullish crossover")
            elif last['macd'] < last['macd_signal'] and prev['macd'] >= prev['macd_signal']:
                signal = "sell" if signal != "buy" else "none"
                reason.append("MACD bearish crossover")
        
        return {
            "signal": signal,
            "tech_signal": signal,
            "sent_signal": "none",
            "reason": ", ".join(reason) if reason else "No scalping opportunity",
            "symbol": symbol,
            "price": last['close'],
            "rsi": last['rsi'] if 'rsi' in df.columns else 50,
            "macd_hist": last['macd_hist'] if 'macd_hist' in df.columns else 0,
            "bb_position": 0.5
        }

if __name__ == '__main__':
    from public_data_fetcher import PublicDataFetcher
    from technical_indicators import TechnicalIndicators
    import json
    
    fetcher = PublicDataFetcher()
    print("=== Momentum Scalping (5m, 30d) ===")
    
    for symbol in ['BTCUSDT', 'ETHUSDT']:
        print(f"\n=== {symbol} ===")
        df = fetcher.get_binance_klines(symbol=symbol, interval="5m", limit=8640)
        if df.empty:
            print("No data")
            continue
        
        df = TechnicalIndicators.add_all_indicators(df)
        
        engine = ScalpPlutus()
        engine.current_position = None
        engine.daily_profit = 0.0
        engine.trades_today = []
        
        total_profit = 0.0
        trades = 0
        wins = 0
        
        for idx in range(1, len(df)):
            signal = engine.evaluate_symbol(symbol, df.iloc[:idx+1])
            if signal['signal'] != 'none':
                trade = engine.execute_trade(signal)
                if trade['executed']:
                    trades += 1
                    if trade.get('profit', 0) > 0:
                        wins += 1
                    total_profit += trade.get('profit', 0)
        
        avg_daily = total_profit / 30
        win_rate = (wins / trades * 100) if trades > 0 else 0
        print(f"Total Profit: ${total_profit:.2f} | Avg Daily: ${avg_daily:.2f} | Trades: {trades} | Win Rate: {win_rate:.1f}%")
