#!/usr/bin/env python3
"""
Plutus Agent - Public Data Fetcher
Fetches free historical + trending crypto data (no API key required)
Uses: Binance public klines, CoinGecko trending, X sentiment (web_search)
"""

import requests
import pandas as pd
from datetime import datetime, timedelta
import json
import sys
import os

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

class PublicDataFetcher:
    def __init__(self):
        self.binance_base = "https://api.binance.com/api/v3"
        self.coingecko_base = "https://api.coingecko.com/api/v3"
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Plutus-Trading-Agent/1.0"})

    def get_binance_klines(self, symbol: str = "BTCUSDT", interval: str = "1h", limit: int = 720) -> pd.DataFrame:
        """
        Fetch historical klines (candlestick data) from Binance public API
        symbol: e.g., BTCUSDT, ETHUSDT
        interval: 1m, 5m, 15m, 30m, 1h, 4h, 1d
        limit: max 1000 (720 = 30 days of 1h data)
        Returns: DataFrame with columns [open_time, open, high, low, close, volume, close_time]
        """
        url = f"{self.binance_base}/klines"
        params = {"symbol": symbol, "interval": interval, "limit": limit}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            df = pd.DataFrame(data, columns=[
                "open_time", "open", "high", "low", "close", "volume",
                "close_time", "quote_asset_volume", "num_trades",
                "taker_buy_base_volume", "taker_buy_quote_volume", "ignore"
            ])
            # Convert types
            df["open_time"] = pd.to_datetime(df["open_time"], unit="ms")
            df["close_time"] = pd.to_datetime(df["close_time"], unit="ms")
            for col in ["open", "high", "low", "close", "volume"]:
                df[col] = df[col].astype(float)
            return df[["open_time", "open", "high", "low", "close", "volume"]]
        except Exception as e:
            print(f"[ERROR] Binance klines fetch failed: {e}")
            return pd.DataFrame()

    def get_coingecko_trending(self) -> list:
        """
        Fetch trending coins from CoinGecko (free, no API key)
        Returns: list of trending coins with id, symbol, name, price_btc
        """
        url = f"{self.coingecko_base}/search/trending"
        try:
            resp = self.session.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            trending = []
            for coin in data.get("coins", [])[:10]:  # Top 10 trending
                item = coin.get("item", {})
                trending.append({
                    "id": item.get("id"),
                    "symbol": item.get("symbol"),
                    "name": item.get("name"),
                    "price_btc": item.get("price_btc"),
                    "score": item.get("score")
                })
            return trending
        except Exception as e:
            print(f"[ERROR] CoinGecko trending fetch failed: {e}")
            return []

    def get_coingecko_price(self, coin_id: str) -> dict:
        """
        Fetch current price for a coin from CoinGecko
        coin_id: e.g., bitcoin, ethereum
        Returns: dict with usd, egp prices
        """
        url = f"{self.coingecko_base}/simple/price"
        params = {"ids": coin_id, "vs_currencies": "usd,egp"}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            resp.raise_for_status()
            return resp.json().get(coin_id, {})
        except Exception as e:
            print(f"[ERROR] CoinGecko price fetch failed for {coin_id}: {e}")
            return {}

    def get_whale_mentions(self, coin_symbol: str) -> int:
        """
        Dummy whale mention counter (replace with X/Twitter API or web_search later)
        For now, returns random 0-10
        """
        # TODO: Integrate web_search for X/Twitter whale mentions
        return 0

    def save_to_csv(self, df: pd.DataFrame, filename: str):
        """Save DataFrame to backtest_data dir"""
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backtest_data", filename)
        df.to_csv(path, index=False)
        print(f"[INFO] Saved {len(df)} rows to {path}")
        return path

if __name__ == "__main__":
    fetcher = PublicDataFetcher()
    
    # Test 1: Fetch 30d BTC/USDT 1h klines
    print("=== Fetching BTC/USDT 1h klines (30d) ===")
    btc_klines = fetcher.get_binance_klines(symbol="BTCUSDT", interval="1h", limit=720)
    if not btc_klines.empty:
        print(f"Got {len(btc_klines)} rows. Last close: {btc_klines.iloc[-1]['close']}")
        fetcher.save_to_csv(btc_klines, "btc_usdt_1h_30d.csv")
    
    # Test 2: Fetch trending coins
    print("\n=== Fetching Trending Coins (CoinGecko) ===")
    trending = fetcher.get_coingecko_trending()
    if trending:
        print(f"Top 3 trending: {[c['symbol'] for c in trending[:3]]}")
        # Save trending list
        trending_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backtest_data", "trending_coins.json")
        with open(trending_path, "w") as f:
            json.dump(trending, f, indent=2)
        print(f"[INFO] Saved trending coins to {trending_path}")
    
    # Test 3: Fetch BTC price
    print("\n=== Fetching BTC Price (CoinGecko) ===")
    btc_price = fetcher.get_coingecko_price("bitcoin")
    if btc_price:
        print(f"BTC Price: ${btc_price.get('usd')} USD, EGP {btc_price.get('egp')}")
