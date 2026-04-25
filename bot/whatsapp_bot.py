"""WhatsApp webhook using Twilio + FastAPI.

Twilio posts inbound WhatsApp messages to this webhook. Users text commands
like `subscribe 12345`, `matches`, `mysubs`, `help` — same semantics as the
Telegram bot but without the leading slash.

Run as a separate process: `uvicorn whatsapp_bot:app --host 0.0.0.0 --port 8000`
Then point your Twilio WhatsApp Sandbox/Number's "When a message comes in"
webhook to https://your-host/whatsapp

This file is OPTIONAL — the bot works fine with Telegram only.
Only start it if TWILIO_* env vars are configured.
"""
import asyncio
import logging

from fastapi import FastAPI, Form, Response

import db
from cricket_api import CricketAPI

log = logging.getLogger(__name__)
PLATFORM = "whatsapp"

app = FastAPI()
_api: CricketAPI | None = None


def get_api() -> CricketAPI:
    global _api
    if _api is None:
        _api = CricketAPI()
    return _api


def _twiml(text: str) -> Response:
    """Return a TwiML response Twilio will deliver back to the user."""
    body = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Message>{_escape(text)}</Message></Response>'
    )
    return Response(content=body, media_type="application/xml")


def _escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


HELP = (
    "🏏 Cricket Milestone Bot\n"
    "Commands (no slash needed):\n"
    "• matches — list live matches\n"
    "• subscribe <id> — follow a match\n"
    "• subscribe all — follow all live\n"
    "• unsubscribe <id> — stop following\n"
    "• mysubs — your subscriptions\n"
    "• help — show this"
)


@app.post("/whatsapp")
async def inbound(From: str = Form(...), Body: str = Form("")):
    chat_id = From  # e.g. "whatsapp:+14155551234"
    text = (Body or "").strip()
    parts = text.split()
    cmd = (parts[0] if parts else "").lower()
    args = parts[1:]

    await db.add_user(chat_id, PLATFORM)

    if cmd in ("start", "hi", "hello", "help", ""):
        return _twiml(HELP)

    if cmd == "matches":
        matches = await get_api().get_live_matches()
        if not matches:
            return _twiml("No live matches right now.")
        lines = ["Live matches:"]
        for m in matches[:10]:
            lines.append(f"{m['match_id']} — {m['short_title'] or m['title']}")
        lines.append("\nReply 'subscribe <id>' to follow one.")
        return _twiml("\n".join(lines))

    if cmd == "subscribe":
        if not args:
            return _twiml("Usage: subscribe <match_id>  or  subscribe all")
        match_id = "*" if args[0].lower() == "all" else args[0]
        await db.add_subscription(chat_id, PLATFORM, match_id)
        return _twiml(f"✅ Subscribed to {match_id}.")

    if cmd == "unsubscribe":
        if not args:
            return _twiml("Usage: unsubscribe <match_id>")
        match_id = "*" if args[0].lower() == "all" else args[0]
        n = await db.remove_subscription(chat_id, PLATFORM, match_id)
        return _twiml(f"🛑 Unsubscribed from {match_id}." if n
                      else f"You weren't subscribed to {match_id}.")

    if cmd == "mysubs":
        subs = await db.get_user_subscriptions(chat_id, PLATFORM)
        if not subs:
            return _twiml("You have no subscriptions.")
        return _twiml("Your subscriptions:\n" +
                      "\n".join(s if s != "*" else "all live matches" for s in subs))

    return _twiml(f"Unknown command: {cmd}\n\n{HELP}")


@app.on_event("startup")
async def startup():
    await db.init_db()
