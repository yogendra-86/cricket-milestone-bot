"""Entry point.

Runs:
  - DB init
  - Telegram bot (long polling for commands)
  - Match poller (detects events, dispatches alerts)

WhatsApp webhook (whatsapp_bot.py) runs as a SEPARATE process — start it
with uvicorn if you need WhatsApp:
    uvicorn whatsapp_bot:app --host 0.0.0.0 --port 8000

Run: python main.py
"""
import asyncio
import logging
import signal

import db
from config import setup_logging
from cricket_api import CricketAPI
from dispatcher import Dispatcher
from poller import Poller
from telegram_bot import build_application

log = logging.getLogger(__name__)


async def main():
    setup_logging()
    await db.init_db()

    api = CricketAPI()
    dispatcher = Dispatcher()
    poller = Poller(api, dispatcher)

    tg_app = build_application(api)

    # Start Telegram bot
    await tg_app.initialize()
    await tg_app.start()
    await tg_app.updater.start_polling()
    log.info("Telegram bot started")

    poller_task = asyncio.create_task(poller.run(), name="poller")

    stop_event = asyncio.Event()

    def _handle_signal(*_):
        log.info("Shutdown signal received")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_signal)
        except NotImplementedError:
            # Windows: fallback to signal.signal
            signal.signal(sig, lambda *a: _handle_signal())

    try:
        await stop_event.wait()
    finally:
        log.info("Shutting down...")
        poller.stop()
        await asyncio.gather(poller_task, return_exceptions=True)

        await tg_app.updater.stop()
        await tg_app.stop()
        await tg_app.shutdown()
        await api.close()
        log.info("Bye")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
