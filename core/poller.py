"""Main polling loop.

Every POLL_INTERVAL_SECONDS:
  1. Fetch all live matches.
  2. Also include any match_ids that have active subscriptions (even if
     the API momentarily didn't list them as live).
  3. For each, fetch info + live + commentary + scorecard.
  4. Run EventDetector against previous snapshot.
  5. Dispatch unseen events.
  6. Persist new state.
  7. Save XI when match ends (for next-match diff).
"""
import asyncio
import logging

import db
from config import POLL_INTERVAL_SECONDS
from cricket_api import CricketAPI
from dispatcher import Dispatcher
from event_detector import EventDetector, build_new_state

log = logging.getLogger(__name__)


class Poller:
    def __init__(self, api: CricketAPI, dispatcher: Dispatcher):
        self.api = api
        self.dispatcher = dispatcher
        self.detector = EventDetector()
        self._stop = asyncio.Event()

    def stop(self):
        self._stop.set()

    async def run(self):
        log.info("Poller starting (interval=%ss)", POLL_INTERVAL_SECONDS)
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception:
                log.exception("Poller tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), POLL_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
        log.info("Poller stopped")

    async def _tick(self):
        matches = await self.api.get_live_matches()
        live_ids = {m["match_id"] for m in matches}

        # Also poll any match with subscribers but not currently "live"
        # (covers pre-toss window, rain delays, etc.)
        tracked = await self._get_all_tracked_match_ids()
        match_ids = live_ids | tracked

        if not match_ids:
            log.debug("No matches to poll")
            return

        log.debug("Polling %d match(es): %s", len(match_ids), match_ids)
        # Poll matches concurrently but with a small cap to avoid rate limits
        sem = asyncio.Semaphore(5)

        async def _process(mid: str):
            async with sem:
                try:
                    await self._process_match(mid)
                except Exception:
                    log.exception("Failed to process match %s", mid)

        await asyncio.gather(*[_process(mid) for mid in match_ids])

    async def _get_all_tracked_match_ids(self) -> set[str]:
        """All match_ids from subscriptions except '*'."""
        import aiosqlite
        from config import DB_PATH
        async with aiosqlite.connect(DB_PATH) as conn:
            cur = await conn.execute(
                "SELECT DISTINCT match_id FROM subscriptions WHERE match_id != '*'"
            )
            return {r[0] for r in await cur.fetchall()}

    async def _process_match(self, match_id: str):
        # Fetch all endpoints concurrently
        info_task = self.api.get_match_info(match_id)
        live_task = self.api.get_live(match_id)
        comm_task = self.api.get_commentary(match_id, limit=10)
        card_task = self.api.get_scorecard(match_id)

        info, live, commentary, card = await asyncio.gather(
            info_task, live_task, comm_task, card_task
        )

        prev_state = await db.get_match_state(match_id) or {}

        # Look up previous XI for diffing (team a & b)
        team_a_id = (info.get("team_a") or {}).get("id", "")
        team_b_id = (info.get("team_b") or {}).get("id", "")
        last_xi_a = await db.get_last_xi(team_a_id) if team_a_id else None
        last_xi_b = await db.get_last_xi(team_b_id) if team_b_id else None

        events = self.detector.detect_all(
            match_id=match_id,
            match_info=info,
            live=live,
            commentary=commentary,
            scorecard=card,
            prev_state=prev_state,
            last_xi_a=last_xi_a,
            last_xi_b=last_xi_b,
        )

        if events:
            log.info("Match %s: detected %d event(s): %s",
                     match_id, len(events), [e.type for e in events])
            await self.dispatcher.dispatch(match_id, events)

        # If we just fired PLAYING_XI, save current XI as "last_xi" for future diffs
        for ev in events:
            if ev.type == "PLAYING_XI":
                if team_a_id:
                    await db.save_xi(team_a_id, match_id, ev.data["team_a_xi"])
                if team_b_id:
                    await db.save_xi(team_b_id, match_id, ev.data["team_b_xi"])

        # Persist new state snapshot
        new_state = build_new_state(prev_state, live, info, events)
        await db.save_match_state(match_id, new_state)
