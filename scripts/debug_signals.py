#!/usr/bin/env python3
import pandas as pd
from technical_indicators import TechnicalIndicators
from public_data_fetcher import PublicDataFetcher

fetcher = PublicDataFetcher()
df = fetcher.get_binance_klines('BTCUSDT', '1h', 30*24)
df = TechnicalIndicators.add_all_indicators(df)

# Check conditions
rsi_low = (df['rsi'] < 30).sum()
bb_low = (df['close'] < df['bb_lower']).sum()
both = ((df['rsi'] < 30) & (df['close'] < df['bb_lower'])).sum()

print(f'Total rows: {len(df)}')
print(f'RSI < 30: {rsi_low} times')
print(f'Price < BB lower: {bb_low} times')
print(f'Both: {both} times')

# Check RSI > 70
rsi_high = (df['rsi'] > 70).sum()
bb_high = (df['close'] > df['bb_upper']).sum()
print(f'RSI > 70: {rsi_high} times')
print(f'Price > BB upper: {bb_high} times')

# Check MA trend
ma50 = df['close'].rolling(50).mean()
ma200 = df['close'].rolling(200).mean()
trend_ok = (ma200.iloc[-1] is not None and ma50.iloc[-1] > ma200.iloc[-1])
print(f'Trend bullish (50>200): {trend_ok}')
print(f'Last RSI: {df["rsi"].iloc[-1]:.2f}')
print(f'Last close: {df["close"].iloc[-1]:.2f}')
print(f'Last BB lower: {df["bb_lower"].iloc[-1]:.2f}')

# Check volume
avg_vol = df['volume'].rolling(20).mean().iloc[-1]
last_vol = df['volume'].iloc[-1]
print(f'Last volume: {last_vol:.0f}')
print(f'Avg volume: {avg_vol:.0f}')
print(f'Volume > 1.5x avg: {last_vol > avg_vol * 1.5}')
