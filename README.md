# 🏏 Cricket Milestone Bot

A Telegram + WhatsApp bot that sends live cricket milestone alerts — toss,
wickets (with 4s/6s & strike rate), fifties, centuries, big overs, hat-tricks,
partnership stands, bowler spells, and final results.

## Features

13 event types detected in real time:

| # | Event | Trigger |
|---|---|---|
| 1 | Toss | Toss result announced |
| 2 | Playing XI (with IN/OUT diff vs last match) | Both XIs published |
| 3 | Wicket (batsman 4s, 6s, SR, partnership broken) | Any dismissal |
| 4 | Score update | End of over 6, 16, 20 (T20); configurable |
| 5 | Big over | >15 runs in a single over |
| 6 | Fifty / Century | Batsman crosses 50, 100 |
| 7 | Bowler 3+ wickets | Wickets hit 3, 4, 5 |
| 8 | Full bowling spell | Bowler finishes 4 overs (T20) |
| 9 | End of 1st innings scorecard | Innings break |
| 10 | 2nd innings target + RRR | Chase begins |
| 11 | Match result | Match completed |
| 12 | 50/100-run partnership | Stand crosses threshold |
| 13 | Hat-trick | 3 wickets in 3 consecutive legal balls |

## Architecture

```
┌─────────────┐     ┌──────────┐     ┌──────────────┐
│ Entity Sport│◄────│  Poller  │────►│Event Detector│
│     API     │     └──────────┘     └──────┬───────┘
└─────────────┘                             │
                                            ▼
                                    ┌───────────────┐
                                    │  Dispatcher   │
                                    └───┬───────┬───┘
                                        │       │
                              ┌─────────▼─┐  ┌──▼────────┐
                              │ Telegram  │  │ WhatsApp  │
                              │   Bot     │  │ (Twilio)  │
                              └───────────┘  └───────────┘
                                        │       │
                                        ▼       ▼
                              ┌─────────────────────┐
                              │ SQLite: users, subs,│
                              │ sent_events, XI log │
                              └─────────────────────┘
```

**Key design choices:**
- Stateful snapshot per match in SQLite → detects cross-threshold transitions
- Idempotent event dedup via `sent_events` table → no duplicate alerts
- Provider-agnostic: swap `cricket_api.py` to change APIs
- Two processes: main bot (Telegram + poller) and optional WhatsApp webhook

## Setup

### 1. Install

```bash
cd cricket-milestone-bot
python -m venv venv
source venv/bin/activate        # or: venv\Scripts\activate on Windows
pip install -r requirements.txt
```

### 2. Configure

```bash
cp .env.example .env
# edit .env and fill in:
#   ENTITY_SPORT_TOKEN      (get from https://www.entitysport.com/)
#   TELEGRAM_BOT_TOKEN      (create via @BotFather on Telegram)
#   TWILIO_*                (optional — leave blank for Telegram only)
```

### 3. Run Telegram bot + poller

```bash
python main.py
```

### 4. (Optional) Run WhatsApp webhook

In a second terminal:

```bash
pip install fastapi uvicorn
uvicorn whatsapp_bot:app --host 0.0.0.0 --port 8000
```

Then expose it publicly (via ngrok, a VPS, Fly.io, etc.) and point your
Twilio WhatsApp number's inbound webhook to `https://your-host/whatsapp`.

## Usage (Telegram)

Once your bot is running, in Telegram:

```
/start                   register & see help
/matches                 list currently live matches
/subscribe 128391        follow a specific match
/subscribe all           follow every live match
/mysubs                  show your subscriptions
/unsubscribe 128391      stop following a match
```

WhatsApp commands are the same but without the leading `/`.

## Swapping the API Provider

The entire API surface is isolated in `cricket_api.py`. To use Sportmonks
or CricAPI instead of Entity Sport:

1. Reimplement the five `CricketAPI` methods: `get_live_matches`,
   `get_match_info`, `get_live`, `get_scorecard`, `get_commentary`.
2. Adjust the `normalize_*` functions so their return shape matches
   what the detector expects (the detector reads a fixed schema).

Nothing else needs to change.

## Deployment

A ~$5/mo VPS (Hetzner, DigitalOcean) or Fly.io/Railway free tier is plenty.

**Systemd example** (`/etc/systemd/system/cricket-bot.service`):

```ini
[Unit]
Description=Cricket Milestone Bot
After=network.target

[Service]
User=bot
WorkingDirectory=/opt/cricket-milestone-bot
EnvironmentFile=/opt/cricket-milestone-bot/.env
ExecStart=/opt/cricket-milestone-bot/venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now cricket-bot
journalctl -u cricket-bot -f        # tail logs
```

## Troubleshooting

**No events firing during a live match**
- Check `LOG_LEVEL=DEBUG` in `.env` to see what the poller sees
- Verify Entity Sport plan includes ball-by-ball endpoint
- Some providers add a 30–90s delay; polling every 12s is safe

**Telegram messages not arriving**
- Confirm the user has sent `/start` at least once
- Check bot isn't blocked; Telegram silently drops to blocked users
- Look for rate-limit errors in logs (>30 msgs/sec is the cap)

**WhatsApp shows "session expired"**
- Twilio requires users to message the bot in the last 24h before you can
  send freeform replies. Either use approved templates or nudge users to
  text the bot first.

## Notes & Caveats

- Big-over detection is approximated from score/over snapshots between
  polls. With a 12s interval it's reliable for completed overs, but if
  your API provides exact per-ball runs, wire that in for precision.
- The first match of a series has no `last_xi` to diff against — the XI
  message will show the full XI and skip the "changes" section.
- Hat-trick detection walks the last 10 deliveries from commentary; if
  your API returns fewer or orders them oldest-first, flip the slice logic
  in `_detect_hat_trick`.
- All data is stored locally in SQLite (`bot.db`). For multi-instance
  deploys, swap to Postgres — change the `aiosqlite` calls in `db.py`.
