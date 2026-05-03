#!/usr/bin/env python3
import sys
sys.path.append('/home/vladni/trading-bot/scripts')
from decision_engine import PlutusDecisionEngine

class ImprovedPlutus(PlutusDecisionEngine):
    def __init__(self, capital=20.0, daily_target=2.0):
        super().__init__(capital, daily_target, stop_loss_pct=0.015)  # 1.5% stop loss
        self.position_size = capital * 0.10  # 10% per trade ($2)
        self.rsi_oversold = 20
        self.rsi_overbought = 80
        
    def evaluate_symbol(self, symbol, df, use_sentiment=False):
        result = super().evaluate_symbol(symbol, df, use_sentiment)
        if 'rsi' in df.columns and len(df) > 0:
            last = df.iloc[-1]
            if last['rsi'] < self.rsi_oversold:
                result['signal'] = 'buy'
                result['reason'] += f" | RSI oversold ({last['rsi']:.2f})"
            elif last['rsi'] > self.rsi_overbought:
                result['signal'] = 'sell'
                result['reason'] += f" | RSI overbought ({last['rsi']:.2f})"
        return result

if __name__ == '__main__':
    import json
    print("=== Improved Engine Backtest (30d) ===")
    for symbol in ['BTCUSDT', 'ETHUSDT']:
        engine = ImprovedPlutus()
        result = engine.run_backtest(symbol=symbol, days=30, use_sentiment=False)
        print(f"{symbol}: Avg Daily = ${result.get('avg_daily_profit', 0):.2f} | Win Rate = {result.get('win_rate', 0):.1f}%")
