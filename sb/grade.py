"""Grades past picks against ESPN final scores and computes the results ledger."""
import datetime as dt
from zoneinfo import ZoneInfo

from . import feeds
from .model import sim

ET = ZoneInfo("America/New_York")


def _finals(path, day, cache):
    key = (path, day)
    if key not in cache:
        try:
            cache[key] = feeds.espn_scoreboard(path, day)
        except Exception:
            cache[key] = None
    return cache[key]


def _sides(comp):
    rows = []
    for x in comp["competitors"]:
        name = (x.get("team") or x.get("athlete") or {}).get("displayName", "")
        rows.append((name, float(x.get("score") or 0) if str(x.get("score", "")).replace(".", "").isdigit() else None, x.get("winner")))
    return rows


def grade_pick(p, cfg, cache):
    """'W', 'L', 'P' (push/void) or None if not final yet."""
    path = cfg["sports"][p["sport"]]["espn"]
    start = dt.datetime.fromisoformat(p["commence"].replace("Z", "+00:00")).astimezone(ET).date()
    best, best_s = None, 1.0
    for day in (start, start + dt.timedelta(days=1), start - dt.timedelta(days=1)):
        for ev in _finals(path, day.strftime("%Y%m%d"), cache) or []:
            for comp in ev.get("competitions", []):
                sides = _sides(comp)
                if len(sides) != 2:
                    continue
                a, b = sides[0][0], sides[1][0]
                s = max(sim(a, p["home"]) + sim(b, p["away"]), sim(a, p["away"]) + sim(b, p["home"]))
                if s > best_s:
                    best, best_s = (comp, sides), s
        if best:
            break
    if not best:
        return None
    comp, sides = best
    p["espn_id"] = comp.get("id")
    st = comp["status"]["type"]
    name = st.get("name", "").lower()
    if "cancel" in name or "postpon" in name:
        return "P"
    if st.get("state") != "post":
        return None
    if p["market"] == "totals":
        tot = sides[0][1] + sides[1][1]
        diff = tot - p["point"] if p["team"] == "Over" else p["point"] - tot
        return "W" if diff > 0 else "L" if diff < 0 else "P"
    if p["market"] == "totals_corners":
        try:
            teams = feeds.espn_summary(path, comp["id"])["boxscore"]["teams"]
            tot = sum(float(next(x.get("displayValue") or 0 for x in t["statistics"] if x["name"] == "wonCorners"))
                      for t in teams)
        except Exception:
            return None
        diff = tot - p["point"] if p["team"] == "Over" else p["point"] - tot
        return "W" if diff > 0 else "L" if diff < 0 else "P"
    if p["market"] == "team_totals":
        mine = max(sides, key=lambda x: sim(x[0], p["team"]))
        return "W" if mine[1] > p["point"] else "L"
    if p["market"] == "btts":
        both = sides[0][1] > 0 and sides[1][1] > 0
        return "W" if both == (p["team"] == "Yes") else "L"
    if p["market"] == "player_goal_scorer_anytime":
        return _grade_goalscorer(p, path, comp["id"])
    if p["market"] in ("fight_distance", "win_inside_distance", "win_by_decision"):
        return _grade_fight(p, comp, sides)
    if p["market"].startswith("player_") and p["sport"].startswith("soccer"):
        return _grade_soccer_stat(p, path, comp["id"])
    if p["market"].startswith("player_"):
        return _grade_prop(p, path, comp["id"])
    if p["team"] == "Draw":
        return "W" if sides[0][1] is not None and sides[0][1] == sides[1][1] else "L"
    mine = max(sides, key=lambda x: sim(x[0], p["team"]))
    other = sides[1] if mine is sides[0] else sides[0]
    if p["market"] == "double_chance":
        return "W" if mine[1] >= other[1] else "L"
    if p["market"] == "spreads":
        diff = mine[1] + p["point"] - other[1]
        return "W" if diff > 0 else "L" if diff < 0 else "P"
    if p["sport"].startswith("mma"):
        return "W" if mine[2] else "L" if other[2] else "P"
    return "W" if mine[2] else "L"
    return None


STAT_KEYS = {
    "player_points": "points", "player_rebounds": "rebounds", "player_assists": "assists",
    "player_threes": "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
    "player_points_rebounds_assists": ("points", "rebounds", "assists"),
    "player_receptions": "receptions", "player_reception_yds": "receivingYards",
    "player_pass_yds": "passingYards", "player_pass_tds": "passingTouchdowns",
    "player_rush_yds": "rushingYards",
}


def _grade_prop(p, path, event_id):
    """Grades a player prop from the ESPN box score. A player who appears in the box score but not
    in the stat's table (a receiver with no catches) counts as 0; one who didn't play is a push."""
    key = STAT_KEYS.get(p["market"])
    if not key:
        return None
    try:
        box = feeds.espn_summary(path, event_id)["boxscore"]["players"]
    except Exception:
        return None
    seen, val = False, None
    for team in box:
        for block in team.get("statistics", []):
            keys = block.get("keys", [])
            for a in block.get("athletes", []):
                if sim(a["athlete"]["displayName"], p["player"]) < 0.6:
                    continue
                if a.get("didNotPlay") or not a.get("stats"):
                    return "P"
                seen = True
                for k in (key if isinstance(key, tuple) else (key,)):  # PRA sums three stats
                    if k in keys:
                        raw = a["stats"][keys.index(k)]
                        val = (val or 0.0) + float(str(raw).replace("/", "-").split("-")[0] or 0)
    if val is None:
        if not seen:
            return "P"
        val = 0.0
    diff = val - p["point"] if p["team"] == "Over" else p["point"] - val
    return "W" if diff > 0 else "L" if diff < 0 else "P"


SOCCER_KEYS = {"player_shots": "totalShots", "player_shots_on_target": "shotsOnTarget",
               "player_goal_or_assist": ("totalGoals", "goalAssists")}


def _grade_soccer_stat(p, path, event_id):
    """Soccer shots and shots on target from the match rosters. A player who didn't get on the pitch
    is a push (the bet is void)."""
    key = SOCCER_KEYS.get(p["market"])
    if not key:
        return None
    try:
        rosters = feeds.espn_summary(path, event_id).get("rosters", [])
    except Exception:
        return None
    for team in rosters:
        for r in team.get("roster", []):
            if sim(r.get("athlete", {}).get("displayName", ""), p["player"]) < 0.6:
                continue
            if not (r.get("starter") or r.get("subbedIn")):
                return "P"
            stats = {x["name"]: x.get("value") for x in r.get("stats", [])}
            keys = key if isinstance(key, tuple) else (key,)
            val = sum(float(stats.get(k) or 0) for k in keys)
            diff = val - p["point"] if p["team"] == "Over" else p["point"] - val
            return "W" if diff > 0 else "L" if diff < 0 else "P"
    return "P"


def _grade_goalscorer(p, path, event_id):
    """Anytime goalscorer from ESPN key events (own goals don't count). A player not in the matchday
    squad's starters or substitutes used is a push."""
    try:
        d = feeds.espn_summary(path, event_id)
    except Exception:
        return None
    for k in d.get("keyEvents", []):
        if k.get("scoringPlay") and "own goal" not in k.get("type", {}).get("text", "").lower():
            who = (k.get("participants") or [{}])[0].get("athlete", {}).get("displayName", "")
            if sim(who, p["player"]) >= 0.6:
                return "W"
    for team in d.get("rosters", []):
        for r in team.get("roster", []):
            if sim(r.get("athlete", {}).get("displayName", ""), p["player"]) >= 0.6:
                return "L" if r.get("starter") or r.get("subbedIn") else "P"
    return "P"


def _grade_fight(p, comp, sides):
    """UFC: went the distance if the fight ended at 5:00 of its last scheduled round."""
    rounds = (comp.get("format") or {}).get("regulation", {}).get("periods", 3)
    st = comp["status"]
    distance = st.get("period") == rounds and float(st.get("clock", 0)) >= 300
    if p["market"] == "fight_distance":
        return "W" if distance == (p["team"] == "Yes") else "L"
    mine = max(sides, key=lambda x: sim(x[0], p["player"]))
    if not mine[2]:
        return "L" if any(x[2] for x in sides) else "P"
    want_distance = p["market"] == "win_by_decision"
    return "W" if distance == want_distance else "L"


def closing_value(p, cfg):
    """Closing line value of a graded moneyline pick: what its price was worth at DraftKings' closing
    no-vig chance (ESPN's match odds). +0.05 = our price paid 5% more than the closing line said it was
    worth. The most reliable long-run sign of a real edge. None if ESPN has no closing odds."""
    if p["market"] != "h2h" or not p.get("odds") or not p.get("espn_id"):
        return None
    try:
        pc = (feeds.espn_summary(cfg["sports"][p["sport"]]["espn"], p["espn_id"]).get("pickcenter") or [None])[0]
    except Exception:
        return None
    if not pc:
        return None
    ml = lambda side: (pc.get(side) or {}).get("moneyLine")
    h, a, d = ml("homeTeamOdds"), ml("awayTeamOdds"), (pc.get("drawOdds") or {}).get("moneyLine")
    if not h or not a:
        return None
    inv = {k: 1 / _decimal(v) for k, v in (("h", h), ("a", a), ("d", d)) if v}
    tot = sum(inv.values())
    if p["team"] == "Draw":
        side = "d"
    else:
        side = "h" if sim(p["team"], p["home"]) >= sim(p["team"], p["away"]) else "a"
    if side not in inv:
        return None
    return round(p["odds"] * inv[side] / tot - 1, 4)


def grade_day(day, cfg, cache):
    now = dt.datetime.now(dt.timezone.utc)
    changed = False
    for p in day["picks"].values():
        if p.get("result") and p["market"] == "h2h" and "clv" not in p:
            if not p.get("espn_id"):
                grade_pick(p, cfg, cache)
            p["clv"] = closing_value(p, cfg)
            changed = True
        if p.get("result"):
            continue
        start = dt.datetime.fromisoformat(p["commence"].replace("Z", "+00:00"))
        if now - start < dt.timedelta(hours=2):
            continue
        r = grade_pick(p, cfg, cache)
        if r is None and now - start > dt.timedelta(days=4):
            r = "P"  # no result found after 4 days: void it rather than guess
        if r:
            p["result"] = r
            if p["market"] == "h2h":
                p["clv"] = closing_value(p, cfg)
            changed = True
    return changed


def _decimal(american):
    a = float(american)
    return 1 + (a / 100 if a > 0 else 100 / -a)


def warned_bets(day, cfg=None):
    """Warned picks (they broke a backtested rule): graded and tracked on their own, never in bets()."""
    tiers_cfg = (cfg or {}).get("tiers", {})
    out = []
    for pid in (day.get("tiers") or {}).get("warned") or []:
        p = day["picks"].get(pid)
        if not p or p.get("not_bet"):
            continue
        r, odds, est = p.get("result"), p.get("odds"), False
        if not odds:
            kind = "player_safe" if pid.startswith("ps:") else "player_lead"
            odds, est = round(_decimal(tiers_cfg.get(kind, {}).get("assumed_american", -110)), 4), True
        profit = None if not r else (odds - 1 if r == "W" else -1 if r == "L" else 0)
        out.append({"date": day["date"], "tier": "warned", "label": p["selection"], "sport": p["league"],
                    "odds": odds, "est": est, "result": r, "profit": profit, "clv": None, "ids": [pid]})
    return out


def bets(day, cfg=None):
    """Every 1-unit bet a day's card made, with its result and profit in units. Player picks from game
    logs carry no book price: their units are estimated at the tier's assumed price in config.json."""
    picks = day["picks"]
    tiers_cfg = (cfg or {}).get("tiers", {})
    out = []
    for tier in ("straight", "value", "props", "claude", "player_safe", "player_lead"):
        for pid in day["tiers"].get(tier) or []:
            p = picks[pid]
            if p.get("not_bet"):
                continue  # you skipped it: graded and shown, but kept out of the units
            r = p.get("result")
            odds, est = p["odds"], False
            if not odds and "assumed_american" in tiers_cfg.get(tier, {}):
                odds, est = round(_decimal(tiers_cfg[tier]["assumed_american"]), 4), True
            profit = None if not r or not odds else (odds - 1 if r == "W" else -1 if r == "L" else 0)
            out.append({"date": day["date"], "tier": tier, "label": p["selection"], "sport": p["league"],
                        "odds": odds, "est": est, "result": r, "profit": profit, "clv": p.get("clv"), "ids": [pid]})
    def leg_odds(p):
        if p["odds"]:
            return p["odds"]
        kind = "player_safe" if p["id"].startswith("ps:") else "player_lead"
        return _decimal(tiers_cfg.get(kind, {}).get("assumed_american", -110))

    slips = [(tier, day["tiers"].get(tier), "") for tier in ("safe", "banker", "hailmary", "profit", "combo_safe", "combo_value")]
    for label, st in (day.get("sports") or {}).items():
        slips += [(f"sport_{tier}", st.get(tier), label + " ") for tier in ("safe", "banker", "hailmary")]
        slips += [(tier, st.get(tier), label + " ") for tier in ("combo_safe", "combo_value")]
    for tier, par, prefix in slips:
        if not par or par.get("dropped"):
            continue
        legs = [picks[i] for i in par["legs"]]
        res = [l.get("result") for l in legs]
        if "L" in res:
            r, profit = "L", -1
        elif None in res:
            r, profit = None, None
        else:
            odds = 1.0
            for l in legs:
                odds *= leg_odds(l) if l["result"] == "W" else 1
            r, profit = ("W", odds - 1) if odds > 1 else ("P", 0)
        out.append({"date": day["date"], "tier": tier, "label": f'{prefix}{len(legs)}-leg parlay',
                    "sport": "Mixed", "odds": par["odds"], "est": bool(par.get("est")), "result": r,
                    "profit": profit, "clv": None, "ids": list(par["legs"])})
    return out
