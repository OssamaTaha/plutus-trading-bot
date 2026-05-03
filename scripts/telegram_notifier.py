#!/usr/bin/env python3
"""
Plutus Telegram Notifier
Sends trading alerts and summaries to Telegram.
Uses the Hermes send_message tool via subprocess or direct API.
"""

import os
import json
import requests
from datetime import datetime
from dotenv import load_dotenv

# Load env from wa-order-bot
load_dotenv('/home/vladni/Projects/wa-order-bot/.env')


class PlutusTelegram:
    """Telegram notification handler for Plutus trading bot."""

    def __init__(self):
        # Get bot token from env or config
        self.bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
        self.enabled = bool(self.bot_token and self.chat_id)
        self.base_url = f"https://api.telegram.org/bot{self.bot_token}" if self.bot_token else ""

    def send_message(self, text: str, parse_mode: str = "Markdown") -> bool:
        """Send a message to Telegram."""
        if not self.enabled:
            print(f"[TELEGRAM] Would send: {text[:100]}...")
            return False

        try:
            url = f"{self.base_url}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True
            }
            resp = requests.post(url, json=payload, timeout=10)
            resp.raise_for_status()
            return True
        except Exception as e:
            print(f"[TELEGRAM] Send failed: {e}")
            return False

    def format_trade_alert(self, trade: Dict, is_open: bool = True) -> str:
        """Format a trade alert message."""
        if is_open:
            return (
                f"🟢 **Plutus — New Position**\n\n"
                f"📍 {trade['symbol']}\n"
                f"💰 Entry: `${trade['entry_price']:.4f}`\n"
                f"📊 Size: `${trade['size_usd']:.0f}`\n"
                f"🛑 Stop: `${trade['stop_loss']:.4f}`\n"
                f"🎯 Target: `${trade['take_profit']:.4f}`\n"
                f"🧠 Strategy: `{trade['strategy']}` (conf: {trade['confidence']})\n"
                f"⏰ {datetime.now().strftime('%H:%M:%S')}"
            )
        else:
            emoji = "✅" if trade.get("pnl_usd", 0) > 0 else "❌"
            pnl = trade.get("pnl_usd", 0)
            pnl_pct = trade.get("pnl_pct", 0)
            sign = "+" if pnl >= 0 else ""
            return (
                f"{emoji} **Plutus — Position Closed**\n\n"
                f"📍 {trade['symbol']}\n"
                f"💰 Entry: `${trade['entry_price']:.4f}` → Exit: `${trade['exit_price']:.4f}`\n"
                f"📊 PnL: **{sign}${pnl:.2f} ({sign}{pnl_pct:.1f}%)**\n"
                f"🧠 Strategy: `{trade['strategy']}`\n"
                f"📝 Reason: `{trade.get('exit_reason', 'unknown')}`\n"
                f"⏰ {datetime.now().strftime('%H:%M:%S')}"
            )

    def format_daily_summary(self, results: Dict) -> str:
        """Format daily summary message."""
        emoji = "🟢" if results.get("total_profit", 0) >= 0 else "🔴"
        sign = "+" if results.get("total_profit", 0) >= 0 else ""

        msg = (
            f"{emoji} **Plutus Daily Summary**\n"
            f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
            f"💰 Capital: `${results.get('capital_end', 0):.2f}`\n"
            f"📊 Profit: **{sign}${results.get('total_profit', 0):.2f}**\n"
            f"🎯 Target: ${results.get('daily_target', 0):.2f} {'✅' if results.get('target_met') else '❌'}\n"
            f"📈 Trades: {results.get('total_trades', 0)} "
            f"(W:{results.get('win_trades', 0)} / L:{results.get('loss_trades', 0)})\n"
            f"🎯 Win Rate: {results.get('win_rate', 0):.1f}%\n"
            f"📉 Max DD: {results.get('max_drawdown_pct', 0):.1f}%"
        )

        # Strategy breakdown
        strat_data = results.get("strategy_breakdown", {})
        if strat_data:
            msg += "\n\n**Strategies:**\n"
            for name, stats in strat_data.items():
                msg += f"  • `{name}`: {stats['trades']} trades, ${stats['profit']:.2f} (WR: {stats['win_rate']:.0f}%)\n"

        return msg

    def format_backtest_summary(self, results: Dict) -> str:
        """Format backtest results message."""
        msg = (
            f"📊 **Plutus Supercharged — Backtest Results**\n\n"
            f"💵 Start: `${results.get('capital_start', 0):.2f}` → End: `${results.get('capital_end', 0):.2f}`\n"
            f"📈 Profit: `${results.get('total_profit', 0):.2f}` ({results.get('total_profit_pct', 0):.1f}%)\n"
            f"🎯 Win Rate: {results.get('win_rate', 0):.1f}%\n"
            f"📉 Max DD: {results.get('max_drawdown_pct', 0):.1f}%\n"
            f"🔢 Trades: {results.get('total_trades', 0)}\n"
        )

        strat_data = results.get("strategy_breakdown", {})
        if strat_data:
            msg += "\n**Strategy Breakdown:**\n"
            for name, stats in strat_data.items():
                msg += f"  • `{name}`: {stats['trades']} trades, ${stats['profit']:.2f}, WR {stats['win_rate']}%\n"

        return msg

    def send_trade_alert(self, trade: Dict, is_open: bool = True):
        """Send a trade alert."""
        msg = self.format_trade_alert(trade, is_open)
        return self.send_message(msg)

    def send_daily_summary(self, results: Dict):
        """Send daily summary."""
        msg = self.format_daily_summary(results)
        return self.send_message(msg)

    def send_backtest_results(self, results: Dict):
        """Send backtest results."""
        msg = self.format_backtest_summary(results)
        return self.send_message(msg)


if __name__ == "__main__":
    # Test
    notifier = PlutusTelegram()

    test_trade = {
        "symbol": "ETHUSDT",
        "entry_price": 3500.0,
        "size_usd": 20,
        "stop_loss": 3482.5,
        "take_profit": 3535.0,
        "strategy": "dip_buy",
        "confidence": 0.75
    }

    notifier.send_trade_alert(test_trade, is_open=True)
    print("Telegram notification test complete.")
