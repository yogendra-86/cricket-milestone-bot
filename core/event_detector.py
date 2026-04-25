"""Event detector. Compares previous match state with new API data and
produces Event objects for each detected milestone.

Each Event has:
  - type: str (one of EVENT_TYPES)
  - key:  str (stable dedup key for `sent_events` table)
  - data: dict (passed to the formatter)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)


EVENT_TYPES = {
    "TOSS", "PLAYING_XI", "WICKET", "SCORE_UPDATE", "BIG_OVER",
    "FIFTY", "HUNDRED", "BOWLER_3W", "BOWLER_FULL_SPELL",
    "INNINGS_1_CARD", "INNINGS_2_TARGET", "MATCH_RESULT",
    "PARTNERSHIP_50", "PARTNERSHIP_100", "HAT_TRICK",
}


@dataclass
class Event:
    type: str
    key: str
    data: dict = field(default_factory=dict)


# Over checkpoints per format (in whole overs)
SCORE_CHECKPOINTS = {
    "T20": [6, 16, 20],
    "T20I": [6, 16, 20],
    "ODI": [10, 25, 40, 50],
}


def _pair_hash(a_id: str, b_id: str) -> str:
    return "_".join(sorted([str(a_id), str(b_id)]))


def _crossed(prev: float, new: float, threshold: float) -> bool:
    """True if we crossed the threshold between prev and new (strictly)."""
    return prev < threshold <= new


class EventDetector:
    """Stateless-ish detector. All persistent state comes in via `prev_state`."""

    def detect_all(
        self,
        match_id: str,
        match_info: dict,
        live: dict,
        commentary: list[dict],
        scorecard: dict,
        prev_state: dict,
        last_xi_a: list[str] | None,
        last_xi_b: list[str] | None,
    ) -> list[Event]:
        events: list[Event] = []

        # 1. Toss
        events += self._detect_toss(match_id, match_info, prev_state)

        # 2. Playing XI
        events += self._detect_xi(match_id, match_info, prev_state,
                                  last_xi_a, last_xi_b)

        if not live:
            return events  # match hasn't started; rest are in-play

        # 3. Wicket
        events += self._detect_wicket(match_id, live, prev_state)

        # 4. Score updates at overs 6/16/20 (T20) etc.
        events += self._detect_score_updates(match_id, match_info, live, prev_state)

        # 5. Big over (>15 runs)
        events += self._detect_big_over(match_id, live, prev_state)

        # 6. Batsman 50/100
        events += self._detect_batting_milestones(match_id, live, prev_state)

        # 7. Bowler 3+ wickets
        events += self._detect_bowler_wickets(match_id, live, prev_state)

        # 8. Bowler full spell (T20 only)
        events += self._detect_full_spell(match_id, match_info, live, prev_state)

        # 12. Partnership 50/100
        events += self._detect_partnership(match_id, live, prev_state)

        # 13. Hat-trick
        events += self._detect_hat_trick(match_id, commentary, prev_state)

        # 9 / 10. Innings transitions
        events += self._detect_innings_transitions(
            match_id, match_info, live, scorecard, prev_state
        )

        # 11. Match result
        events += self._detect_match_result(match_id, match_info, prev_state)

        return events

    # ----------- individual detectors -----------

    def _detect_toss(self, match_id, info, prev) -> list[Event]:
        toss = info.get("toss")
        if not toss or not toss.get("winner_name"):
            return []
        if prev.get("toss_fired"):
            return []
        return [Event(
            type="TOSS",
            key=f"{match_id}:toss",
            data={
                "winner": toss["winner_name"],
                "decision": toss["decision"],
                "team_a": info.get("team_a", {}).get("name", ""),
                "team_b": info.get("team_b", {}).get("name", ""),
            },
        )]

    def _detect_xi(self, match_id, info, prev, last_xi_a, last_xi_b) -> list[Event]:
        if prev.get("xi_fired"):
            return []
        team_a = info.get("team_a", {})
        team_b = info.get("team_b", {})
        xi_a = team_a.get("playing_xi") or []
        xi_b = team_b.get("playing_xi") or []
        if len(xi_a) < 11 or len(xi_b) < 11:
            return []  # not announced yet

        def diff(last, current):
            if not last:
                return None
            return {
                "in": [p for p in current if p not in last],
                "out": [p for p in last if p not in current],
            }

        return [Event(
            type="PLAYING_XI",
            key=f"{match_id}:xi",
            data={
                "team_a_name": team_a.get("name", ""),
                "team_a_id": team_a.get("id", ""),
                "team_a_xi": xi_a,
                "team_a_changes": diff(last_xi_a, xi_a),
                "team_b_name": team_b.get("name", ""),
                "team_b_id": team_b.get("id", ""),
                "team_b_xi": xi_b,
                "team_b_changes": diff(last_xi_b, xi_b),
            },
        )]

    def _detect_wicket(self, match_id, live, prev) -> list[Event]:
        lb = live.get("last_ball") or {}
        if not lb.get("is_wicket"):
            return []
        ball_id = lb.get("ball_id", "")
        if not ball_id:
            return []

        # Find the dismissed batsman in the batsmen list (pre-dismissal snapshot)
        # The live feed usually still shows them. Fallback to last_ball fields.
        dismissed = None
        for b in live.get("batsmen") or []:
            if b["id"] == lb.get("batsman_id"):
                dismissed = b
                break

        runs = dismissed["runs"] if dismissed else 0
        balls = dismissed["balls"] if dismissed else 0
        fours = dismissed["fours"] if dismissed else 0
        sixes = dismissed["sixes"] if dismissed else 0
        sr = round((runs / balls) * 100, 2) if balls else 0.0

        part = prev.get("partnership", {}) or live.get("partnership", {})

        return [Event(
            type="WICKET",
            key=f"{match_id}:wicket:{ball_id}",
            data={
                "batsman": lb.get("batsman_name", "") or (dismissed["name"] if dismissed else ""),
                "runs": runs, "balls": balls,
                "fours": fours, "sixes": sixes, "strike_rate": sr,
                "wicket_type": lb.get("wicket_type", ""),
                "bowler": lb.get("bowler_name", ""),
                "fielder": lb.get("fielder_name", ""),
                "team_score": live.get("score", 0),
                "team_wickets": live.get("wickets", 0),
                "overs": live.get("overs", 0),
                "partnership_runs": part.get("runs", 0),
                "partnership_balls": part.get("balls", 0),
            },
        )]

    def _detect_score_updates(self, match_id, info, live, prev) -> list[Event]:
        fmt = (info.get("format") or "T20").upper()
        checkpoints = SCORE_CHECKPOINTS.get(fmt, SCORE_CHECKPOINTS["T20"])
        inn = live.get("innings_number", 1)
        overs = live.get("overs", 0)
        prev_overs = (prev.get("innings", {}).get(str(inn), {})
                      .get("overs", 0))

        out = []
        for cp in checkpoints:
            if _crossed(prev_overs, overs, cp):
                out.append(Event(
                    type="SCORE_UPDATE",
                    key=f"{match_id}:inn{inn}:score@{cp}",
                    data={
                        "checkpoint_over": cp,
                        "score": live.get("score", 0),
                        "wickets": live.get("wickets", 0),
                        "overs": overs,
                        "run_rate": live.get("run_rate", 0),
                        "team_batting": live.get("team_batting", ""),
                        "innings": inn,
                    },
                ))
        return out

    def _detect_big_over(self, match_id, live, prev) -> list[Event]:
        # Track overs as they complete. We detect when a whole over has passed.
        inn = live.get("innings_number", 1)
        overs = live.get("overs", 0)
        score = live.get("score", 0)

        inn_state = prev.get("innings", {}).get(str(inn), {})
        # Don't fire on first poll — we have no baseline to compute runs-in-over.
        if not inn_state:
            return []
        prev_overs = inn_state.get("overs", 0)
        prev_score = inn_state.get("score", 0)

        # Completed over count
        prev_complete = int(prev_overs)
        new_complete = int(overs)

        # Also handle .0 boundary vs .5 leftover
        out = []
        # If the completed-over count went up, compute runs in the over(s) just completed.
        # Simple case: one over completed between polls.
        if new_complete > prev_complete and prev_score is not None:
            # Runs scored in the completed over = score_at_over_end - score_at_over_start
            # We don't have score_at_over_start exactly, so approximate with prev_score
            # if prev_overs was right at a boundary. Otherwise use over-tracking state.
            runs_in_over = inn_state.get("runs_this_over", 0) + (score - prev_score)
            over_just_ended = new_complete
            if runs_in_over > 15:
                out.append(Event(
                    type="BIG_OVER",
                    key=f"{match_id}:inn{inn}:bigover:{over_just_ended}",
                    data={
                        "over": over_just_ended,
                        "runs_in_over": runs_in_over,
                        "score": score,
                        "wickets": live.get("wickets", 0),
                        "team_batting": live.get("team_batting", ""),
                        "innings": inn,
                    },
                ))
        return out

    def _detect_batting_milestones(self, match_id, live, prev) -> list[Event]:
        out = []
        prev_batsmen = {b["id"]: b for b in prev.get("batsmen", [])}
        for b in live.get("batsmen", []):
            pid = b["id"]
            pb = prev_batsmen.get(pid, {})
            prev_runs = pb.get("runs", 0)
            new_runs = b["runs"]
            for milestone in (50, 100):
                if _crossed(prev_runs, new_runs, milestone):
                    out.append(Event(
                        type="FIFTY" if milestone == 50 else "HUNDRED",
                        key=f"{match_id}:milestone:{pid}:{milestone}",
                        data={
                            "batsman": b["name"],
                            "runs": new_runs, "balls": b["balls"],
                            "fours": b["fours"], "sixes": b["sixes"],
                            "milestone": milestone,
                            "team": live.get("team_batting", ""),
                            "score": live.get("score", 0),
                            "wickets": live.get("wickets", 0),
                            "overs": live.get("overs", 0),
                        },
                    ))
        return out

    def _detect_bowler_wickets(self, match_id, live, prev) -> list[Event]:
        out = []
        prev_bowlers = {b["id"]: b for b in prev.get("bowlers", [])}
        for bw in live.get("bowlers", []):
            pid = bw["id"]
            pb = prev_bowlers.get(pid, {})
            prev_w = pb.get("wickets", 0)
            new_w = bw["wickets"]
            for threshold in (3, 4, 5):
                if _crossed(prev_w, new_w, threshold):
                    out.append(Event(
                        type="BOWLER_3W",
                        key=f"{match_id}:bowler:{pid}:w{threshold}",
                        data={
                            "bowler": bw["name"],
                            "wickets": new_w,
                            "overs": bw["overs"],
                            "runs_conceded": bw["runs_conceded"],
                            "threshold": threshold,
                            "team": live.get("team_bowling", ""),
                        },
                    ))
        return out

    def _detect_full_spell(self, match_id, info, live, prev) -> list[Event]:
        fmt = (info.get("format") or "").upper()
        if fmt not in ("T20", "T20I"):
            return []
        out = []
        prev_bowlers = {b["id"]: b for b in prev.get("bowlers", [])}
        for bw in live.get("bowlers", []):
            pid = bw["id"]
            prev_overs = prev_bowlers.get(pid, {}).get("overs", 0)
            if prev_overs < 4.0 <= bw["overs"]:
                out.append(Event(
                    type="BOWLER_FULL_SPELL",
                    key=f"{match_id}:bowler:{pid}:full",
                    data={
                        "bowler": bw["name"],
                        "overs": bw["overs"],
                        "runs_conceded": bw["runs_conceded"],
                        "wickets": bw["wickets"],
                        "maidens": bw["maidens"],
                        "economy": round(bw["runs_conceded"] / 4.0, 2),
                    },
                ))
        return out

    def _detect_partnership(self, match_id, live, prev) -> list[Event]:
        part = live.get("partnership") or {}
        runs = part.get("runs", 0)
        balls = part.get("balls", 0)
        prev_runs = prev.get("partnership", {}).get("runs", 0)

        batsmen = live.get("batsmen") or []
        if len(batsmen) < 2:
            return []

        pair = _pair_hash(batsmen[0]["id"], batsmen[1]["id"])
        out = []
        for milestone, tag in ((50, "PARTNERSHIP_50"), (100, "PARTNERSHIP_100")):
            if _crossed(prev_runs, runs, milestone):
                out.append(Event(
                    type=tag,
                    key=f"{match_id}:partnership:{pair}:{milestone}",
                    data={
                        "batsman_a": batsmen[0]["name"],
                        "batsman_b": batsmen[1]["name"],
                        "runs": runs, "balls": balls,
                        "milestone": milestone,
                        "team": live.get("team_batting", ""),
                        "score": live.get("score", 0),
                        "wickets": live.get("wickets", 0),
                        "overs": live.get("overs", 0),
                    },
                ))
        return out

    def _detect_hat_trick(self, match_id, commentary, prev) -> list[Event]:
        """Hat-trick: 3 wickets in 3 consecutive *legal* balls by the same bowler.
        Wides/no-balls between wicket balls do NOT reset the streak."""
        if not commentary or len(commentary) < 3:
            return []
        # commentary is ordered newest-first in most Entity Sport responses.
        # Build a reverse-chronological list of legal deliveries only.
        legal_balls = [b for b in commentary if b.get("is_legal")]
        if len(legal_balls) < 3:
            return []

        # Check the 3 most recent legal balls (newest-first order)
        last_three = legal_balls[:3]
        if not all(b.get("is_wicket") for b in last_three):
            return []
        bowlers = {b.get("bowler_id") for b in last_three}
        if len(bowlers) != 1:
            return []

        # Dedup on the ball_id of the 3rd (most recent) wicket
        last_ball_id = last_three[0].get("ball_id", "")
        bowler_id = last_three[0].get("bowler_id", "")
        if not last_ball_id:
            return []

        # wickets list in batting order of occurrence (oldest first)
        wickets_in_order = list(reversed(last_three))
        return [Event(
            type="HAT_TRICK",
            key=f"{match_id}:hattrick:{bowler_id}:{last_ball_id}",
            data={
                "bowler": last_three[0].get("bowler_name", ""),
                "wickets": [
                    {
                        "batsman": w.get("batsman_name", ""),
                        "how_out": w.get("wicket_type", ""),
                    }
                    for w in wickets_in_order
                ],
            },
        )]

    def _detect_innings_transitions(self, match_id, info, live, scorecard, prev) -> list[Event]:
        out = []
        inn = live.get("innings_number", 1)
        prev_inn = prev.get("last_innings_number", 1)

        if inn == 2 and prev_inn == 1:
            # First innings just ended → build scorecard alert
            inn1 = next((i for i in scorecard.get("innings", []) if i["number"] == 1), None)
            if inn1:
                top_bat = max(inn1["batting"], key=lambda b: b["runs"], default=None)
                top_bowl = max(inn1["bowling"], key=lambda b: b["wickets"], default=None)
                out.append(Event(
                    type="INNINGS_1_CARD",
                    key=f"{match_id}:inn1:card",
                    data={
                        "team": inn1["team_name"],
                        "runs": inn1["runs"],
                        "wickets": inn1["wickets"],
                        "overs": inn1["overs"],
                        "scores_full": inn1["scores_full"],
                        "top_batsman": top_bat,
                        "top_bowler": top_bowl,
                    },
                ))

            # 2nd innings target alert
            target = live.get("target", 0)
            if target:
                out.append(Event(
                    type="INNINGS_2_TARGET",
                    key=f"{match_id}:inn2:target",
                    data={
                        "target": target,
                        "team_batting": live.get("team_batting", ""),
                        "required_rate": live.get("required_rate", 0),
                    },
                ))
        return out

    def _detect_match_result(self, match_id, info, prev) -> list[Event]:
        status = (info.get("status") or "").lower()
        if "complet" not in status and "result" not in status:
            return []
        if prev.get("result_fired"):
            return []
        result = info.get("result", "")
        if not result:
            return []
        return [Event(
            type="MATCH_RESULT",
            key=f"{match_id}:result",
            data={
                "result": result,
                "team_a": info.get("team_a", {}).get("name", ""),
                "team_b": info.get("team_b", {}).get("name", ""),
            },
        )]


def build_new_state(prev: dict, live: dict, match_info: dict,
                    fired_events: list[Event]) -> dict:
    """Build the new state snapshot to persist for next poll."""
    inn = live.get("innings_number", prev.get("last_innings_number", 1))
    overs = live.get("overs", 0)
    score = live.get("score", 0)

    # Track per-over accumulator (best-effort; used by BIG_OVER detection)
    prev_innings_state = prev.get("innings", {}).get(str(inn), {})
    prev_overs = prev_innings_state.get("overs", 0)
    prev_score = prev_innings_state.get("score", 0)

    # If we rolled past an integer over boundary, reset runs_this_over.
    if int(prev_overs) < int(overs):
        runs_this_over = 0
    else:
        runs_this_over = prev_innings_state.get("runs_this_over", 0) + (score - prev_score)

    new_innings_state = dict(prev.get("innings", {}))
    new_innings_state[str(inn)] = {
        "overs": overs,
        "score": score,
        "runs_this_over": runs_this_over,
    }

    fired_types = {e.type for e in fired_events}

    return {
        "toss_fired": prev.get("toss_fired") or "TOSS" in fired_types,
        "xi_fired": prev.get("xi_fired") or "PLAYING_XI" in fired_types,
        "result_fired": prev.get("result_fired") or "MATCH_RESULT" in fired_types,
        "last_innings_number": inn,
        "innings": new_innings_state,
        "batsmen": live.get("batsmen", []),
        "bowlers": live.get("bowlers", []),
        "partnership": live.get("partnership", {}),
    }
