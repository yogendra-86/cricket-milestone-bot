"""Dispatcher: sends formatted messages to all subscribers of a match
on the correct platform (Telegram and/or WhatsApp).
"""
import asyncio
import logging

from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError

import db
from config import (
    TELEGRAM_BOT_TOKEN, WHATSAPP_ENABLED,
    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM,
)
from event_detector import Event
from formatter import format_event

log = logging.getLogger(__name__)


class Dispatcher:
    def __init__(self):
        self.tg_bot = Bot(token=TELEGRAM_BOT_TOKEN)
        self.twilio = None
        if WHATSAPP_ENABLED:
            try:
                from twilio.rest import Client
                self.twilio = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)
                log.info("WhatsApp dispatch enabled via Twilio")
            except Exception as e:
                log.warning("Twilio init failed, WhatsApp disabled: %s", e)

    async def dispatch(self, match_id: str, events: list[Event]) -> None:
        if not events:
            return

        subscribers = await db.get_subscriptions_for_match(match_id)
        if not subscribers:
            log.debug("No subscribers for match %s — skipping %d event(s)",
                      match_id, len(events))
            # Still mark as "sent" to avoid resending later if someone subscribes
            for ev in events:
                await db.mark_event_sent(match_id, ev.key)
            return

        for ev in events:
            if await db.was_event_sent(match_id, ev.key):
                continue
            text = format_event(ev)
            log.info("Dispatching [%s] %s to %d subscriber(s)",
                     ev.type, ev.key, len(subscribers))
            for chat_id, platform in subscribers:
                try:
                    if platform == "telegram":
                        await self._send_telegram(chat_id, text)
                    elif platform == "whatsapp":
                        await self._send_whatsapp(chat_id, text)
                except Exception as e:
                    log.warning("Send failed to %s/%s: %s", platform, chat_id, e)
            await db.mark_event_sent(match_id, ev.key)
            # Gentle pacing between events to respect Telegram's 30 msg/sec global limit
            await asyncio.sleep(0.1)

    async def _send_telegram(self, chat_id: str, text: str) -> None:
        try:
            await self.tg_bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
        except TelegramError as e:
            # Fall back to plain text if Markdown parsing fails
            log.debug("Telegram markdown failed (%s); retrying as plain", e)
            await self.tg_bot.send_message(chat_id=chat_id, text=text)

    async def _send_whatsapp(self, chat_id: str, text: str) -> None:
        if not self.twilio:
            return
        # chat_id for WhatsApp should be stored as 'whatsapp:+1234...'
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.twilio.messages.create(
                from_=TWILIO_WHATSAPP_FROM,
                to=chat_id if chat_id.startswith("whatsapp:") else f"whatsapp:{chat_id}",
                body=text,
            ),
        )
