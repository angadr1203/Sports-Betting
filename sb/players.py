"""NBA player picks from ESPN game logs. Free: uses no Odds API credits.

Two lists a day:
- Safe player picks: "X+" milestones (FanDuel's "To score 20+ points" style) the player has reached in
  almost every game this season and in each of his last 10. Short prices, for adding to parlays.
- Player leads: overs at about a normal line, the kind that pay near even money, that the player has
  cleared well over half the time this season and lately. "Take it at line X or lower."

No book prices are read, so both lists are tracked by record only, not units.
"""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

from . import feeds

WEB = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes"
STATS = {  # gamelog key, box-score market, label, milestones
    "points": ("points", "player_points", "points", [10, 15, 20, 25, 30, 35, 40]),
    "rebounds": ("totalRebounds", "player_rebounds", "rebounds", [4, 6, 8, 10, 12, 14]),
    "assists": ("assists", "player_assists", "assists", [3, 4, 5, 6, 8, 10]),
    "threes": ("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "player_threes", "threes", [1, 2, 3, 4, 5]),
}
SKIP_STATUS = ("out", "doubtful", "questionable", "day-to-day")


def _num(v):
    return float(str(v).split("-")[0] or 0)


def _gamelog(athlete_id):
    """Regular-season games, most recent first: [{stat: value}]."""
    try:
        d = feeds._get(f"{WEB}/{athlete_id}/gamelog").json()
    except Exception:
        return []
    names, evs, rows = d.get("names", []), d.get("events", {}), []
    for st in d.get("seasonTypes", []):
        if "Regular" not in st.get("displayName", ""):
            continue
        for cat in st.get("categories", []):
            for e in cat.get("events", []):
                row = dict(zip(names, e["stats"]))
                row["_date"] = evs.get(e["eventId"], {}).get("gameDate", "")
                rows.append(row)
    return sorted(rows, key=lambda r: r["_date"], reverse=True)


def _rate(vals, line):
    return sum(v > line for v in vals) / len(vals) if vals else 0


def build(start, end, win_prob, cfg):
    """(safe picks, player leads) for NBA games starting in [start, end]. win_prob: {team: fair chance}
    from the odds feed, used to avoid overs in likely blowouts (starters sit late)."""
    games = []
    d = start.astimezone(dt.timezone(dt.timedelta(hours=-5))).date()
    for day in (d, d + dt.timedelta(days=1)):
        for ev in feeds.espn_scoreboard("basketball/nba", day.strftime("%Y%m%d")):
            t = dt.datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
            if start <= t <= end and ev["id"] not in {g["id"] for g in games}:
                games.append(ev)
    if not games:
        return [], []
    inj = feeds.espn_injuries("basketball/nba")
    status = {n: s.lower() for rows in inj.values() for n, s, *_ in rows}

    players = []  # (game, team name, opponent, athlete id, name)
    for ev in games:
        comp = ev["competitions"][0]
        sides = comp["competitors"]
        for me in sides:
            opp = next(x for x in sides if x is not me)
            roster = feeds._get(f"{feeds.ESPN}/basketball/nba/teams/{me['team']['id']}/roster").json()
            for a in roster.get("athletes", []):
                players.append((ev, me["team"]["displayName"], opp["team"]["displayName"], a["id"], a["displayName"]))
    with ThreadPoolExecutor(12) as ex:
        logs = list(ex.map(lambda p: _gamelog(p[3]), players))

    # Who is missing on each team: key players ruled out or doubtful.
    missing = {}
    for team, rows in inj.items():
        for n, s, _f, _c, aid in rows:
            if s.lower() in ("out", "doubtful"):
                line, key = feeds.player_impact("basketball/nba", aid)
                if key:
                    missing.setdefault(team, []).append(f"{n} ({line})")

    safe, leads = [], []
    for (ev, team, opp, _aid, name), gl in zip(players, logs):
        if len(gl) < 12 or any(k in status.get(name, "") for k in SKIP_STATUS):
            continue
        last10 = gl[:10]
        mins = [_num(g.get("minutes", 0)) for g in last10]
        if sum(mins) / len(mins) < 22 or min(mins[:3]) < 15:
            continue  # not a steady rotation player, or minutes just dropped
        comp = ev["competitions"][0]
        home = next(x for x in comp["competitors"] if x["homeAway"] == "home")["team"]["displayName"]
        away = next(x for x in comp["competitors"] if x["homeAway"] == "away")["team"]["displayName"]
        out = missing.get(team, [])
        blowout = max(win_prob.get(team, 0), win_prob.get(opp, 0)) >= 0.85
        base = {"sport": "basketball_nba", "league": "NBA", "event": f"{away} at {home}", "home": home,
                "away": away, "commence": ev["date"], "team": "Over", "player": name, "book": "fanduel",
                "odds": None, "american": "", "fair_p": None, "flags": [], "notes": []}
        if out:
            base["flags"] = [f"{team.split()[-1]} without " + ", ".join(out)]
        for stat, (key, market, label, marks) in STATS.items():
            vals = [_num(g.get(key, 0)) for g in gl]
            v10 = vals[:10]
            avg = sum(vals) / len(vals)
            # Safe: highest milestone hit in 92%+ of games and all of the last 10, not a throwaway line.
            for m in sorted(marks, reverse=True):
                if m < 0.5 * avg or m > avg:
                    continue
                season, recent = _rate(vals, m - 0.5), _rate(v10, m - 0.5)
                if season >= 0.92 and recent == 1.0:
                    hits = sum(v >= m for v in vals)
                    safe.append({**base, "id": f"ps:{ev['id']}:{name}:{stat}", "market": market, "point": m - 0.5,
                                 "selection": f"{name} {m}+ {label}", "hit": season, "avg": avg,
                                 "american": f"{round(100 * season)}%",
                                 "reason": f"Reached {m}+ in {hits} of {len(vals)} games and all of his last 10. Averages {avg:.1f}."})
                    break
            # Lead: the highest x.5 line near his average that he clears 65%+ of the time, and 70%+ lately.
            if stat == "threes" or (blowout and stat != "rebounds"):
                continue
            if stat == "assists" and len(out) >= 2:
                continue  # a depleted team's passer has no one left to finish (Anthony Black, Dec 16)
            line = int(avg) + 0.5
            while line >= 0.75 * avg:
                season, recent, r5 = _rate(vals, line), _rate(v10, line), _rate(vals[:5], line)
                if season >= 0.65 and recent >= 0.7 and r5 >= 0.6:
                    leads.append({**base, "id": f"pl:{ev['id']}:{name}:{stat}", "market": market, "point": line,
                                  "selection": f"{name} over {line:g} {label}", "hit": (season + recent) / 2,
                                  "avg": avg, "boost": bool(out), "american": f"≤ {line:g}",
                                  "reason": f"Cleared {line:g} in {sum(v > line for v in vals)} of {len(vals)} games, "
                                            f"{sum(v > line for v in v10)} of his last 10. Averages {avg:.1f}. "
                                            f"Take it at {line:g} or lower."})
                    break
                line -= 1

    def pick(rows, n, per_game, rank):
        rows = sorted(rows, key=rank, reverse=True)
        out, seen_player, per = [], set(), {}
        for r in rows:
            game = r["event"]
            if r["player"] in seen_player or per.get(game, 0) >= per_game:
                continue
            out.append(r)
            seen_player.add(r["player"])
            per[game] = per.get(game, 0) + 1
            if len(out) >= n:
                break
        return out

    t = cfg["tiers"]
    safe = pick(safe, t["player_safe"]["max_picks"], 2, lambda r: (r["hit"], r["point"] / r["avg"]))
    leads = pick(leads, t["player_lead"]["max_picks"], 2, lambda r: (r["hit"] + 0.05 * r["boost"], r["point"] / r["avg"]))
    return safe, leads


def combos(cands, safe, leads, cfg):
    """Two mixed parlays of moneylines and player picks, at most one leg per game.
    Safe combo: the surest moneylines plus the surest milestones.
    Value combo: decent odds (about +300) from likely moneylines and player leads.
    Player legs have no book price, so they're counted at the tier's assumed price; their chance is
    the historical hit rate, capped because the past overstates it."""
    import math
    from .model import american, efficiency, same_name

    t = cfg["tiers"]
    dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
    p_odds = {"player_safe": dec(t["player_safe"]["assumed_american"]),
              "player_lead": dec(t["player_lead"]["assumed_american"])}
    mls = sorted((c for c in cands if c["market"] == "h2h" and c["team"] != "Draw"),
                 key=lambda c: c["fair_p"] - c.get("risk", 0), reverse=True)

    def build(name, ml_pool, n_ml, pl_pool, kind, cap, n_pl, target=None, max_legs=6):
        legs, homes = [], []
        def free(home):
            return not any(same_name(home, h) for h in homes)
        def add(leg, home, odds, p):
            legs.append((leg, odds, p))
            homes.append(home)
        for c in ml_pool:
            if sum(1 for l in legs if l[0]["market"] == "h2h") >= n_ml:
                break
            if free(c["home"]):
                add(c, c["home"], c["odds"], c["fair_p"])
        for p in pl_pool:
            if sum(1 for l in legs if l[0]["market"] != "h2h") >= n_pl:
                break
            if free(p["home"]):
                add(p, p["home"], p_odds[kind], min(p["hit"], cap))
        # Not enough of one kind: fill from the other, then keep adding moneylines until the target odds.
        rest = [c for c in ml_pool if c not in [l[0] for l in legs]]
        for c in rest:
            odds = math.prod(l[1] for l in legs)
            if len(legs) >= max_legs or (len(legs) >= 3 and (target is None or odds >= target)):
                break
            if free(c["home"]):
                add(c, c["home"], c["odds"], c["fair_p"])
        if len(legs) < 3:
            return None
        odds = math.prod(l[1] for l in legs)
        p = math.prod(l[2] for l in legs)
        return {"name": name, "legs": [l[0]["id"] for l in legs], "odds": round(odds, 3),
                "american": american(odds), "fair_p": round(p, 4), "ev": None, "est": True,
                "reached_target": target is None or odds >= target}

    sure_ml = [c for c in mls if c["fair_p"] >= t["combo_safe"]["ml_min_prob"]]
    # Value combo: moneylines that add payout (not the -900 locks), best payout for the risk first.
    good_ml = sorted((c for c in mls if t["combo_value"]["ml_min_prob"] <= c["fair_p"] < t["combo_safe"]["ml_min_prob"]),
                     key=efficiency, reverse=True)
    safe_combo = build(t["combo_safe"]["name"], sure_ml, 2, safe, "player_safe", 0.95, 2)
    value_combo = build(t["combo_value"]["name"], good_ml, 1, leads, "player_lead", 0.8, 2,
                        target=t["combo_value"]["target_odds"], max_legs=5)
    return safe_combo, value_combo


SOCCER_STATS = {  # gamelog key, market, label, milestones
    "shots_on_target": ("shotsOnTarget", "player_shots_on_target", "shots on target", [1, 2, 3]),
    "shots": ("totalShots", "player_shots", "shots", [1, 2, 3, 4, 5]),
    "goals": ("totalGoals", "player_goal_scorer_anytime", "goal", [1]),
}
ATTACK = ("forward", "midfielder", "attack", "striker", "wing")


def _soccer_gamelog(path, athlete_id):
    """This season's games for a soccer player, most recent first. ESPN has no minutes here, so
    substitute appearances count too and pull the hit rates down a little."""
    try:
        d = feeds._get(f"https://site.web.api.espn.com/apis/common/v3/sports/{path}/athletes/{athlete_id}/gamelog").json()
    except Exception:
        return []
    names, evs, rows = d.get("names", []), d.get("events", {}), []
    for st in d.get("seasonTypes", [])[:1]:  # the current season
        for cat in st.get("categories", []):
            for e in cat.get("events", []):
                row = dict(zip(names, e["stats"]))
                row["_date"] = evs.get(e["eventId"], {}).get("gameDate", "")
                rows.append(row)
    return sorted(rows, key=lambda r: r["_date"], reverse=True)


def build_soccer(start, end, cfg):
    """(safe picks, player leads) for tracked soccer leagues: shots, shots on target and anytime goal.
    Cup games aren't tracked. Every pick needs the player in the starting lineup."""
    from .model import same_name
    games = []
    for key, s in cfg["sports"].items():
        if not key.startswith("soccer"):
            continue
        d = start.date()
        for day in (d, d + dt.timedelta(days=1)):
            for ev in feeds.espn_scoreboard(s["espn"], day.strftime("%Y%m%d")):
                t = dt.datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                if start <= t <= end and ev["id"] not in {g[1]["id"] for g in games}:
                    games.append((key, ev))
    if not games:
        return [], []
    try:
        inj = feeds.soccer_injuries(start.date().isoformat())
    except Exception:
        inj = {}
    hurt = [n for rows in inj.values() for n, *_ in rows]

    players = []
    for key, ev in games:
        path = cfg["sports"][key]["espn"]
        comp = ev["competitions"][0]
        for me in comp["competitors"]:
            try:
                roster = feeds._get(f"{feeds.ESPN}/{path}/teams/{me['team']['id']}/roster").json()
            except Exception:
                continue
            for a in roster.get("athletes", []):
                pos = str((a.get("position") or {}).get("displayName", "")).lower()
                if any(x in pos for x in ATTACK):
                    players.append((key, path, ev, me["team"]["displayName"], a["id"], a["displayName"]))
    with ThreadPoolExecutor(12) as ex:
        logs = list(ex.map(lambda p: _soccer_gamelog(p[1], p[4]), players))

    safe, leads = [], []
    for (key, path, ev, team, _aid, name), gl in zip(players, logs):
        if len(gl) < 8 or any(same_name(name, h) for h in hurt):
            continue
        comp = ev["competitions"][0]
        home = next(x for x in comp["competitors"] if x["homeAway"] == "home")["team"]["displayName"]
        away = next(x for x in comp["competitors"] if x["homeAway"] == "away")["team"]["displayName"]
        base = {"sport": key, "league": cfg["sports"][key]["label"], "event": f"{away} at {home}", "home": home,
                "away": away, "commence": ev["date"], "team": "Over", "player": name, "book": "fanduel",
                "odds": None, "american": "", "fair_p": None, "flags": [],
                "notes": [f"Only bet this once {name} is in the starting lineup (out about an hour before kickoff)."]}
        for stat, (k, market, label, marks) in SOCCER_STATS.items():
            vals = [_num(g.get(k, 0)) for g in gl]
            v6 = vals[:6]
            avg = sum(vals) / len(vals)
            if stat != "goals":
                for m in sorted(marks, reverse=True):
                    if m > avg + 0.5:
                        continue
                    season, recent = _rate(vals, m - 0.5), _rate(v6, m - 0.5)
                    if season >= 0.85 and recent == 1.0:
                        hits = sum(v >= m for v in vals)
                        safe.append({**base, "id": f"ps:{ev['id']}:{name}:{stat}", "market": market, "point": m - 0.5,
                                     "selection": f"{name} {m}+ {label}", "hit": season, "avg": avg,
                                     "american": f"{round(100 * season)}%",
                                     "reason": f"{m}+ {label} in {hits} of {len(vals)} games and all of his last 6. Averages {avg:.1f}."})
                        break
            # Lead: about an even-money line he usually clears.
            lines = [0.5] if stat == "goals" else [l + 0.5 for l in range(int(avg), -1, -1) if l + 0.5 >= 0.6 * avg]
            for line in lines:
                season, recent = _rate(vals, line), _rate(v6, line)
                need = 0.5 if stat == "goals" else 0.62
                if season >= need and recent >= need + 0.05 and not (stat != "goals" and line < 1):
                    desc = "Scored" if stat == "goals" else f"Over {line:g} {label}"
                    leads.append({**base, "id": f"pl:{ev['id']}:{name}:{stat}", "market": market, "point": line,
                                  "selection": f"{name} to score" if stat == "goals" else f"{name} over {line:g} {label}",
                                  "hit": (season + recent) / 2, "avg": avg, "boost": False,
                                  "american": "any time" if stat == "goals" else f"≤ {line:g}",
                                  "reason": f"{desc} in {sum(v > line for v in vals)} of {len(vals)} games, "
                                            f"{sum(v > line for v in v6)} of his last 6. Averages {avg:.1f}."
                                            + ("" if stat == "goals" else f" Take it at {line:g} or lower.")})
                    break

    def pick(rows, n, rank):
        rows = sorted(rows, key=rank, reverse=True)
        out, seen, per = [], set(), {}
        for r in rows:
            if r["player"] in seen or per.get(r["event"], 0) >= 2:
                continue
            out.append(r)
            seen.add(r["player"])
            per[r["event"]] = per.get(r["event"], 0) + 1
            if len(out) >= n:
                break
        return out

    t = cfg["tiers"]
    n_safe = t["player_safe"].get("soccer_max_picks", 5)
    n_lead = t["player_lead"].get("soccer_max_picks", 5)
    return (pick(safe, n_safe, lambda r: (r["hit"], r["point"] / max(r["avg"], 0.1))),
            pick(leads, n_lead, lambda r: (r["hit"], r["point"])))
