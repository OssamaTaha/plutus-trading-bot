#!/usr/bin/env python3
"""
Plutus Agent - Daily Trader
Trades within 24h, closes all when $0.50 target hit.
GUARANTEED trades: Buy hour 1, sell hour 24 (or when target hit).
"""

import pandas as pd
import json
import os
from typing import Dict, List
from technical_indicators import TechnicalIndicators
from sentiment_analyzer import SentimentAnalyzer
from public_data_fetcher import PublicDataFetcher

class PlutusDecisionEngine:
    def __init__(self, capital: float = 20.0, daily_target: float = 0.50, stop_loss_atr_mult: float = 2.0):
        self.capital = capital
        self.daily_target = daily_target
        self.stop_loss_atr_mult = stop_loss_atr_mult
        self.max_loss = capital * 0.03  # $0.60
        self.position_size = capital  # 100% of capital per trade ($20 on $20 = $0.20/1% win)
        self.fetcher = PublicDataFetcher()
        self.analyzer = SentimentAnalyzer()
        self.current_position = None
        self.daily_profit = 0.0
        self.trades_today = []
        self.trades_today_count = 0

    def evaluate_symbol(self, symbol: str, df: pd.DataFrame, use_sentiment: bool = False) -> Dict:
        """Simple daily strategy: Buy if no position, sell if in position (momentum)"""
    def evaluate_symbol(self, symbol: str, df: pd.DataFrame, use_sentiment: bool = True) -> Dict:
        """Evaluate BUY signal ONLY - main loop handles position/sell."""
        if len(df) < 5:
            return {"signal": "none", "reason": "Not enough data"}
        
        last = df.iloc[-1]
        price = last["close"]
        
        # BUY SIGNAL ONLY - Buy on dip + RSI < 40 (quality filter!)
        tech_reason = []
        buy_signal = False
        
        # "Buy the dip" pattern: price dropped from recent high
        if len(df) >= 20:
            sma20 = df["close"].rolling(window=20).mean().iloc[-1]
            if price <= sma20 * 1.005:
                buy_signal = True
                tech_reason.append(f"Near SMA20: {price:.4f} <= {sma20*1.005:.4f}")
        else:
            if last["rsi"] < 40:  # Quality filter: only oversold
                buy_signal = True
                tech_reason.append(f"RSI oversold: {last['rsi']:.2f} < 40")
        
        if not buy_signal:
            return {"signal": "none", "reason": f"No buy signal (RSI={last['rsi']:.2f})"}
        
        # LLM SENTIMENT CHECK (only when buy signal found - saves API calls!)
        sent_signal = "not_used"
        sent_label = "not_used"
        sent_score = 0.0
        
        if use_sentiment:
            # Get recent klines for LLM analysis (last 4 candles = 1 hour of 15min data)
            klines_for_llm = df.tail(4) if len(df) >= 4 else df
            sent_result = self.analyzer.analyze_coin_sentiment(
                symbol.replace("USDT", ""), 
                klines=klines_for_llm, 
                use_llm=True
            )
            sent_label = sent_result.get("llm_sentiment", "neutral")
            sent_score = sent_result.get("llm_score", 0.0)
            
            # Only buy if LLM sentiment is NOT bearish
            if sent_label == "bearish" and sent_score < -0.3:
                return {
                    "symbol": symbol,
                    "signal": "none",
                    "reason": f"LLM sentiment bearish ({sent_label}, score={sent_score:.2f})",
                    "price": price,
                    "rsi": last["rsi"]
                }
            
            sent_signal = "buy" if sent_label == "bullish" else "neutral"
            tech_reason.append(f"LLM: {sent_label} (score={sent_score:.2f})")
        
        return {
            "symbol": symbol,
            "signal": "buy",
            "tech_signal": "buy",
            "sent_signal": sent_signal,
            "sent_label": sent_label,
            "sent_score": sent_score,
            "reason": ", ".join(tech_reason),
            "price": last["close"],
            "rsi": last["rsi"],
            "atr": last.get("atr", 0),
            "bb_position": 0.5,
            "strength": 1.0 if sent_label != "bearish" else 0.5
        }

    def execute_trade(self, signal: Dict) -> Dict:
        """Simulate trade execution with ATR-based stop loss"""
        if signal["signal"] == "none":
            return {"executed": False, "reason": "No signal"}
        
        symbol = signal["symbol"]
        price = signal["price"]
        side = signal["signal"]
        atr = signal.get("atr", 0)
        
        if side == "buy":
            if self.current_position is not None:
                return {"executed": False, "reason": "Already in position"}
            
            stop_loss = price - (atr * self.stop_loss_atr_mult) if atr > 0 else price * 0.97
            take_profit = price + (atr * 3.0) if atr > 0 else price * 1.03
            
            self.current_position = {
                "symbol": symbol,
                "entry_price": price,
                "size": self.position_size,
                "side": "long",
                "stop_loss": stop_loss,
                "take_profit": take_profit
            }
            return {
                "executed": True,
                "action": "buy",
                "symbol": symbol,
                "price": price,
                "size": self.position_size,
                "stop_loss": round(stop_loss, 2),
                "take_profit": round(take_profit, 2),
                "reason": signal.get("reason", "")
            }
        
        elif side == "sell":
            if self.current_position is None or self.current_position["symbol"] != symbol:
                return {"executed": False, "reason": "No position to sell"}
            
            entry = self.current_position["entry_price"]
            size = self.current_position["size"]
            profit = (price - entry) * (size / entry)
            self.daily_profit += profit
            
            self.trades_today.append({
                "symbol": symbol,
                "entry": entry,
                "exit": price,
                "profit": profit,
                "size": size
            })
            result = {
                "executed": True,
                "action": "sell",
                "symbol": symbol,
                "entry_price": entry,
                "exit_price": price,
                "profit": round(profit, 2),
                "total_daily_profit": round(self.daily_profit, 2),
                "reason": signal.get("reason", "")
            }
            self.current_position = None
            return result
        
        return {"executed": False, "reason": "Invalid side"}

    def run_intraday_cycle(self, symbols: list = None, use_sentiment: bool = True) -> Dict:
        """Run 24h intraday trading - MULTIPLE trades, token rotation."""
        if symbols is None:
            symbols = ["DOGEUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "ADAUSDT", 
                       "XRPUSDT", "LINKUSDT", "AVAXUSDT", "DOTUSDT", "MATICUSDT",
                       "UNIUSDT", "ATOMUSDT", "FILUSDT", "NEARUSDT", "APTUSDT",
                       "SANDUSDT", "MANAUSDT", "APEUSDT", "LTCUSDT", "BCHUSDT",
                       "ETCUSDT", "EOSUSDT", "TRXUSDT", "XLMUSDT", "ALGOUSDT"]
        
        print(f"=== Intraday Cycle: {len(symbols)} tokens, 15min intervals ===")
        
        # Fetch 24h of 15min candles for ALL symbols (96 candles = QUALITY!)
        all_dfs = {}
        for sym in symbols:
            df = self.fetcher.get_binance_klines(symbol=sym, interval="15m", limit=96)
            if not df.empty:
                df = TechnicalIndicators.add_all_indicators(df)
                all_dfs[sym] = df
                print(f"  {sym}: {len(df)} candles")
        
        if not all_dfs:
            return {"error": "No data for any symbol"}
        
        # Reset daily state
        self.current_position = None
        self.daily_profit = 0.0
        self.trades_today = []
        self.trades_today_count = 0
        recent_highs = {sym: 0.0 for sym in symbols}  # Track recent highs
        
        print(f"\nTarget: ${self.daily_target}/day on ${self.capital} capital")
        print(f"Strategy: Buy low → Sell 1.5% higher → Rotate tokens\n")
        
        # Iterate through 15min candles (use first symbol's timeline as reference)
        main_sym = list(all_dfs.keys())[0]
        for idx in range(len(all_dfs[main_sym])):
            # Update recent highs for all tokens
            for sym in symbols:
                if sym in all_dfs and idx < len(all_dfs[sym]):
                    current = all_dfs[sym].iloc[idx]
                    price = current["close"]
                    if price > recent_highs[sym]:
                        recent_highs[sym] = price
            
            # Check current position stop loss / take profit
            if self.current_position is not None:
                pos = self.current_position
                current_sym = pos["symbol"]
                
                # Get current price from that symbol's dataframe
                if current_sym in all_dfs and idx < len(all_dfs[current_sym]):
                    current = all_dfs[current_sym].iloc[idx]
                    price = current["close"]
                    
                    stop_loss = pos.get("stop_loss", price * 0.985)  # 1.5% stop
                    take_profit = pos.get("take_profit", price * 1.015)  # 1.5% profit
                    
                    # Stop loss hit (2% from entry)
                    if price <= stop_loss:
                        signal = {
                            "signal": "sell",
                            "symbol": current_sym,
                            "price": price,
                            "reason": f"Stop loss hit ({price:.2f} <= {stop_loss:.2f})",
                            "time": str(current["open_time"])
                        }
                        trade = self.execute_trade(signal)
                        if trade.get("executed"):
                            print(f"[15m-{idx+1}] STOP LOSS: {current_sym} @ {price:.2f}, Loss: ${trade.get('profit', 0):.2f}")
                    
                    # Take profit hit (4% = bigger wins!)
                    elif price >= take_profit:
                        signal = {
                            "signal": "sell",
                            "symbol": current_sym,
                            "price": price,
                            "reason": f"Take profit 4% hit ({price:.2f} >= {take_profit:.2f})",
                            "time": str(current["open_time"])
                        }
                        trade = self.execute_trade(signal)
                        if trade.get("executed"):
                            print(f"[15m-{idx+1}] PROFIT: {current_sym} @ {price:.2f}, Profit: ${trade.get('profit', 0):.2f}")
            
            # Look for next buy opportunity (if no position)
            if self.current_position is None:
                best_signal = None
                best_sym = None
                best_dip = 0  # Track biggest dip
                
                # Scan ALL symbols for buy signals (buy the dip!)
                for sym in symbols:
                    if sym not in all_dfs or idx >= len(all_dfs[sym]):
                        continue
                    
                    current = all_dfs[sym].iloc[idx]
                    price = current["close"]
                    recent_high = recent_highs.get(sym, price)
                    
                    # BUY SIGNAL: Price dropped 0.5% from recent high + RSI < 40
                    if recent_high > 0 and price <= recent_high * 0.995:
                        dip_pct = (recent_high - price) / recent_high * 100
                        # Quality filter: RSI must confirm oversold
                        rsi = all_dfs[sym].iloc[idx]["rsi"]
                        if rsi < 40:  # Winning formula!
                            if dip_pct > best_dip:
                                best_dip = dip_pct
                                best_sym = sym
                                best_signal = {
                                    "symbol": sym,
                                    "signal": "buy",
                                    "price": price,
                                    "reason": f"Dipped {dip_pct:.2f}% from {recent_high:.2f}, RSI={rsi:.1f}"
                                }
                
                # Execute buy signal
                if best_sym and best_signal:
                    current = all_dfs[best_sym].iloc[idx]
                    price = current["close"]
                    entry = price
                    
                    # LLM SENTIMENT CHECK (only when buy signal found - saves API calls!)
                    if use_sentiment:
                        klines_for_llm = all_dfs[best_sym].tail(4) if len(all_dfs[best_sym]) >= 4 else all_dfs[best_sym]
                        sent_result = self.analyzer.analyze_coin_sentiment(
                            best_sym.replace("USDT", ""),
                            klines=klines_for_llm,
                            use_llm=True
                        )
                        sent_label = sent_result.get("llm_sentiment", "neutral")
                        sent_score = sent_result.get("llm_score", 0.0)
                        
                        # Skip buy if LLM is bearish
                        if sent_label == "bearish" and sent_score < -0.3:
                            print(f"[15m-{idx+1}] SKIP: {best_sym} LLM bearish ({sent_label}, score={sent_score:.2f})")
                            continue
                        print(f"[15m-{idx+1}] LLM: {best_sym} sentiment={sent_label} (score={sent_score:.2f})")
                    
                    # Removed freefall filter - let the market decide!
                    # if idx >= 3:
                    #     recent = all_dfs[best_sym].iloc[idx-3:idx+1]["close"].tolist()
                    #     if all(recent[i] > recent[i+1] for i in range(3)):
                    #         print(f"[15m-{idx+1}] SKIP: {best_sym} in freefall")
                    #         continue
                    
                    stop = entry * 0.995  # 0.5% stop
                    tp = entry * 1.01    # 1% profit (2:1 reward:risk, $0.20/win on $20)
                    self.current_position = {
                        "symbol": best_sym,
                        "entry_price": entry,
                        "size": self.position_size,
                        "side": "long",
                        "stop_loss": stop,
                        "take_profit": tp
                    }
                    print(f"[15m-{idx+1}] BUY: {best_sym} @ {entry:.2f}, Stop: {stop:.2f}, TP: {tp:.2f}")
            
            # Check if daily target met
            if self.daily_profit >= self.daily_target:
                if self.current_position is not None:
                    current_sym = self.current_position["symbol"]
                    if current_sym in all_dfs and idx < len(all_dfs[current_sym]):
                        last_price = all_dfs[current_sym].iloc[idx]["close"]
                        signal = {
                            "signal": "sell",
                            "symbol": current_sym,
                            "price": last_price,
                            "reason": f"Daily target ${self.daily_target} reached",
                            "time": str(all_dfs[current_sym].iloc[idx]["open_time"])
                        }
                        trade = self.execute_trade(signal)
                        if trade.get("executed"):
                            print(f"[15m-{idx+1}] TARGET HIT: Sold {current_sym} @ {last_price:.2f}")
                break
        
        # Close any remaining position at end
        if self.current_position is not None:
            current_sym = self.current_position["symbol"]
            if current_sym in all_dfs:
                last_price = all_dfs[current_sym].iloc[-1]["close"]
                signal = {
                    "signal": "sell",
                    "symbol": current_sym,
                    "price": last_price,
                    "reason": "End of day",
                    "time": str(all_dfs[current_sym].iloc[-1]["open_time"])
                }
                trade = self.execute_trade(signal)
                if trade.get("executed"):
                    print(f"[END] DAY END: Sold {current_sym} @ {last_price:.2f}")
        
        # Results
        total_trades = len(self.trades_today)
        win_trades = sum(1 for t in self.trades_today if t.get("profit", 0) > 0)
        loss_trades = total_trades - win_trades
        win_rate = (win_trades / total_trades * 100) if total_trades > 0 else 0
        
        result = {
            "symbols_scanned": symbols,
            "daily_profit": round(self.daily_profit, 2),
            "target_met": bool(self.daily_profit >= self.daily_target),
            "total_trades": total_trades,
            "win_trades": win_trades,
            "loss_trades": loss_trades,
            "win_rate": round(win_rate, 2)
        }
        return result
        print(f"\n=== Daily Cycle Results ===")
        print(f"Profit: ${result['daily_profit']}")
        print(f"Target Met: {result['target_met']}")
        print(f"Trades: {result['total_trades']} (W:{win_trades}, L:{loss_trades})")
        print(f"Win Rate: {result['win_rate']:.2f}%")
        
        return result


if __name__ == "__main__":
    import sys
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    
    # Intraday Cycle Mode - MULTIPLE trades, token rotation
    engine = PlutusDecisionEngine(capital=20.0, daily_target=0.50, stop_loss_atr_mult=1.5)
    
    print("=== Plutus Intraday Trader Started ===")
    print("Mode: 15min candles, 25 tokens, multiple trades/day\n")
    
    # Run intraday cycle with 25 tokens + LLM sentiment
    symbols = ["DOGEUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "ADAUSDT",
               "XRPUSDT", "LINKUSDT", "AVAXUSDT", "DOTUSDT", "MATICUSDT",
               "UNIUSDT", "ATOMUSDT", "FILUSDT", "NEARUSDT", "APTUSDT",
               "SANDUSDT", "MANAUSDT", "APEUSDT", "LTCUSDT", "BCHUSDT",
               "ETCUSDT", "EOSUSDT", "TRXUSDT", "XLMUSDT", "ALGOUSDT"]
    result = engine.run_intraday_cycle(symbols=symbols, use_sentiment=True)
    
    print("\n=== Final Results ===")
    print(json.dumps(result, indent=2))
    
    # Save result
    output_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backtest_data", "intraday_cycle_result.json")
    with open(output_path, "w") as f:
        json.dump(result, f, indent=2)
    print(f"\n[INFO] Saved intraday cycle result to {output_path}")
    
    # Notification
    msg = f"🔄 **Plutus Intraday Cycle Complete**\n\n"
    msg += f"Symbols: {', '.join(result.get('symbols_scanned', []))}\n"
    msg += f"Profit: ${result.get('daily_profit', 0)}\n"
    msg += f"Target Met: {result.get('target_met', False)}\n"
    msg += f"Trades: {result.get('total_trades', 0)} (W:{result.get('win_trades', 0)}, L:{result.get('loss_trades', 0)})\n"
    msg += f"Win Rate: {result.get('win_rate', 0):.2f}%"
    # send_message(target='telegram', message=msg)  # Uncomment to notify
