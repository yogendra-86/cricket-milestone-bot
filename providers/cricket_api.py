"""CricketData.org (formerly CricAPI) API wrapper.

Free tier signup: https://cricketdata.org/signup.aspx
API docs: https://cricketdata.org/how-to-use-cricket-data-api.aspx

Endpoints used:
  GET /currentMatches?apikey=...&offset=0          → live + recent matches
  GET /match_info?apikey=...&id=<match_id>         → match meta (toss, status, score)
  GET /match_squad?apikey=...&id=<match_id>        → playing XI for both teams
  GET /match_scorecard?apikey=...&id=<match_id>    → scorecard with batsmen/bowlers
  GET /match_bbb?apikey=...&id=<match_id>          → ball-by-ball (paid plans only)

IMPORTANT: CricketData.org doesn't have a single "live" endpoint like Entity
Sport. We assemble live state by combining /match_info + /match_scorecard.

Free tier: 100 hits/day. With 4 endpoints per match poll, you can poll a
single match ~25 times/day on free tier — only useful for testing.
For real use: Plan S ($5.99/mo, 2000 hits/day) or M ($12.99/mo, 10000/day).

LIMITATIONS vs Entity Sport (the trade-off for cheap pricing):
- No partnership data → PARTNERSHIP_50/100 events won't fire
- No ball-by-ball on free tier → HAT_TRICK won't fire
- No "last ball" object → wicket detection happens via state-diff, so the
  WICKET event has less info (no fielder name, no SR at the moment of
  dismissal). Wickets still fire reliably.
- Strike rotation not exposed → batsman "on_strike" always False
"""
import logging
import re
from typing import Any

import httpx

from config import CRICKETDATA_API_KEY, CRICKETDATA_BASE_URL

log = logging.getLogger(__name__)


class CricketAPI:
    def __init__(self, base_url: str = CRICKETDATA_BASE_URL,
                 api_key: str = CRICKETDATA_API_KEY, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.client = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self.client.aclose()

    async def _get(self, path: str, params: dict | None = None) -> Any:
        params = {**(params or {}), "apikey": self.api_key}
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            r = await self.client.get(url, params=params)
            r.raise_for_status()
            data = r.json()

            # CricketData.org wraps responses as:
            # { "apikey": "...", "data": {...} or [...], "status": "success", "info": {...} }
            # On error: { "status": "failure", "reason": "..." }
            if isinstance(data, dict) and data.get("status") == "failure":
                log.warning("API failure on %s: %s", path, data.get("reason"))
                return None

            # Log remaining quota — useful when on free/small plans
            info = data.get("info") if isinstance(data, dict) else None
            if info and info.get("hitsToday") is not None:
                log.debug("API quota: %s/%s used today",
                          info.get("hitsToday"), info.get("hitsLimit"))

            return data.get("data") if isinstance(data, dict) else data
        except httpx.HTTPError as e:
            log.warning("API error on %s: %s", path, e)
            return None

    # ---------- public methods ----------

    async def get_live_matches(self) -> list[dict]:
        data = await self._get("currentMatches", {"offset": 0})
        items = data if isinstance(data, list) else []
        live = []
        for m in items:
            if m.get("matchStarted") and not m.get("matchEnded"):
                live.append(normalize_match_summary(m))
        return live

    async def get_match_info(self, match_id: str) -> dict:
        """Match meta + toss + score per innings."""
        info = await self._get("match_info", {"id": match_id})
        squad = await self._get("match_squad", {"id": match_id})
        return normalize_match_info(info or {}, squad)

    async def get_live(self, match_id: str) -> dict:
        """Live state — assembled from match_info + match_scorecard."""
        info = await self._get("match_info", {"id": match_id})
        card = await self._get("match_scorecard", {"id": match_id})
        return normalize_live(info or {}, card or {})

    async def get_scorecard(self, match_id: str) -> dict:
        data = await self._get("match_scorecard", {"id": match_id})
        return normalize_scorecard(data) if data else {}

    async def get_commentary(self, match_id: str, limit: int = 10) -> list[dict]:
        """Ball-by-ball — requires paid plan. Returns [] on free tier."""
        data = await self._get("match_bbb", {"id": match_id})
        items = []
        if isinstance(data, dict):
            items = data.get("bbb") or data.get("balls") or []
        elif isinstance(data, list):
            items = data
        return [normalize_ball(b) for b in items[:limit]]


# =========================================================================
# Normalizers — flatten CricketData.org's payload into the SAME internal
# schema the detector expects. Detector code does NOT change.
# =========================================================================

def _safe(d: Any, *keys, default=None):
    for k in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(k)
        if d is None:
            return default
    return d if d is not None else default


def _parse_score_str(s: str) -> tuple[int, int, float]:
    """Parse '186-4 (20.0 ov)' or '186/4 (20)' → (runs, wickets, overs)."""
    if not s:
        return 0, 0, 0.0
    m = re.search(r"(\d+)[/-](\d+)\s*\((\d+(?:\.\d+)?)", s)
    if m:
        return int(m.group(1)), int(m.group(2)), float(m.group(3))
    m2 = re.search(r"(\d+)[/-](\d+)", s)
    if m2:
        return int(m2.group(1)), int(m2.group(2)), 0.0
    return 0, 0, 0.0


def normalize_match_summary(m: dict) -> dict:
    teams = m.get("teams") or []
    return {
        "match_id": str(m.get("id", "")),
        "title": m.get("name", ""),
        "short_title": m.get("name", ""),
        "format": (m.get("matchType") or "").upper(),  # "t20" → "T20"
        "status": m.get("status", ""),
        "team_a": teams[0] if len(teams) > 0 else "",
        "team_b": teams[1] if len(teams) > 1 else "",
    }


def normalize_match_info(info: dict, squad: Any) -> dict:
    """Build match meta. Includes XI from squad endpoint if available."""
    if not info:
        return {}
    teams = info.get("teams") or []
    team_info = info.get("teamInfo") or []

    toss_winner = info.get("tossWinner") or ""
    toss_choice = info.get("tossChoice") or ""
    has_toss = bool(toss_winner)

    # Pull XI from squad (separate endpoint result)
    squad_list = squad if isinstance(squad, list) else []
    xi_a, xi_b = [], []
    if len(squad_list) > 0:
        xi_a = [p.get("name", "") for p in (squad_list[0].get("players") or [])]
    if len(squad_list) > 1:
        xi_b = [p.get("name", "") for p in (squad_list[1].get("players") or [])]

    def build_team(idx: int, xi: list) -> dict:
        ti = team_info[idx] if idx < len(team_info) else {}
        name = ti.get("name") or (teams[idx] if idx < len(teams) else "")
        return {
            "id": str(ti.get("shortname") or name),
            "name": name,
            "short": ti.get("shortname", ""),
            "playing_xi": xi,
        }

    return {
        "match_id": str(info.get("id", "")),
        "title": info.get("name", ""),
        "format": (info.get("matchType") or "").upper(),
        "status": info.get("status", ""),
        "result": info.get("status", "") if info.get("matchEnded") else "",
        "match_ended": bool(info.get("matchEnded")),
        "match_started": bool(info.get("matchStarted")),
        "toss": {
            "winner_id": "",
            "winner_name": toss_winner,
            "decision": toss_choice,
        } if has_toss else None,
        "team_a": build_team(0, xi_a),
        "team_b": build_team(1, xi_b),
    }


def normalize_live(info: dict, card: dict) -> dict:
    """Combine match_info + match_scorecard into the 'live' schema."""
    if not info and not card:
        return {}

    score_blocks = (info or {}).get("score") or []
    inn_num = len(score_blocks) if score_blocks else 1
    current = score_blocks[-1] if score_blocks else {}
    runs = int(current.get("r") or 0)
    wickets = int(current.get("w") or 0)
    overs = float(current.get("o") or 0)
    run_rate = round(runs / overs, 2) if overs else 0.0

    # Required rate (innings 2+)
    required_rate = 0.0
    target = 0
    if inn_num >= 2 and len(score_blocks) >= 2:
        target = int(score_blocks[0].get("r", 0) or 0) + 1
        fmt = (info.get("matchType") or "").lower()
        max_overs = 20.0 if fmt == "t20" else (50.0 if fmt == "odi" else 90.0)
        remaining = max(0.0, max_overs - overs)
        if remaining > 0 and target > runs:
            required_rate = round((target - runs) / remaining, 2)

    # Match scorecard inning aligned with current
    scorecard_innings = (card or {}).get("scorecard") or []
    cur_card = (scorecard_innings[inn_num - 1]
                if 0 < inn_num <= len(scorecard_innings) else {})

    # Currently-batting players (no dismissal, or dismissal == "not out")
    batsmen = []
    for b in (cur_card.get("batting") or []):
        out_str = (b.get("dismissal") or "").strip().lower()
        is_out = bool(out_str) and out_str != "not out"
        if not is_out:
            batsman_obj = b.get("batsman") if isinstance(b.get("batsman"), dict) else {}
            batsmen.append({
                "id": str(batsman_obj.get("id") or b.get("name") or ""),
                "name": batsman_obj.get("name") or b.get("name") or "",
                "runs": int(b.get("r") or 0),
                "balls": int(b.get("b") or 0),
                "fours": int(b.get("4s") or 0),
                "sixes": int(b.get("6s") or 0),
                "on_strike": False,
            })

    # All bowlers from this innings (state-diff in detector picks up wicket changes)
    bowlers = []
    for bw in (cur_card.get("bowling") or []):
        bowler_obj = bw.get("bowler") if isinstance(bw.get("bowler"), dict) else {}
        bowlers.append({
            "id": str(bowler_obj.get("id") or bw.get("name") or ""),
            "name": bowler_obj.get("name") or bw.get("name") or "",
            "overs": float(bw.get("o") or 0),
            "runs_conceded": int(bw.get("r") or 0),
            "wickets": int(bw.get("w") or 0),
            "maidens": int(bw.get("m") or 0),
        })

    # Determine batting/bowling teams from inning label match
    teams = (info or {}).get("teams") or []
    inning_label = current.get("inning") or ""
    team_batting = ""
    team_bowling = ""
    for t in teams:
        if t and t in inning_label:
            team_batting = t
        elif t:
            team_bowling = t
    if not team_batting and teams:
        team_batting = teams[(inn_num - 1) % len(teams)]
        team_bowling = teams[inn_num % len(teams)]

    return {
        "team_batting": team_batting,
        "team_bowling": team_bowling,
        "innings_number": inn_num,
        "score": runs,
        "wickets": wickets,
        "overs": overs,
        "run_rate": run_rate,
        "required_rate": required_rate,
        "target": target,
        "batsmen": batsmen,
        "bowlers": bowlers,
        # CricketData.org doesn't expose partnerships → won't fire
        "partnership": {"runs": 0, "balls": 0},
        # No last-ball object → wicket detection happens via state-diff in detector
        "last_ball": {},
    }


def normalize_ball(b: dict) -> dict:
    """Ball-by-ball entry — paid plans only."""
    if not b:
        return {}
    bowler = b.get("bowler")
    batsman = b.get("batsman")
    return {
        "ball_id": str(b.get("id") or b.get("ball") or ""),
        "over": float(b.get("over") or 0),
        "ball_number": b.get("ball", ""),
        "runs": int(b.get("runs") or 0),
        "is_wicket": bool(b.get("wicket") or b.get("isWicket")),
        "is_legal": not bool(b.get("wide")) and not bool(b.get("noball")),
        "bowler_id": str(bowler.get("id", "") if isinstance(bowler, dict) else ""),
        "bowler_name": (bowler.get("name", "") if isinstance(bowler, dict) else (bowler or "")),
        "batsman_id": str(batsman.get("id", "") if isinstance(batsman, dict) else ""),
        "batsman_name": (batsman.get("name", "") if isinstance(batsman, dict) else (batsman or "")),
        "wicket_type": b.get("dismissal", ""),
        "fielder_name": b.get("fielder", ""),
        "commentary": b.get("comment", ""),
    }


def normalize_scorecard(d: dict) -> dict:
    sc = d.get("scorecard") or []
    innings = []
    for i, inn in enumerate(sc):
        batting = inn.get("batting") or []
        bowling = inn.get("bowling") or []
        runs_total = sum(int(b.get("r", 0) or 0) for b in batting)
        wickets_total = sum(
            1 for b in batting
            if (b.get("dismissal") or "").strip()
            and (b.get("dismissal") or "").lower() != "not out"
        )
        innings.append({
            "number": i + 1,
            "team_name": inn.get("inning", ""),
            "runs": runs_total,
            "wickets": wickets_total,
            "overs": 0.0,
            "scores_full": f"{runs_total}/{wickets_total}",
            "batting": [
                {
                    "name": (b.get("batsman", {}).get("name", "")
                             if isinstance(b.get("batsman"), dict) else b.get("name", "")),
                    "runs": int(b.get("r") or 0),
                    "balls": int(b.get("b") or 0),
                    "fours": int(b.get("4s") or 0),
                    "sixes": int(b.get("6s") or 0),
                    "how_out": b.get("dismissal", ""),
                }
                for b in batting
            ],
            "bowling": [
                {
                    "name": (bw.get("bowler", {}).get("name", "")
                             if isinstance(bw.get("bowler"), dict) else bw.get("name", "")),
                    "overs": float(bw.get("o") or 0),
                    "maidens": int(bw.get("m") or 0),
                    "runs_conceded": int(bw.get("r") or 0),
                    "wickets": int(bw.get("w") or 0),
                }
                for bw in bowling
            ],
        })
    return {"innings": innings}