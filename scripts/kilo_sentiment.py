#!/usr/bin/env python3
"""Kilo-powered Sentiment Analyzer for Plutus"""
import subprocess
import json
import sys
import os
import tempfile

class KiloSentiment:
    def __init__(self):
        self.kilo_path = "/usr/bin/kilo"
        self.model = "kilo"  # Uses free Kilo Code model
    
    def analyze_sentiment(self, text: str, symbol: str) -> dict:
        """Get sentiment from Kilo Code CLI"""
        if not text or len(text.strip()) < 10:
            return {"label": "neutral", "score": 0.0, "error": "No text"}
        
        # Truncate to 1000 chars for CLI
        text = text[:1000]
        
        prompt = f"""Analyze crypto sentiment for {symbol} based on this news:
{text}

Return ONLY valid JSON: {{"label": "bullish"|"bearish"|"neutral", "score": float between -1 and 1, "reason": "brief explanation"}}"""

        try:
            # Write prompt to temp file (Kilo reads from file)
            with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
                f.write(prompt)
                temp_path = f.name
            
            # Call Kilo Code CLI (free tier)
            result = subprocess.run(
                [self.kilo_path, temp_path],
                capture_output=True, text=True, timeout=30
            )
            
            # Cleanup
            os.unlink(temp_path)
            
            if result.returncode != 0:
                return {"label": "neutral", "score": 0.0, "error": result.stderr[:100]}
            
            # Try to parse JSON from output
            output = result.stdout.strip()
            # Find JSON in output
            start = output.find('{')
            end = output.rfind('}') + 1
            if start != -1 and end != 0:
                json_str = output[start:end]
                data = json.loads(json_str)
                return {
                    "label": data.get("label", "neutral"),
                    "score": float(data.get("score", 0)),
                    "reason": data.get("reason", "")
                }
            
            return {"label": "neutral", "score": 0.0, "error": "No JSON found"}
            
        except Exception as e:
            return {"label": "neutral", "score": 0.0, "error": str(e)}
    
    def get_binance_news_sentiment(self, symbol: str) -> dict:
        """Fetch Binance news + analyze with Kilo"""
        import requests
        try:
            url = f"https://api.binance.com/api/v3/news-list?symbol={symbol}"
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                text = ""
                for item in data.get("data", [])[:3]:
                    title = item.get("title", "")
                    snippet = item.get("snippet", "")
                    text += f"{title}. {snippet} "
                
                if text:
                    return self.analyze_sentiment(text, symbol)
            return {"label": "neutral", "score": 0.0, "error": "No news"}
        except Exception as e:
            return {"label": "neutral", "score": 0.0, "error": str(e)}


if __name__ == "__main__":
    analyzer = KiloSentiment()
    
    # Test with BTC
    print("=== Testing Kilo Sentiment for BTC ===")
    result = analyzer.get_binance_news_sentiment("BTCUSDT")
    print(json.dumps(result, indent=2))
    
    # Test with raw text
    print("\n=== Testing with raw text ===")
    test_text = "Bitcoin surges to new highs as institutional demand grows. Technical indicators show bullish momentum."
    result = analyzer.analyze_sentiment(test_text, "BTC")
    print(json.dumps(result, indent=2))
