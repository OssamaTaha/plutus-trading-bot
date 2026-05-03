#!/usr/bin/env python3
"""
Plutus Supercharged - Multi-Strategy Crypto Trading Engine
-----------------------------------------------------------
Strategies:
  1. Dip Buy (RSI < 40 + price dip from high) — Original winning strategy
  2. Momentum (SMA crossover + volume confirmation) — Trend following
  3. Breakout (20-period high/low breakout) — Volatility expansion
  4. Mean Reversion (Bollinger Band bounce) — Range-bound markets

Risk Management:
  - Portfolio heat: Max 15% of capital at risk at any time
  - Position sizing: Kelly Criterion (simplified)
  - Stop losses: ATR-based dynamic stops
  - Daily loss limit: 5% of capital → stop trading for the day
  - Max drawdown: 15% → emergency stop

Trading Modes:
  1. Backtest (default, uses historical data)
  2. Paper (real-time prices via Binance API, simulated execution)
  3. Live (real orders via Binance API — USE AT OWN RISK)
"""

import pandas as pd
import numpy as np
import json
import os
import sys
import time
import logging
import requests
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from enum import Enum

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from technical_indicators import TechnicalIndicators
from sentiment_analyzer import SentimentAnalyzer
from public_data_fetcher import PublicDataFetcher

# ─── Configuration ───────────────────────────────────────────────────────────

class TradingMode(Enum):
    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"

class RiskConfig:
    """Risk management parameters."""
    max_portfolio_heat = 0.15       # Max 15% of capital at risk
    max_daily_loss_pct = 0.05       # Stop after 5% daily loss
    max_drawdown_pct = 0.15         # Emergency stop at 15% drawdown
    max_open_positions = 3          # Max concurrent positions
    default_stop_loss_atr_mult = 2.0
    default_take_profit_atr_mult = 4.0
    min_reward_risk_ratio = 2.0     # At least 2:1 reward:risk
    kelly_fraction = 0.25           # Conservative Kelly (25% of full Kelly)
    max_loss_per_trade_pct = 0.03   # Max 3% loss per trade

class StrategyConfig:
    """Parameters for each strategy."""
    # Dip Buy
    dip_rsi_threshold = 40
    dip_pct_from_high = 0.005       # 0.5% from recent high
    dip_lookback = 20               # Periods to track high

    # Momentum
    momentum_sma_fast = 10
    momentum_sma_slow = 20
    momentum_volume_mult = 1.5      # Volume must be 1.5x average

    # Breakout
    breakout_period = 20
    breakout_volume_mult = 1.5

    # Mean Reversion (Bollinger)
    bb_period = 20
    bb_std = 2.0
    bb_entry_threshold = 0.30       # Near lower band (0 = at band) — WIDENED from 0.15 for more signals
    min_stop_pct = 0.01             # Minimum 1% stop distance
    max_positions_same_symbol = 1   # Max 1 position per symbol

    # Trend Filter (relaxed for paper trading — prevents only strongest downtrends)
    sma_trend_period = 50            # SMA50 as trend gate
    adx_trend_threshold = 25         # ADX > 25 = trending (was 20, raised to reduce false blocks)
    sma_downtrend_filter = True      # Skip buys when price < SMA50 in strong downtrend
    max_bearish_buys = 1             # Max 1 buy when market is bearish

    # Paper Trading Mode
    paper_relaxed_confirmation = True  # If True, single strategy with high conf can fire
    paper_single_strategy_min_conf = 0.65  # Min confidence for single-strategy entry in paper mode
    paper_confidence_gate = 0.30       # Min confidence to open position (was 0.40)


# ─── Strategy Scorer ─────────────────────────────────────────────────────────

class StrategyScorer:
    """
    Evaluates all strategies for a given symbol and returns scored signals.
    Each strategy returns a signal dict with 'confidence' (0-1) and 'direction'.
    The meta-decider picks the best signal across all strategies.
    """

    def __init__(self, config: StrategyConfig = None):
        self.config = config or StrategyConfig()

    def evaluate_dip_buy(self, df: pd.DataFrame) -> Dict:
        """Buy dips when RSI is oversold and price dropped from recent high."""
        if len(df) < self.config.dip_lookback:
            return {"signal": "none", "confidence": 0, "reason": "Not enough data"}

        last = df.iloc[-1]
        price = last["close"]
        rsi = last.get("rsi", 50)

        # Track recent high
        recent_high = df["close"].tail(self.config.dip_lookback).max()
        dip_pct = (recent_high - price) / recent_high if recent_high > 0 else 0

        if rsi < self.config.dip_rsi_threshold and dip_pct >= self.config.dip_pct_from_high:
            # Higher confidence = deeper dip + lower RSI
            rsi_score = max(0, (self.config.dip_rsi_threshold - rsi) / self.config.dip_rsi_threshold)
            dip_score = min(1, dip_pct / 0.02)  # Cap at 2% dip
            confidence = (rsi_score + dip_score) / 2

            return {
                "signal": "buy",
                "confidence": round(confidence, 2),
                "reason": f"Dip buy: RSI={rsi:.1f}, dip={dip_pct:.2%}, high={recent_high:.4f}",
                "price": price,
                "rsi": rsi,
                "recent_high": recent_high,
                "strategy": "dip_buy"
            }

        return {"signal": "none", "confidence": 0, "reason": f"No dip (RSI={rsi:.1f}, dip={dip_pct:.2%})"}

    def evaluate_momentum(self, df: pd.DataFrame) -> Dict:
        """Buy on SMA crossover with volume confirmation."""
        if len(df) < self.config.momentum_sma_slow + 1:
            return {"signal": "none", "confidence": 0, "reason": "Not enough data"}

        last = df.iloc[-1]
        prev = df.iloc[-2]
        price = last["close"]

        # Calculate fast and slow SMAs
        sma_fast = df["close"].tail(self.config.momentum_sma_fast).mean()
        sma_slow = df["close"].tail(self.config.momentum_sma_slow).mean()
        sma_fast_prev = df["close"].iloc[-(self.config.momentum_sma_slow+1):-1].tail(self.config.momentum_sma_fast).mean()

        # Volume check
        avg_volume = df["volume"].tail(20).mean()
        volume_ok = last["volume"] > avg_volume * self.config.momentum_volume_mult

        # SMA crossover (fast crosses above slow)
        if sma_fast > sma_slow and sma_fast_prev <= sma_slow:
            confidence = 0.7 if volume_ok else 0.4
            vol_str = "VOL✓" if volume_ok else "VOL✗"
            return {
                "signal": "buy",
                "confidence": confidence,
                "reason": f"Momentum: SMA{self.config.momentum_sma_fast} crossed above SMA{self.config.momentum_sma_slow} [{vol_str}]",
                "price": price,
                "strategy": "momentum"
            }

        # Strong momentum (price > SMA fast > SMA slow, all aligned)
        if price > sma_fast > sma_slow and last.get("rsi", 50) < 65:
            confidence = 0.5 if volume_ok else 0.3
            return {
                "signal": "buy",
                "confidence": confidence,
                "reason": f"Momentum trend: P>SMA{self.config.momentum_sma_fast}>SMA{self.config.momentum_sma_slow}",
                "price": price,
                "strategy": "momentum"
            }

        return {"signal": "none", "confidence": 0, "reason": "No momentum signal"}

    def evaluate_breakout(self, df: pd.DataFrame) -> Dict:
        """Buy on breakout above 20-period high with volume."""
        if len(df) < self.config.breakout_period:
            return {"signal": "none", "confidence": 0, "reason": "Not enough data"}

        last = df.iloc[-1]
        price = last["close"]
        high_20 = df["high"].tail(self.config.breakout_period).max()
        prev_close = df.iloc[-2]["close"]

        avg_volume = df["volume"].tail(20).mean()
        volume_ok = last["volume"] > avg_volume * self.config.breakout_volume_mult

        # Breakout: current close > 20-period high (and previous close was below)
        if price > high_20 and prev_close <= high_20:
            confidence = 0.8 if volume_ok else 0.4
            return {
                "signal": "buy",
                "confidence": confidence,
                "reason": f"Breakout: {price:.4f} > 20h high {high_20:.4f} {'VOL✓' if volume_ok else 'VOL✗'}",
                "price": price,
                "strategy": "breakout"
            }

        return {"signal": "none", "confidence": 0, "reason": "No breakout"}

    def evaluate_mean_reversion(self, df: pd.DataFrame) -> Dict:
        """Buy near lower Bollinger Band (mean reversion)."""
        if len(df) < self.config.bb_period:
            return {"signal": "none", "confidence": 0, "reason": "Not enough data"}

        last = df.iloc[-1]
        price = last["close"]
        bb_lower = last.get("bb_lower", 0)
        bb_upper = last.get("bb_upper", 0)
        bb_middle = last.get("bb_middle", 0)

        if bb_lower == 0 or bb_upper == 0:
            return {"signal": "none", "confidence": 0, "reason": "BB not calculated"}

        # Position within BB (0 = at lower band, 1 = at upper band)
        bb_range = bb_upper - bb_lower
        bb_position = (price - bb_lower) / bb_range if bb_range > 0 else 0.5

        # Buy when near lower band
        if bb_position <= self.config.bb_entry_threshold and last.get("rsi", 50) < 40:
            # Confidence: 0.5-0.8 range (never exceeds 1.0)
            raw_conf = 0.5 + (1.0 - bb_position / self.config.bb_entry_threshold) * 0.3
            confidence = min(0.8, max(0.3, raw_conf))
            return {
                "signal": "buy",
                "confidence": round(confidence, 2),
                "reason": f"Mean rev: BB pos={bb_position:.2f}, RSI={last.get('rsi', 50):.1f}",
                "price": price,
                "bb_position": bb_position,
                "strategy": "mean_reversion"
            }

        return {"signal": "none", "confidence": 0, "reason": f"No mean rev (BB pos={bb_position:.2f})"}

    def evaluate_all(self, df: pd.DataFrame) -> List[Dict]:
        """Run all strategies and return scored signals."""
        results = []
        # ── TREND FILTER: Don't buy in strong downtrends ──
        trend_bias = self._get_trend_bias(df)

        # Run all strategies
        all_results = {}
        for name, method in [("dip_buy", self.evaluate_dip_buy),
                              ("momentum", self.evaluate_momentum),
                              ("breakout", self.evaluate_breakout),
                              ("mean_reversion", self.evaluate_mean_reversion)]:
            try:
                result = method(df)
                if result["signal"] == "buy" and result["confidence"] > 0:
                    result["trend_bias"] = trend_bias
                    all_results[name] = result
            except Exception as e:
                continue

        # ── PAPER MODE: Relaxed confirmation — single high-conf strategy can fire ──
        if self.config.paper_relaxed_confirmation and len(all_results) == 1:
            sole_name = list(all_results.keys())[0]
            sole_signal = all_results[sole_name]
            if sole_signal["confidence"] >= self.config.paper_single_strategy_min_conf:
                # Still block in strong downtrend unless dip_buy
                if trend_bias == "strong_downtrend" and sole_name != "dip_buy":
                    return []
                results = [sole_signal]
                results.sort(key=lambda x: x["confidence"], reverse=True)
                return results
            return []

        # ── SMART CONFIRMATION: Need 2+ strategies to agree ──
        if len(all_results) < 2:
            return []

        # In downtrend, require dip_buy + one other confirmation
        if trend_bias in ("downtrend", "strong_downtrend"):
            if "dip_buy" not in all_results:
                return []
            # Only allow dip_buy with confirmation from breakout or momentum
            confirmed = False
            for other in ["breakout", "momentum"]:
                if other in all_results:
                    confirmed = True
                    break
            if not confirmed:
                return []

        # Pick the highest-confidence signal from confirmed strategies
        results = list(all_results.values())
        results.sort(key=lambda x: x["confidence"], reverse=True)
        return results

    def _get_trend_bias(self, df: pd.DataFrame) -> str:
        """Determine market trend bias.

        Returns: 'uptrend', 'downtrend', 'strong_downtrend', or 'sideways'
        """
        if len(df) < self.config.sma_trend_period:
            return "sideways"

        last = df.iloc[-1]
        price = last["close"]
        sma = df["close"].tail(self.config.sma_trend_period).mean()
        adx = last.get("adx", 0)
        rsi = last.get("rsi", 50)

        # Strong downtrend: price well below SMA50 + high ADX + RSI weak (BLOCKED)
        if price < sma * 0.97 and adx > self.config.adx_trend_threshold and rsi < 35:
            return "strong_downtrend"
        # Mild downtrend: price somewhat below SMA50 but not crashing (ALLOWED with caution)
        elif price < sma * 0.99 and adx > self.config.adx_trend_threshold:
            return "downtrend"
        # Uptrend
        elif price > sma and adx > self.config.adx_trend_threshold:
            return "uptrend"
        else:
            return "sideways"


# ─── Position Manager ───────────────────────────────────────────────────────

class Position:
    """Represents an open trade."""
    def __init__(self, symbol: str, entry_price: float, size_usd: float,
                 stop_loss: float, take_profit: float, strategy: str,
                 confidence: float, atr: float = 0):
        self.symbol = symbol
        self.entry_price = entry_price
        self.size_usd = size_usd
        self.stop_loss = stop_loss
        self.take_profit = take_profit
        self.strategy = strategy
        self.confidence = confidence
        self.atr = atr
        self.entry_time = datetime.now()
        self.highest_price = entry_price  # For trailing stop

    def pnl_pct(self, current_price: float) -> float:
        """Unrealized P&L as percentage."""
        return (current_price - self.entry_price) / self.entry_price * 100

    def pnl_usd(self, current_price: float) -> float:
        """Unrealized P&L in USD."""
        return (current_price - self.entry_price) * (self.size_usd / self.entry_price)

    def check_exit(self, current_price: float) -> Optional[str]:
        """Check if position should be closed. Returns reason or None."""
        # Update highest price for trailing stop
        if current_price > self.highest_price:
            self.highest_price = current_price

        # Stop loss
        if current_price <= self.stop_loss:
            return "stop_loss"

        # Take profit
        if current_price >= self.take_profit:
            return "take_profit"

        # Trailing stop: if price drops 1% from highest, exit
        if self.highest_price > self.entry_price:
            trail_drop = (self.highest_price - current_price) / self.highest_price
            if trail_drop >= 0.015:  # 1.5% trailing stop
                return "trailing_stop"

        return None

    def to_dict(self) -> Dict:
        return {
            "symbol": self.symbol,
            "entry_price": self.entry_price,
            "size_usd": self.size_usd,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "strategy": self.strategy,
            "confidence": self.confidence,
            "entry_time": self.entry_time.isoformat()
        }


class RiskManager:
    """Manages position sizing, portfolio heat, and risk limits."""

    def __init__(self, capital: float, config: RiskConfig = None):
        self.capital = capital
        self.config = config or RiskConfig()
        self.peak_capital = capital
        self.daily_starting_capital = capital
        self.trading_halted = False
        self.halt_reason = ""

    def reset_daily(self):
        """Reset daily tracking."""
        self.daily_starting_capital = self.capital
        self.trading_halted = False
        self.halt_reason = ""

    def check_daily_loss_limit(self) -> bool:
        """Check if daily loss exceeded limit. Returns True if should stop."""
        daily_loss_pct = (self.daily_starting_capital - self.capital) / self.daily_starting_capital
        if daily_loss_pct >= self.config.max_daily_loss_pct:
            self.trading_halted = True
            self.halt_reason = f"Daily loss limit hit: {daily_loss_pct:.2%}"
            return True
        return False

    def check_max_drawdown(self) -> bool:
        """Check if max drawdown exceeded. Returns True if should stop."""
        if self.capital > self.peak_capital:
            self.peak_capital = self.capital
        drawdown = (self.peak_capital - self.capital) / self.peak_capital
        if drawdown >= self.config.max_drawdown_pct:
            self.trading_halted = True
            self.halt_reason = f"Max drawdown hit: {drawdown:.2%}"
            return True
        return False

    def calculate_position_size(self, confidence: float, atr: float, price: float) -> float:
        """
        Calculate position size based on Kelly Criterion (simplified)
        and ATR-based risk.
        """
        if atr <= 0 or price <= 0:
            return self.capital * 0.1  # Default 10%

        # Risk per trade = portfolio heat limit
        max_risk_usd = self.capital * self.config.max_portfolio_heat

        # Distance to stop loss in dollars
        stop_distance = atr * self.config.default_stop_loss_atr_mult

        # Position size based on risk
        if stop_distance > 0:
            position_size = max_risk_usd / (stop_distance / price)
        else:
            position_size = self.capital * 0.1

        # Apply Kelly fraction based on confidence
        kelly_size = position_size * confidence * self.config.kelly_fraction

        # Cap at available capital
        return min(kelly_size, self.capital * 0.5)

    def can_open_position(self, open_positions: List[Position]) -> bool:
        """Check if we can open a new position."""
        if self.trading_halted:
            return False
        if len(open_positions) >= self.config.max_open_positions:
            return False
        return True

    def has_position_in(self, symbol: str, open_positions: List[Position]) -> bool:
        """Check if we already have a position in this symbol."""
        return any(p.symbol == symbol for p in open_positions)

    def get_stop_loss(self, price: float, atr: float, direction: str = "long") -> float:
        """Calculate ATR-based stop loss."""
        stop_distance = atr * self.config.default_stop_loss_atr_mult
        # Ensure minimum stop distance of 1% of price
        min_stop_distance = price * StrategyConfig.min_stop_pct
        if stop_distance < min_stop_distance:
            stop_distance = min_stop_distance
        if direction == "long":
            return price - stop_distance
        return price + stop_distance

    def get_take_profit(self, price: float, atr: float, direction: str = "long") -> float:
        """Calculate ATR-based take profit."""
        tp_distance = atr * self.config.default_take_profit_atr_mult
        if direction == "long":
            return price + tp_distance
        return price - tp_distance


# ─── Trade Logger ────────────────────────────────────────────────────────────

class TradeLogger:
    """Logs all trades to file for analysis."""
    LOG_DIR = "/home/vladni/trading-bot/logs"

    def __init__(self):
        os.makedirs(self.LOG_DIR, exist_ok=True)

    def log_trade(self, trade: Dict):
        """Log a completed trade."""
        log_file = os.path.join(self.LOG_DIR, f"trades_{datetime.now().strftime('%Y%m')}.jsonl")
        with open(log_file, "a") as f:
            f.write(json.dumps(trade) + "\n")

    def log_event(self, event: str, data: Dict = None):
        """Log a system event."""
        log_file = os.path.join(self.LOG_DIR, "plutus.log")
        entry = {
            "time": datetime.now().isoformat(),
            "event": event,
            "data": data or {}
        }
        with open(log_file, "a") as f:
            f.write(json.dumps(entry) + "\n")


# ─── Main Engine ────────────────────────────────────────────────────────────

class PlutusSupercharged:
    """
    Multi-strategy crypto trading engine with risk management.
    Supports backtest, paper, and live trading modes.
    """

    def __init__(self, capital: float = 20.0, mode: str = "backtest",
                 daily_target: float = 1.0):
        self.capital = capital
        self.initial_capital = capital
        self.mode = TradingMode(mode)
        self.daily_target = daily_target

        # Components
        self.fetcher = PublicDataFetcher()
        self.analyzer = SentimentAnalyzer()
        self.scorer = StrategyScorer()
        self.risk_mgr = RiskManager(capital)
        self.logger = TradeLogger()

        # State
        self.positions: List[Position] = []
        self.completed_trades: List[Dict] = []
        self.total_profit = 0.0
        self.wins = 0
        self.losses = 0

        # Token universe
        self.symbols = self._get_default_symbols()
        self._cooldown_symbols = {}  # symbol -> cooldown_until timestamp
        self._cooldown_period = 30 * 60  # 30 minutes between same-symbol trades

    def _get_default_symbols(self) -> List[str]:
        """Default token universe - 25 high-volume pairs."""
        return [
            "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
            "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "DOTUSDT", "MATICUSDT",
            "LINKUSDT", "UNIUSDT", "ATOMUSDT", "FILUSDT", "NEARUSDT",
            "APTUSDT", "SANDUSDT", "MANAUSDT", "LTCUSDT", "BCHUSDT",
            "ETCUSDT", "TRXUSDT", "XLMUSDT", "ALGOUSDT", "ARBUSDT",
            "OPUSDT", "INJUSDT", "SUIUSDT", "SEIUSDT", "TIAUSDT",
            "JUPUSDT", "WIFUSDT", "PEPEUSDT", "FLOKIUSDT", "ONDOUSDT",
            "ENAUSDT", "WUSDT", "TONUSDT", "APTUSDT", "FTMUSDT",
            "HBARUSDT", "VETUSDT", "ICPUSDT", "SHIBUSDT", "LDOUSDT",
            "MKRUSDT", "RUNEUSDT", "AAVEUSDT", "SNXUSDT", "COMPUSDT"
        ]

    def scan_tokens(self, max_tokens: int = 50) -> List[str]:
        """
        Auto-scan Binance for high-volume USDT pairs.
        Returns top tokens by 24-hour volume.
        """
        if self.mode == TradingMode.BACKTEST:
            return self.symbols[:max_tokens]

        print(f"[SCAN] Scanning Binance for top {max_tokens} tokens by volume...")
        try:
            url = "https://api.binance.com/api/v3/ticker/24hr"
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            tickers = resp.json()

            # Filter USDT pairs with high volume
            usdt_pairs = []
            known_stablecoins = {"USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD"}

            for t in tickers:
                symbol = t["symbol"]
                if symbol.endswith("USDT"):
                    base = symbol.replace("USDT", "")
                    if base not in known_stablecoins:
                        volume_usd = float(t.get("quoteVolume", 0))
                        if volume_usd > 1_000_000:  # Min $1M daily volume
                            usdt_pairs.append((symbol, volume_usd))

            # Sort by volume (highest first)
            usdt_pairs.sort(key=lambda x: x[1], reverse=True)
            top_symbols = [p[0] for p in usdt_pairs[:max_tokens]]

            print(f"[SCAN] Found {len(top_symbols)} high-volume tokens")
            print(f"[SCAN] Top 5: {', '.join(top_symbols[:5])}")
            return top_symbols

        except Exception as e:
            print(f"[SCAN] Failed: {e}. Using default symbols.")
            return self.symbols[:max_tokens]

    def check_positions(self, all_dfs: Dict[str, pd.DataFrame]):
        """Check all open positions for exit signals."""
        positions_to_close = []

        for pos in self.positions:
            if pos.symbol not in all_dfs:
                continue

            df = all_dfs[pos.symbol]
            current_price = df.iloc[-1]["close"]

            # Check stop loss / take profit / trailing stop
            exit_reason = pos.check_exit(current_price)

            # Strategy-specific exit conditions
            if not exit_reason and not df.empty:
                last = df.iloc[-1]
                rsi = last.get("rsi", 50)

                # Exit if RSI becomes overbought (for dip buy strategy)
                if pos.strategy == "dip_buy" and rsi > 70:
                    exit_reason = "rsi_overbought"

                # Exit if momentum fades
                if pos.strategy == "momentum":
                    sma_fast = df["close"].tail(10).mean()
                    sma_slow = df["close"].tail(20).mean()
                    if current_price < sma_fast < sma_slow:
                        exit_reason = "momentum_faded"

                # Exit if Bollinger position near upper band
                if pos.strategy == "mean_reversion":
                    bb_pos = last.get("bb_position", 0.5) if "bb_position" in last else 0.5
                    if bb_pos > 0.8:
                        exit_reason = "bb_upper_touch"

            if exit_reason:
                positions_to_close.append((pos, current_price, exit_reason))

        # Close positions
        for pos, exit_price, reason in positions_to_close:
            self._close_position(pos, exit_price, reason)

    def _close_position(self, pos: Position, exit_price: float, reason: str):
        """Close a position and record the trade."""
        pnl_usd = pos.pnl_usd(exit_price)
        pnl_pct = pos.pnl_pct(exit_price)

        self.capital += pnl_usd
        self.total_profit += pnl_usd
        if pnl_usd > 0:
            self.wins += 1
        else:
            self.losses += 1

        trade = {
            "symbol": pos.symbol,
            "strategy": pos.strategy,
            "confidence": pos.confidence,
            "entry_price": pos.entry_price,
            "exit_price": exit_price,
            "size_usd": pos.size_usd,
            "pnl_usd": round(pnl_usd, 4),
            "pnl_pct": round(pnl_pct, 2),
            "exit_reason": reason,
            "entry_time": pos.entry_time.isoformat(),
            "exit_time": datetime.now().isoformat(),
            "capital_after": round(self.capital, 2)
        }

        self.completed_trades.append(trade)
        self.positions.remove(pos)
        self.logger.log_trade(trade)

        # Add symbol to cooldown
        self._cooldown_symbols[pos.symbol] = time.time() + self._cooldown_period

        emoji = "✅" if pnl_usd > 0 else "❌"
        print(f"  {emoji} CLOSE {pos.symbol} @ {exit_price:.4f} | PnL: ${pnl_usd:.2f} ({pnl_pct:.1f}%) | {reason}")

    def _open_position(self, signal: Dict, df: pd.DataFrame):
        """Open a new position based on signal."""
        symbol = signal["symbol"]
        # Don't open if we already have a position in this symbol
        if self.risk_mgr.has_position_in(symbol, self.positions):
            return False
        # Don't open if symbol is in cooldown
        if symbol in self._cooldown_symbols:
            if time.time() < self._cooldown_symbols[symbol]:
                return False
            else:
                del self._cooldown_symbols[symbol]
        price = signal["price"]
        confidence = signal["confidence"]
        strategy = signal["strategy"]
        atr = signal.get("atr", df["atr"].iloc[-1] if "atr" in df.columns and len(df) > 0 else 0)

        if atr <= 0:
            atr = price * 0.01  # Default 1% of price

        # Calculate position size
        size_usd = self.risk_mgr.calculate_position_size(confidence, atr, price)
        if size_usd > self.capital:
            size_usd = self.capital * 0.9

        if size_usd < 1.0:  # Min $1
            return False

        stop_loss = self.risk_mgr.get_stop_loss(price, atr)
        take_profit = self.risk_mgr.get_take_profit(price, atr)

        pos = Position(
            symbol=symbol,
            entry_price=price,
            size_usd=size_usd,
            stop_loss=stop_loss,
            take_profit=take_profit,
            strategy=strategy,
            confidence=confidence,
            atr=atr
        )

        self.positions.append(pos)
        print(f"  📈 OPEN {symbol} @ {price:.4f} | Size: ${size_usd:.0f} | "
              f"SL: {stop_loss:.4f} | TP: {take_profit:.4f} | {strategy} (conf: {confidence})")
        return True

    def run_backtest(self, days: int = 7, symbols: List[str] = None,
                     interval: str = "15m") -> Dict:
        """
        Run comprehensive backtest across all strategies.
        Uses historical data and iterates through candles.
        """
        if symbols is None:
            symbols = self.symbols[:20]  # 20 tokens for speed

        print(f"\n{'='*60}")
        print(f"  PLUTUS SUPERCHARGED — BACKTEST")
        print(f"  Mode: Multi-Strategy | Tokens: {len(symbols)} | Period: {days}d")
        print(f"  Capital: ${self.capital:.2f} | Target: ${self.daily_target}/day")
        print(f"{'='*60}\n")

        self.logger.log_event("backtest_start", {
            "symbols": symbols, "days": days, "capital": self.capital
        })

        # Fetch data for all symbols
        print("[1/4] Fetching market data...")
        all_dfs = {}
        for sym in symbols:
            try:
                df = self.fetcher.get_binance_klines(symbol=sym, interval=interval, limit=days * 96)
                if not df.empty and len(df) > 30:
                    df = TechnicalIndicators.add_all_indicators(df)
                    all_dfs[sym] = df
            except Exception as e:
                continue

        print(f"  Loaded {len(all_dfs)} tokens with sufficient data")

        if not all_dfs:
            return {"error": "No data available for any symbol"}

        # Get common timeline
        main_sym = list(all_dfs.keys())[0]
        timeline_len = min(len(df) for df in all_dfs.values())

        print(f"[2/4] Running simulation ({timeline_len} candles)...")

        # Reset state
        self.positions = []
        self.completed_trades = []
        self.total_profit = 0.0
        self.capital = self.initial_capital
        self.risk_mgr = RiskManager(self.capital)
        self.wins = 0
        self.losses = 0

        # Track per-strategy performance
        strategy_stats = {}
        strategy_trades = {}

        # Iterate through candles
        for idx in range(timeline_len):
            # Check existing positions
            self.check_positions(all_dfs)

            # Check risk limits
            if self.risk_mgr.check_daily_loss_limit():
                print(f"\n🛑 {self.risk_mgr.halt_reason}")
                break
            if self.risk_mgr.check_max_drawdown():
                print(f"\n🛑 {self.risk_mgr.halt_reason}")
                break

            # Scan for new opportunities
            if not self.risk_mgr.can_open_position(self.positions):
                continue

            best_signal = None
            best_confidence = 0

            for sym, df in all_dfs.items():
                if idx >= len(df):
                    continue

                # Use data up to current candle
                sub_df = df.iloc[:idx+1]
                if len(sub_df) < 20:
                    continue

                # Run all strategies
                signals = self.scorer.evaluate_all(sub_df)
                for sig in signals:
                    sig["symbol"] = sym
                    if sig["confidence"] > best_confidence:
                        best_confidence = sig["confidence"]
                        best_signal = sig

            # Open best signal
            if best_signal and best_confidence >= 0.3:
                sym = best_signal["symbol"]
                if sym in all_dfs:
                    self._open_position(best_signal, all_dfs[sym])

            # Check daily target
            if self.total_profit >= self.daily_target:
                print(f"\n🎯 DAILY TARGET REACHED: ${self.total_profit:.2f}")
                # Close all positions
                for pos in list(self.positions):
                    df = all_dfs.get(pos.symbol)
                    if df is not None and idx < len(df):
                        self._close_position(pos, df.iloc[idx]["close"], "target_reached")
                break

        # Close remaining positions
        print(f"\n[3/4] Closing remaining positions...")
        for pos in list(self.positions):
            df = all_dfs.get(pos.symbol)
            if df is not None:
                self._close_position(pos, df.iloc[-1]["close"], "end_of_backtest")

        # Calculate per-strategy stats
        for trade in self.completed_trades:
            strat = trade["strategy"]
            if strat not in strategy_stats:
                strategy_stats[strat] = {"trades": 0, "wins": 0, "profit": 0.0}
            strategy_stats[strat]["trades"] += 1
            strategy_stats[strat]["profit"] += trade["pnl_usd"]
            if trade["pnl_usd"] > 0:
                strategy_stats[strat]["wins"] += 1

        # Calculate drawdown
        peak = self.initial_capital
        max_dd = 0
        running_capital = self.initial_capital
        for trade in self.completed_trades:
            running_capital += trade["pnl_usd"]
            if running_capital > peak:
                peak = running_capital
            dd = (peak - running_capital) / peak
            max_dd = max(max_dd, dd)

        # Results
        total_trades = len(self.completed_trades)
        win_rate = (self.wins / total_trades * 100) if total_trades > 0 else 0

        results = {
            "mode": "backtest",
            "capital_start": self.initial_capital,
            "capital_end": round(self.capital, 2),
            "total_profit": round(self.total_profit, 2),
            "total_profit_pct": round(self.total_profit / self.initial_capital * 100, 2),
            "total_trades": total_trades,
            "win_trades": self.wins,
            "loss_trades": self.losses,
            "win_rate": round(win_rate, 1),
            "max_drawdown_pct": round(max_dd * 100, 2),
            "avg_trade": round(self.total_profit / total_trades, 4) if total_trades > 0 else 0,
            "daily_target": self.daily_target,
            "target_met": bool(self.total_profit >= self.daily_target),
            "strategy_breakdown": {
                k: {
                    "trades": v["trades"],
                    "wins": v["wins"],
                    "win_rate": round(v["wins"] / v["trades"] * 100, 1),
                    "profit": round(float(v["profit"]), 2)
                } for k, v in strategy_stats.items()
            },
            "symbols_tested": list(all_dfs.keys()),
            "timestamp": datetime.now().isoformat()
        }

        # Print results
        print(f"\n{'='*60}")
        print(f"  BACKTEST RESULTS")
        print(f"{'='*60}")
        print(f"  Start Capital:  ${self.initial_capital:.2f}")
        print(f"  End Capital:    ${results['capital_end']:.2f}")
        print(f"  Total Profit:   ${results['total_profit']:.2f} ({results['total_profit_pct']:.1f}%)")
        print(f"  Trades:         {total_trades} (W:{self.wins} / L:{self.losses})")
        print(f"  Win Rate:       {win_rate:.1f}%")
        print(f"  Max Drawdown:   {max_dd*100:.1f}%")
        print(f"  Avg Trade:      ${results['avg_trade']:.4f}")
        print(f"  Target Met:     {'✅' if results['target_met'] else '❌'}")
        print(f"\n  Strategy Breakdown:")
        for strat, stats in strategy_stats.items():
            wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
            print(f"    {strat:15s}: {stats['trades']} trades, ${stats['profit']:.2f} (WR: {wr:.0f}%)")

        # Save results
        output_dir = "/home/vladni/trading-bot/backtest_data"
        os.makedirs(output_dir, exist_ok=True)
        results_path = os.path.join(output_dir, "supercharged_results.json")
        with open(results_path, "w") as f:
            json.dump(results, f, indent=2)
        print(f"\n  Results saved to: {results_path}")

        # Save full trade log
        trades_path = os.path.join(output_dir, "supercharged_trades.json")
        with open(trades_path, "w") as f:
            json.dump(self.completed_trades, f, indent=2)

        self.logger.log_event("backtest_complete", results)
        return results

    def run_paper_trade_cycle(self, symbols: List[str] = None) -> Dict:
        """
        Run a single paper trade cycle:
        1. Fetch real-time data for all tokens
        2. Run multi-strategy scan
        3. Manage open positions
        4. Log results
        """
        print(f"\n{'='*40}")
        print(f"  PLUTUS PAPER TRADE — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        capital_display = self.capital
        print(f"  Capital: ${capital_display:.2f} | Positions: {len(self.positions)}")
        print(f"{'='*40}")

        if symbols is None:
            symbols = self.scan_tokens(max_tokens=30)

        # Fetch data
        all_dfs = {}
        for sym in symbols:
            try:
                df = self.fetcher.get_binance_klines(symbol=sym, interval="15m", limit=96)
                if not df.empty and len(df) > 30:
                    df = TechnicalIndicators.add_all_indicators(df)
                    all_dfs[sym] = df
            except Exception:
                continue

        # Manage existing positions
        print(f"\n  Managing {len(self.positions)} open positions...")
        self.check_positions(all_dfs)

        # Scan for new opportunities
        if self.risk_mgr.can_open_position(self.positions):
            print(f"\n  Scanning {len(all_dfs)} tokens for signals...")
            all_signals = []
            for sym, df in all_dfs.items():
                signals = self.scorer.evaluate_all(df)
                for sig in signals:
                    sig["symbol"] = sym
                    all_signals.append(sig)

            # Sort by confidence
            all_signals.sort(key=lambda x: x["confidence"], reverse=True)

            if all_signals:
                print(f"\n  Top signals:")
                for sig in all_signals[:5]:
                    status = "✅" if sig["confidence"] >= 0.5 else "⚠️"
                    print(f"    {status} {sig['symbol']:12s} | {sig['strategy']:15s} | "
                          f"conf: {sig['confidence']:.2f} | {sig.get('reason', '')[:50]}")

                # Open best signal
                best = all_signals[0]
                if best["confidence"] >= StrategyConfig.paper_confidence_gate:
                    self._open_position(best, all_dfs[best["symbol"]])
            else:
                print("  No signals found.")

        # Status
        unrealized = sum(
            pos.pnl_usd(all_dfs[pos.symbol].iloc[-1]["close"])
            for pos in self.positions if pos.symbol in all_dfs
        )

        status = {
            "time": datetime.now().isoformat(),
            "capital": round(self.capital, 2),
            "total_profit": round(self.total_profit, 2),
            "open_positions": len(self.positions),
            "unrealized_pnl": round(unrealized, 2),
            "total_trades": len(self.completed_trades),
            "win_rate": round(self.wins / max(1, len(self.completed_trades)) * 100, 1)
        }

        print(f"\n  Status: Capital=${status['capital']:.2f} | "
              f"PnL=${status['total_profit']:.2f} | "
              f"Open={status['open_positions']} | "
              f"Unrealized=${status['unrealized_pnl']:.2f}")

        self.logger.log_event("paper_cycle_complete", status)
        return status


# ─── Entry Point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Plutus Supercharged Trading Engine")
    parser.add_argument("--mode", choices=["backtest", "paper"], default="backtest")
    parser.add_argument("--capital", type=float, default=20.0)
    parser.add_argument("--target", type=float, default=1.0)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()

    engine = PlutusSupercharged(
        capital=args.capital,
        mode=args.mode,
        daily_target=args.target
    )

    if args.mode == "backtest":
        results = engine.run_backtest(days=args.days)
    elif args.mode == "paper":
        import time
        print("[PAPER] Starting continuous paper trading loop (15min intervals)...")
        while True:
            try:
                results = engine.run_paper_trade_cycle()
                print(f"[PAPER] Cycle complete. Sleeping 900s...")
            except KeyboardInterrupt:
                print("\n[PAPER] Stopped by user")
                break
            except Exception as e:
                print(f"[PAPER] Error: {e}. Retrying in 60s...")
                time.sleep(60)
                continue
            time.sleep(900)
