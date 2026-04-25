"""Telegram bot command handlers.

Commands:
  /start              — register + help text
  /matches            — list currently live matches
  /subscribe <id>     — subscribe to a specific match
  /subscribe all      — subscribe to all live matches ('*')
  /unsubscribe <id>   — unsubscribe from a match
  /mysubs             — list your subscriptions
  /help               — show help
"""
import logging

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, ContextTypes,
)

import db
from cricket_api import CricketAPI
from config import TELEGRAM_BOT_TOKEN

log = logging.getLogger(__name__)
PLATFORM = "telegram"


HELP_TEXT = (
    "🏏 *Cricket Milestone Bot*\n\n"
    "I send live cricket alerts — toss, wickets, fifties, big overs, "
    "hat-tricks, and more.\n\n"
    "*Commands:*\n"
    "/matches — list live matches\n"
    "/subscribe <match_id> — follow a match\n"
    "/subscribe all — follow all live matches\n"
    "/unsubscribe <match_id> — stop following\n"
    "/mysubs — your current subscriptions\n"
    "/help — show this message"
)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = str(update.effective_chat.id)
    await db.add_user(chat_id, PLATFORM, user.username or "")
    await update.message.reply_markdown(
        f"👋 Welcome, {user.first_name or 'there'}!\n\n{HELP_TEXT}"
    )


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_markdown(HELP_TEXT)


async def cmd_matches(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    api: CricketAPI = ctx.application.bot_data["api"]
    matches = await api.get_live_matches()
    if not matches:
        await update.message.reply_text("No live matches right now. Check back later!")
        return
    lines = ["🏏 *Live matches:*", ""]
    for m in matches[:15]:
        lines.append(
            f"`{m['match_id']}` — {m['short_title'] or m['title']} "
            f"({m.get('format','')})"
        )
    lines.append("\nUse `/subscribe <match_id>` to follow one.")
    await update.message.reply_markdown("\n".join(lines))


async def cmd_subscribe(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    if not ctx.args:
        await update.message.reply_text(
            "Usage: /subscribe <match_id>  or  /subscribe all"
        )
        return
    target = ctx.args[0].strip().lower()
    match_id = "*" if target == "all" else ctx.args[0].strip()

    await db.add_user(chat_id, PLATFORM)
    await db.add_subscription(chat_id, PLATFORM, match_id)
    if match_id == "*":
        await update.message.reply_text(
            "✅ Subscribed to alerts for ALL live matches."
        )
    else:
        await update.message.reply_text(
            f"✅ Subscribed to match {match_id}. You'll get alerts here."
        )


async def cmd_unsubscribe(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    if not ctx.args:
        await update.message.reply_text("Usage: /unsubscribe <match_id>")
        return
    target = ctx.args[0].strip().lower()
    match_id = "*" if target == "all" else ctx.args[0].strip()
    n = await db.remove_subscription(chat_id, PLATFORM, match_id)
    if n:
        await update.message.reply_text(f"🛑 Unsubscribed from {match_id}.")
    else:
        await update.message.reply_text(f"You weren't subscribed to {match_id}.")


async def cmd_mysubs(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    subs = await db.get_user_subscriptions(chat_id, PLATFORM)
    if not subs:
        await update.message.reply_text(
            "You have no subscriptions. Use /matches then /subscribe <id>."
        )
        return
    lines = ["*Your subscriptions:*"]
    for s in subs:
        lines.append(f"• `{s}`" if s != "*" else "• _all live matches_")
    await update.message.reply_markdown("\n".join(lines))


def build_application(api: CricketAPI) -> Application:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.bot_data["api"] = api
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("matches", cmd_matches))
    app.add_handler(CommandHandler("subscribe", cmd_subscribe))
    app.add_handler(CommandHandler("unsubscribe", cmd_unsubscribe))
    app.add_handler(CommandHandler("mysubs", cmd_mysubs))
    return app
