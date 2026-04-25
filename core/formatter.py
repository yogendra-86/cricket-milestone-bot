"""Formats Event objects into human-friendly messages.

Telegram supports Markdown/HTML; WhatsApp via Twilio is plain text with
*bold*, _italic_, ~strikethrough~, ```code```. We emit a neutral text+emoji
format that reads well on both.
"""
from event_detector import Event


def format_event(ev: Event) -> str:
    fn = _FORMATTERS.get(ev.type)
    if not fn:
        return f"⚡ {ev.type}: {ev.data}"
    return fn(ev.data).strip()


# ---------- individual formatters ----------

def _toss(d: dict) -> str:
    return (
        f"🪙 *TOSS*\n"
        f"{d['winner']} won the toss and chose to {d['decision']}.\n"
        f"{d.get('team_a','')} vs {d.get('team_b','')}"
    )


def _xi(d: dict) -> str:
    def fmt_team(name, xi, changes):
        out = [f"*{name}* Playing XI"]
        out.append(", ".join(xi))
        if changes:
            ins = ", ".join(changes["in"]) or "—"
            outs = ", ".join(changes["out"]) or "—"
            out.append(f"↩️ IN: {ins} | OUT: {outs}")
        else:
            out.append("_(first match of series — no change data)_")
        return "\n".join(out)

    return (
        "📋 *PLAYING XI*\n\n"
        + fmt_team(d["team_a_name"], d["team_a_xi"], d["team_a_changes"])
        + "\n\n"
        + fmt_team(d["team_b_name"], d["team_b_xi"], d["team_b_changes"])
    )


def _wicket(d: dict) -> str:
    # Build dismissal line: "Kohli c Maxwell b Zampa"
    wt = (d.get("wicket_type") or "").lower()
    batsman = d["batsman"]
    bowler = d.get("bowler") or ""
    fielder = d.get("fielder") or ""

    if wt == "caught" and fielder:
        dismissal = f"{batsman} c {fielder} b {bowler}"
    elif wt == "bowled":
        dismissal = f"{batsman} b {bowler}"
    elif wt == "lbw":
        dismissal = f"{batsman} lbw b {bowler}"
    elif wt == "run out":
        dismissal = f"{batsman} run out ({fielder})" if fielder else f"{batsman} run out"
    elif wt == "stumped":
        dismissal = f"{batsman} st {fielder} b {bowler}"
    else:
        dismissal = f"{batsman} — {wt or 'out'} b {bowler}" if bowler else batsman

    lines = [
        "🎯 *WICKET!*",
        dismissal,
        f"{d['runs']} ({d['balls']}) — {d['fours']}×4, {d['sixes']}×6  |  SR {d['strike_rate']}",
        f"Score: {d['team_score']}/{d['team_wickets']} ({d['overs']} ov)",
    ]
    if d.get("partnership_runs"):
        lines.append(f"Partnership broken: {d['partnership_runs']} ({d['partnership_balls']})")
    return "\n".join(lines)


def _score_update(d: dict) -> str:
    return (
        f"📊 *SCORE UPDATE — End of over {d['checkpoint_over']}*\n"
        f"{d['team_batting']}: {d['score']}/{d['wickets']} ({d['overs']} ov)\n"
        f"Run rate: {d['run_rate']}"
    )


def _big_over(d: dict) -> str:
    return (
        f"💥 *BIG OVER — Over {d['over']}: {d['runs_in_over']} runs!*\n"
        f"{d['team_batting']}: {d['score']}/{d['wickets']}"
    )


def _fifty(d: dict) -> str:
    return (
        f"🏆 *FIFTY!* {d['batsman']}\n"
        f"50 off {d['balls']} balls ({d['fours']}×4, {d['sixes']}×6)\n"
        f"{d['team']}: {d['score']}/{d['wickets']} ({d['overs']} ov)"
    )


def _hundred(d: dict) -> str:
    return (
        f"💯 *CENTURY!* {d['batsman']}\n"
        f"100 off {d['balls']} balls ({d['fours']}×4, {d['sixes']}×6)\n"
        f"{d['team']}: {d['score']}/{d['wickets']} ({d['overs']} ov)"
    )


def _bowler_3w(d: dict) -> str:
    return (
        f"🎳 *{d['bowler']} — {d['wickets']} WICKETS!*\n"
        f"Figures: {d['overs']}-?-{d['runs_conceded']}-{d['wickets']}"
    )


def _full_spell(d: dict) -> str:
    return (
        f"🏁 *Full Spell: {d['bowler']}*\n"
        f"{d['overs']}-{d['maidens']}-{d['runs_conceded']}-{d['wickets']}  "
        f"(Econ {d['economy']})"
    )


def _inn1_card(d: dict) -> str:
    score_line = d["scores_full"] or f"{d['runs']}/{d['wickets']} ({d['overs']} ov)"
    lines = [
        "📊 *END OF INNINGS 1*",
        f"{d['team']}: {score_line}",
    ]
    tb = d.get("top_batsman")
    if tb:
        lines.append(
            f"Top scorer: {tb['name']} {tb['runs']}({tb['balls']}) "
            f"[{tb['fours']}×4, {tb['sixes']}×6]"
        )
    bb = d.get("top_bowler")
    if bb and bb["wickets"] > 0:
        lines.append(
            f"Best bowler: {bb['name']} {bb['wickets']}/{bb['runs_conceded']} "
            f"({bb['overs']} ov)"
        )
    return "\n".join(lines)


def _inn2_target(d: dict) -> str:
    rrr = f"@ {d['required_rate']:.2f} RPO" if d.get("required_rate") else ""
    return (
        f"🎯 *TARGET: {d['target']}*\n"
        f"{d['team_batting']} need {d['target']} to win {rrr}"
    ).strip()


def _match_result(d: dict) -> str:
    return f"🏆 *MATCH RESULT*\n{d['result']}"


def _partnership(d: dict) -> str:
    return (
        f"🤝 *{d['milestone']}-RUN STAND*\n"
        f"{d['batsman_a']} & {d['batsman_b']}: {d['runs']} off {d['balls']}\n"
        f"{d['team']}: {d['score']}/{d['wickets']} ({d['overs']} ov)"
    )


def _hat_trick(d: dict) -> str:
    wk_lines = "\n".join(
        f"{i+1}. {w['batsman']} ({w['how_out']})"
        for i, w in enumerate(d["wickets"])
    )
    return (
        f"🎩 *HAT-TRICK!* 🎩\n"
        f"{d['bowler']} takes 3 wickets in 3 balls!\n\n"
        f"{wk_lines}"
    )


_FORMATTERS = {
    "TOSS": _toss,
    "PLAYING_XI": _xi,
    "WICKET": _wicket,
    "SCORE_UPDATE": _score_update,
    "BIG_OVER": _big_over,
    "FIFTY": _fifty,
    "HUNDRED": _hundred,
    "BOWLER_3W": _bowler_3w,
    "BOWLER_FULL_SPELL": _full_spell,
    "INNINGS_1_CARD": _inn1_card,
    "INNINGS_2_TARGET": _inn2_target,
    "MATCH_RESULT": _match_result,
    "PARTNERSHIP_50": _partnership,
    "PARTNERSHIP_100": _partnership,
    "HAT_TRICK": _hat_trick,
}
