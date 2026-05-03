#!/usr/bin/env python3
"""
Plutus Agent - Technical Indicators
Calculates standard trader indicators: RSI, MACD, Bollinger Bands, volume spikes
"""

import pandas as pd
import numpy as np

class TechnicalIndicators:
    @staticmethod
    def calculate_rsi(df: pd.DataFrame, period: int = 25) -> pd.Series:  # Tuned: 25 (was 14)
        """Relative Strength Index (RSI) - oversold <25, overbought >75"""
        close = df["close"]
        delta = close.diff()
        gain = delta.where(delta >0, 0)
        loss = -delta.where(delta <0, 0)
        
        avg_gain = gain.rolling(window=period).mean()
        avg_loss = loss.rolling(window=period).mean()
        
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return rsi

    @staticmethod
    def calculate_macd(df: pd.DataFrame, fast: int = 10, slow: int = 20, signal: int = 7) -> tuple:  # Tuned: 10/20/7 (was 12/26/9)
        """MACD (Moving Average Convergence Divergence) - crossovers signal buy/sell"""
        close = df["close"]
        ema_fast = close.ewm(span=fast, adjust=False).mean()
        ema_slow = close.ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def calculate_bollinger_bands(df: pd.DataFrame, period: int = 20, std_dev: int = 2) -> tuple:
        """Bollinger Bands - price touching lower band = buy, upper = sell"""
        close = df["close"]
        middle_band = close.rolling(window=period).mean()
        std = close.rolling(window=period).std()
        upper_band = middle_band + (std * std_dev)
        lower_band = middle_band - (std * std_dev)
        return upper_band, middle_band, lower_band

    @staticmethod
    def detect_volume_spike(df: pd.DataFrame, period: int = 20, threshold: float = 2.0) -> pd.Series:
        """Volume spike detection - volume > threshold * avg volume = unusual activity"""
        volume = df["volume"]
        avg_volume = volume.rolling(window=period).mean()
        spike = volume > (avg_volume * threshold)
        return spike

    @staticmethod
    def calculate_adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """ADX (Average Directional Index) - trend strength. >25 = strong trend, <20 = weak/choppy"""
        high = df["high"]
        low = df["low"]
        close = df["close"]
        
        # True Range
        tr1 = high - low
        tr2 = abs(high - close.shift(1))
        tr3 = abs(low - close.shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=period).mean()
        
        # Directional Movement
        plus_dm = high.diff()
        minus_dm = -low.diff()
        plus_dm = plus_dm.where((plus_dm > 0) & (plus_dm > minus_dm), 0)
        minus_dm = minus_dm.where((minus_dm > 0) & (minus_dm > plus_dm), 0)
        
        # Smoothed
        plus_di = 100 * (plus_dm.rolling(window=period).sum() / atr)
        minus_di = 100 * (minus_dm.rolling(window=period).sum() / atr)
        
        # ADX
        dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
        adx = dx.rolling(window=period).mean()
        return adx

    @staticmethod
    def calculate_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
        """ATR (Average True Range) - volatility measure for dynamic stop loss"""
        high = df["high"]
        low = df["low"]
        close = df["close"]
        
        tr1 = high - low
        tr2 = abs(high - close.shift(1))
        tr3 = abs(low - close.shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=period).mean()
        return atr

    @staticmethod
    def add_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
        """Add all indicators to the DataFrame"""
        df = df.copy()
        # RSI
        df["rsi"] = TechnicalIndicators.calculate_rsi(df)
        # MACD
        macd, signal, hist = TechnicalIndicators.calculate_macd(df)
        df["macd"] = macd
        df["macd_signal"] = signal
        df["macd_hist"] = hist
        # Bollinger Bands
        upper, middle, lower = TechnicalIndicators.calculate_bollinger_bands(df)
        df["bb_upper"] = upper
        df["bb_middle"] = middle
        df["bb_lower"] = lower
        # Volume Spike
        df["volume_spike"] = TechnicalIndicators.detect_volume_spike(df)
        # ADX (trend strength)
        df["adx"] = TechnicalIndicators.calculate_adx(df)
        # ATR (volatility)
        df["atr"] = TechnicalIndicators.calculate_atr(df)
        # Price change %
        df["price_change_pct"] = df["close"].pct_change() * 100
        return df

if __name__ == "__main__":
    # Test with saved BTC data
    import os
    data_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backtest_data", "btc_usdt_1h_30d.csv")
    if os.path.exists(data_path):
        df = pd.read_csv(data_path)
        df["open_time"] = pd.to_datetime(df["open_time"])
        print(f"=== Adding Indicators to {len(df)} rows ===")
        df = TechnicalIndicators.add_all_indicators(df)
        print(f"Columns: {df.columns.tolist()}")
        print(f"Last 3 rows:\n{df[['open_time', 'close', 'rsi', 'macd', 'bb_lower', 'volume_spike']].tail(3)}")
        # Save with indicators
        output_path = os.path.join(os.path.dirname(data_path), "btc_usdt_1h_30d_with_indicators.csv")
        df.to_csv(output_path, index=False)
        print(f"[INFO] Saved with indicators to {output_path}")
    else:
        print("[ERROR] BTC data not found. Run public_data_fetcher.py first.")
