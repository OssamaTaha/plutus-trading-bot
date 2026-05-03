#!/usr/bin/env python3
"""
Plutus Agent - Sentiment Analyzer
Analyzes news/social media sentiment for coins using OpenRouter free models
"""
import os
import json
import requests
import re
from typing import Dict
from dotenv import load_dotenv

class SentimentAnalyzer:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Mozilla/5.0 (Plutus-Trading-Agent/1.0)"})
        
        # Load OpenRouter API key from wa-order-bot .env or local .env
        self._load_env()
        self.openrouter_key = os.getenv("OPENROUTER_API_KEY")
        self.openrouter_model = os.getenv("OPENROUTER_MODEL", "openai/gpt-oss-20b:free")
        
        # Bullish/bearish keywords (expand later)
        self.bullish_kw = ["surge", "rally", "buy", "bull", "moon", "gain", "up", "rise", "breakout", "accumulate"]
        self.bearish_kw = ["crash", "sell", "bear", "drop", "fall", "loss", "down", "correction", "liquidate"]
        
        # OpenRouter API endpoint
        self.openrouter_url = "https://openrouter.ai/api/v1/chat/completions"

    def _load_env(self):
        """Load .env files in order: wa-order-bot first, then local trading-bot"""
        # Try wa-order-bot .env first
        wa_env = "/home/vladni/Projects/wa-order-bot/.env"
        if os.path.exists(wa_env):
            load_dotenv(wa_env)
        # Try local trading-bot .env
        local_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", ".env")
        if os.path.exists(local_env):
            load_dotenv(local_env, override=True)

    def fetch_binance_news(self, coin_symbol: str = "BTCUSDT") -> str:
        """Fetch latest news for a coin from Binance public API (free, no key)"""
        url = f"https://api.binance.com/api/v3/news-list"
        params = {"symbol": coin_symbol}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                # Combine top 3 news headlines + snippets
                text = ""
                for item in data.get("data", [])[:3]:
                    title = item.get("title", "")
                    snippet = item.get("snippet", "")
                    text += f"{title}. {snippet} "
                return text[:2000]  # Truncate to 2k chars
            return ""
        except Exception as e:
            print(f"[ERROR] Binance news fetch failed: {e}")
            return ""

    def fetch_coin_telegraph_news(self, coin_symbol: str = "BTC") -> str:
        """Fetch latest CoinTelegraph news for a coin (free, no API key)"""
        url = f"https://cointelegraph.com/tags/{coin_symbol.lower()}"
        try:
            resp = self.session.get(url, timeout=10)
            if resp.status_code == 200:
                # Extract text (simple regex for demo, use BeautifulSoup later)
                text = re.sub(r'<[^>]+>', ' ', resp.text)  # Strip HTML tags
                text = re.sub(r'\s+', ' ', text).strip()
                return text[:2000]  # Truncate to 2k chars
            return ""
        except Exception as e:
            print(f"[ERROR] CoinTelegraph fetch failed: {e}")
            return ""

    def fetch_cryptocompare_news(self, coin_symbol: str = "BTC") -> str:
        """Fetch latest news from CryptoCompare (free, no API key)"""
        url = "https://min-api.cryptocompare.com/data/v2/news/"
        params = {"categories": coin_symbol, "sortOrder": "latest", "limit": 3}
        try:
            resp = self.session.get(url, params=params, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("Data"):
                    text = ""
                    for item in data["Data"]:
                        title = item.get("title", "")
                        body = item.get("body", "")
                        text += f"{title}. {body} "
                    return text[:2000]
            return ""
        except Exception as e:
            print(f"[ERROR] CryptoCompare fetch failed: {e}")
            return ""

    def keyword_sentiment(self, text: str) -> Dict:
        """Simple keyword-based sentiment scoring"""
        text_lower = text.lower()
        bullish_count = sum(1 for kw in self.bullish_kw if kw in text_lower)
        bearish_count = sum(1 for kw in self.bearish_kw if kw in text_lower)
        total = bullish_count + bearish_count
        if total == 0:
            return {"score": 0.0, "label": "neutral", "bullish": 0, "bearish": 0}
        score = (bullish_count - bearish_count) / total
        label = "bullish" if score > 0.3 else "bearish" if score < -0.3 else "neutral"
        return {
            "score": round(score, 2),
            "label": label,
            "bullish": bullish_count,
            "bearish": bearish_count
        }

    def _call_openrouter(self, prompt: str) -> Dict:
        """Call OpenRouter free model for sentiment analysis"""
        if not self.openrouter_key:
            print("[WARNING] No OpenRouter API key found, skipping LLM sentiment")
            return {}
        
        headers = {
            "Authorization": f"Bearer {self.openrouter_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.openrouter_model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},  # Enforce JSON output
            "max_tokens": 200
        }
        
        try:
            resp = self.session.post(
                self.openrouter_url,
                headers=headers,
                json=payload,
                timeout=30
            )
            if resp.status_code == 200:
                content = resp.json()["choices"][0]["message"]["content"]
                return json.loads(content)
            else:
                print(f"[ERROR] OpenRouter API failed: {resp.status_code} {resp.text[:200]}")
                return {}
        except Exception as e:
            print(f"[ERROR] OpenRouter call failed: {e}")
            return {}

    def analyze_coin_sentiment(self, coin_symbol: str, klines: list = None, use_llm: bool = False) -> Dict:
        """Full sentiment analysis for a coin.
        use_llm=True calls OpenRouter free model with news (if available) or price action (klines).
        """
        # Try news first
        news_text = self.fetch_binance_news(f"{coin_symbol}USDT")
        if not news_text:
            news_text = self.fetch_coin_telegraph_news(coin_symbol)
        
        # Default response
        default_resp = {
            "coin": coin_symbol,
            "keyword_sentiment": "neutral",
            "keyword_score": 0.0,
            "llm_sentiment": "not_used",
            "llm_score": 0.0,
            "llm_model": "none",
            "bullish_keywords": 0,
            "bearish_keywords": 0,
            "news_snippet": "",
            "price_snippet": "",
            "error": "No news or price data found"
        }
        
        # If no news, use klines for LLM sentiment
        llm_input = news_text[:1000] if news_text else ""
        if not llm_input and klines is not None and not (hasattr(klines, 'empty') and klines.empty):
            # Format klines into readable price action summary
            llm_input = self._format_klines_for_llm(klines)
            default_resp["price_snippet"] = llm_input[:200]
        
        if not llm_input:
            return default_resp
        
        # Keyword-based sentiment (only if news exists)
        kw_sentiment = {"label": "neutral", "score": 0.0, "bullish": 0, "bearish": 0}
        if news_text:
            kw_sentiment = self.keyword_sentiment(news_text)
        
        # LLM sentiment via OpenRouter free model
        llm_sentiment = {}
        if use_llm and llm_input:
            prompt = f"""Analyze the sentiment of this crypto data: {llm_input}. 
            Return ONLY a JSON object with 'label' (bullish/bearish/neutral) and 'score' (float between -1 and 1)."""
            llm_sentiment = self._call_openrouter(prompt)
        
        return {
            "coin": coin_symbol,
            "keyword_sentiment": kw_sentiment["label"],
            "keyword_score": kw_sentiment["score"],
            "llm_sentiment": llm_sentiment.get("label", "neutral") if llm_sentiment else "not_used",
            "llm_score": llm_sentiment.get("score", 0.0) if llm_sentiment else 0.0,
            "llm_model": self.openrouter_model if use_llm else "none",
            "bullish_keywords": kw_sentiment["bullish"],
            "bearish_keywords": kw_sentiment["bearish"],
            "news_snippet": news_text[:200] if news_text else "",
            "price_snippet": llm_input[:200] if (klines is not None and not (hasattr(klines, 'empty') and klines.empty)) and not news_text else "",
            "error": ""
        }

    def _format_klines_for_llm(self, klines) -> str:
        """Format klines (OHLCV) into a readable summary for LLM.
        Accepts pandas DataFrame or list of lists."""
        if klines is None:
            return ""
        # Convert DataFrame to list of lists if needed
        if hasattr(klines, 'values'):  # pandas DataFrame
            data = klines.values.tolist()
        elif hasattr(klines, 'tolist'):  # pandas Series
            data = klines.tolist()
        else:
            data = klines  # assume list of lists
        
        if not data:
            return ""
        # Take last 10 klines for summary
        recent = data[-10:]
        summary = "Recent price action (last 10 periods):\n"
        for k in recent:
            # kline format: [open_time, open, high, low, close, volume, close_time, ...]
            if len(k) >= 6:
                summary += f"Open: {k[1]}, High: {k[2]}, Low: {k[3]}, Close: {k[4]}, Volume: {k[5]}\n"
        return summary[:1500]  # Truncate to 1.5k chars

    def analyze_trending_coins(self, trending_list: list) -> Dict:
        """Analyze sentiment for top trending coins"""
        results = {}
        for coin in trending_list[:5]:  # Top 5 trending
            symbol = coin.get("symbol", "BTC")
            results[symbol] = self.analyze_coin_sentiment(symbol)
        return results

if __name__ == "__main__":
    import json
    import os
    from public_data_fetcher import PublicDataFetcher  # Reuse fetcher
    
    analyzer = SentimentAnalyzer()
    fetcher = PublicDataFetcher()
    
    # Test 1: Analyze BTC sentiment with LLM + price action (no news)
    print("=== Analyzing BTC Sentiment (OpenRouter LLM + Price Action) ===")
    btc_klines = fetcher.get_binance_klines("BTCUSDT", "1h", 24)  # Last 24h
    btc_sentiment = analyzer.analyze_coin_sentiment("BTC", klines=btc_klines, use_llm=True)
    print(json.dumps(btc_sentiment, indent=2))
    
    # Test 2: Analyze trending coins with price sentiment
    print("\n=== Analyzing Trending Coins Sentiment ===")
    trending = fetcher.get_coingecko_trending()
    if trending:
        results = {}
        for coin in trending[:5]:
            symbol = coin.get("symbol", "BTC").upper()
            klines = fetcher.get_binance_klines(f"{symbol}USDT", "1h", 24)
            results[symbol] = analyzer.analyze_coin_sentiment(symbol, klines=klines, use_llm=False)
        for symbol, sent in results.items():
            print(f"{symbol}: Keyword={sent['keyword_sentiment']}, LLM={sent['llm_sentiment']}")
        # Save to file
        output_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backtest_data", "sentiment_trending.json")
        with open(output_path, "w") as f:
            json.dump(results, f, indent=2)
        print(f"[INFO] Saved trending sentiment to {output_path}")
