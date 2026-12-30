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

from . import feeds, leagues

WEB = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes"
STATS = {  # gamelog key, box-score market, label, milestones
    "points": ("points", "player_points", "points", [10, 15, 20, 25, 30, 35, 40]),
    "rebounds": ("totalRebounds", "player_rebounds", "rebounds", [4, 6, 8, 10, 12, 14]),
    "assists": ("assists", "player_assists", "assists", [3, 4, 5, 6, 8, 10]),
    "threes": ("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "player_threes", "threes", [1, 2, 3, 4, 5]),
    "pra": ("pra", "player_points_rebounds_assists", "points + rebounds + assists", [15, 20, 25, 30, 35, 40, 45, 50]),
}
SKIP_STATUS = ("out", "doubtful", "questionable", "day-to-day")


def _num(v):
    return float(str(v).split("-")[0] or 0)


def _stat(g, key):
    """One game's value for a gamelog key; "pra" is points + rebounds + assists."""
    if key == "pra":
        return _num(g.get("points", 0)) + _num(g.get("totalRebounds", 0)) + _num(g.get("assists", 0))
    return _num(g.get(key, 0))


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
                ev = evs.get(e["eventId"], {})
                row["_date"] = ev.get("gameDate", "")
                row["_eid"] = e["eventId"]
                row["_opp"] = (ev.get("opponent") or {}).get("displayName", "")
                rows.append(row)
    return sorted(rows, key=lambda r: r["_date"], reverse=True)


def _defense():
    """{team: {stat: factor}}: how much of each stat a team's opponents put up against it, against the
    league average (1.10 = allows 10% more than average). From every NBA player's game log this season;
    teams with under 8 games are left out. A season backtest (Dec 22) found safe picks against defenses
    at 0.98+ hit 94% against 86% below it, and leads 70% against 65%."""
    try:
        teams = feeds._get(f"{feeds.ESPN}/basketball/nba/teams").json()["sports"][0]["leagues"][0]["teams"]
    except Exception:
        return {}
    ath = []
    for t in teams:
        try:
            r = feeds._get(f"{feeds.ESPN}/basketball/nba/teams/{t['team']['id']}/roster").json()
        except Exception:
            continue
        ath += [(a["id"], t["team"]["displayName"]) for a in r.get("athletes", [])]
    with ThreadPoolExecutor(16) as ex:
        logs = list(ex.map(lambda a: _gamelog(a[0]), ath))
    scored = {}  # (event, team) -> {stat: total}, and who they played
    for (_aid, team), gl in zip(ath, logs):
        for g in gl:
            k = (g["_eid"], team)
            tot = scored.setdefault(k, {"_opp": g["_opp"]})
            for stat, (key, *_r) in STATS.items():
                tot[stat] = tot.get(stat, 0) + _stat(g, key)
    allowed = {}
    for tot in scored.values():
        allowed.setdefault(tot["_opp"], []).append(tot)
    out = {}
    for stat in STATS:
        league = [t[stat] for v in allowed.values() for t in v]
        if not league:
            continue
        avg = sum(league) / len(league)
        for team, v in allowed.items():
            if len(v) >= 8 and avg:
                out.setdefault(team, {})[stat] = sum(t[stat] for t in v) / len(v) / avg
    return out


RISK_PREFIX = ("Lower risk", "Medium risk", "Risky")


def risk_note(season, recent, n_recent, kind):
    """How risky a goalscorer or team pick is, from this season's rate and recent form together.
    kind "scorer": lower risk at 60%+ both ways, medium at 50%+. kind "team": lower at 80%+, medium at 65%+.
    Form 15+ points off the season rate is called out."""
    lo, mid = (0.60, 0.50) if kind == "scorer" else (0.80, 0.65)
    m = min(season, recent)
    label = "Lower risk" if m >= lo else "Medium risk" if m >= mid else "Risky"
    text = f"{label}: {season:.0%} this season, {recent:.0%} in the last {n_recent}."
    if recent <= season - 0.15:
        text += " Form is down."
    elif recent >= season + 0.15:
        text += " Form is up."
    if label == "Risky":
        text += " Small stake only."
    return text


def add_risk(q, note):
    q["notes"] = [note] + [x for x in q.get("notes", []) if not x.startswith(RISK_PREFIX)]
    return q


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
    defense = _defense()
    rule = cfg["tiers"]["player_lead"]
    min_def = rule.get("min_defense", 0.98)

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
        season_min = sum(_num(g.get("minutes", 0)) for g in gl) / len(gl)
        min_trend = (sum(mins[:3]) / 3) / season_min if season_min else 1
        comp = ev["competitions"][0]
        home = next(x for x in comp["competitors"] if x["homeAway"] == "home")["team"]["displayName"]
        away = next(x for x in comp["competitors"] if x["homeAway"] == "away")["team"]["displayName"]
        out = missing.get(team, [])
        blowout = max(win_prob.get(team, 0), win_prob.get(opp, 0)) >= 0.85
        try:  # second night of a back-to-back: rebounds and assists leads ran 44-50% (small sample)
            b2b = (dt.datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                   - dt.datetime.fromisoformat(gl[0]["_date"].replace("Z", "+00:00"))).total_seconds() < 36 * 3600
        except Exception:
            b2b = False
        base = {"sport": "basketball_nba", "league": "NBA", "event": f"{away} at {home}", "home": home,
                "away": away, "commence": ev["date"], "team": "Over", "player": name, "book": "fanduel",
                "odds": None, "american": "", "fair_p": None, "flags": [], "notes": []}
        if out:
            base["flags"] = [f"{team.split()[-1]} without " + ", ".join(out)]
        for stat, (key, market, label, marks) in STATS.items():
            vals = [_stat(g, key) for g in gl]
            v10 = vals[:10]
            avg = sum(vals) / len(vals)
            dfac = defense.get(opp, {}).get(stat)
            if dfac is not None and dfac < min_def:
                continue  # a defense that gives up less of this than average: misses ran 86% vs 94%
            vs = ("" if dfac is None else
                  f" {opp.split()[-1]} allow an average amount of {label}." if abs(dfac - 1) < 0.01 else
                  f" {opp.split()[-1]} allow {abs(dfac - 1):.0%} {'more' if dfac >= 1 else 'fewer'} {label} than average.")
            # Safe: highest milestone hit in 92%+ of games and all of the last 10, not a throwaway line.
            # Cushion (Dec 30 review): PRA milestones above 70% of his average hit 87% in the backtest and
            # PRA was the weakest safe stat on the cards (22-5); assists above 60% hit 82%.
            top = {"pra": 0.70, "assists": 0.60}.get(stat, 1.0)
            held_why = f"milestone above {round(100 * top)}% of his average" if top < 1 else ""
            if stat == "pra" and blowout:
                top, held_why = 0, "PRA in a lopsided game (starters may sit late)"

            def find_safe(top):
                for m in sorted(marks, reverse=True):
                    if m < 0.5 * avg or m > top * avg:
                        continue
                    season, recent = _rate(vals, m - 0.5), _rate(v10, m - 0.5)
                    if season >= 0.92 and recent == 1.0:
                        hits = sum(v >= m for v in vals)
                        if stat == "threes":
                            # 3PT milestones hit about 80% in the season backtest, not the 90%+ of other safe
                            # picks: they go to the leads, rated at 80%.
                            return "lead", {**base, "id": f"pl:{ev['id']}:{name}:{stat}", "market": market, "point": m - 0.5,
                                            "selection": f"{name} {m}+ {label}", "hit": min(season, 0.80), "avg": avg,
                                            "vals": vals, "label": label, "boost": False, "american": f"{m}+",
                                            "reason": f"Made {m}+ threes in {hits} of {len(vals)} games and all of his last 10. "
                                                      f"Averages {avg:.1f}. Threes swing more than other stats: rated 80%." + vs}
                        notes = base["notes"] + (["Blowout risk: one team is a heavy favourite, so starters may sit late."] if blowout else [])
                        return "safe", {**base, "notes": notes, "id": f"ps:{ev['id']}:{name}:{stat}", "market": market, "point": m - 0.5,
                                        "selection": f"{name} {m}+ {label}", "hit": season, "avg": avg,
                                        "vals": vals, "label": label,
                                        "american": f"{round(100 * season)}%",
                                        "reason": f"Reached {m}+ in {hits} of {len(vals)} games and all of his last 10. Averages {avg:.1f}." + vs}
                return None, None

            kind, q = find_safe(top)
            if not q and held_why:
                # Nothing inside the cushion rule, but he clears a higher milestone: it stays in the list,
                # marked with a warning, for the daily review to keep or drop on the matchup and form.
                kind, q = find_safe(1.0)
                if q:
                    q = {**q, "warning": f"Riskier than the rules allow: {held_why}. Kept for his form; check the matchup.",
                         "hit": q["hit"] - 0.05}
            if q:
                (leads if kind == "lead" else safe).append(q)
            # Lead: the highest x.5 line near his average that he clears 65%+ of the time, and 70%+ lately.
            if stat == "threes" or (blowout and stat != "rebounds"):
                continue
            if stat == "assists" and len(out) >= 2:
                continue  # a depleted team's passer has no one left to finish (Anthony Black, Dec 16)
            if min_trend < rule.get("min_minutes_trend", 0.97):
                continue  # minutes falling lately: leads hit 63% vs 69%
            avg5 = sum(vals[:5]) / 5

            def find_lead(cap):
                line = int(avg) + 0.5
                while line > cap:
                    line -= 1
                while line >= 0.75 * avg:
                    season, recent, r5 = _rate(vals, line), _rate(v10, line), _rate(vals[:5], line)
                    if avg5 < rule.get("min_form_cushion", 1.15) * line:
                        line -= 1
                        continue  # last-5 average barely above the line: leads hit 59-62%
                    if season >= 0.70 and recent >= 0.8 and r5 >= 0.8:  # likely only: 70%+ this season, 8 of last 10
                        return {**base, "id": f"pl:{ev['id']}:{name}:{stat}", "market": market, "point": line,
                                "selection": f"{name} over {line:g} {label}", "hit": (season + recent) / 2,
                                "vals": vals, "label": label,
                                "avg": avg, "boost": bool(out), "american": f"≤ {line:g}",
                                "reason": f"Cleared {line:g} in {sum(v > line for v in vals)} of {len(vals)} games, "
                                          f"{sum(v > line for v in v10)} of his last 10. Averages {avg:.1f}, "
                                          f"{avg5:.1f} over his last 5. Take it at {line:g} or lower." + vs}
                    line -= 1
                return None

            # Line caps (Dec 30 review): lines within 10% of his average hit 58%; assists above 80% of it
            # hit 59%; points over 25 hit 62% and PRA over 35 hit 65%.
            cap = min(0.80 * avg if stat == "assists" else 0.90 * avg,
                      {"points": 24.5, "pra": 34.5}.get(stat, 99))
            q = find_lead(cap)
            why = []
            if not q:  # no line inside the caps: a higher line he still clears stays in, with a warning
                q = find_lead(99)
                if q:
                    why.append("line above the cap (24.5 points, 34.5 PRA, 90% of his average, 80% for assists)")
            if q and b2b and stat in ("rebounds", "assists"):
                why.append("second night of a back-to-back (rebounds and assists leads ran 44-50%)")
            if q and why:
                q = {**q, "warning": "Riskier than the rules allow: " + "; ".join(why) + ". Kept for his form; check the matchup.",
                     "hit": q["hit"] - 0.05}
            if q:
                leads.append(q)

    def pick(rows, n, per_game, rank, skip=()):
        rows = sorted(rows, key=rank, reverse=True)
        out, seen_player, per = [], set(skip), {}
        n_pra = 0
        for r in rows:
            game = r["event"]
            if r["player"] in seen_player or per.get(game, 0) >= per_game:
                continue
            if r["market"] == "player_points_rebounds_assists":
                if n_pra >= max(1, n // 2):
                    continue  # PRA at most half the list, so one stat doesn't crowd out the rest
                n_pra += 1
            out.append(r)
            seen_player.add(r["player"])
            per[game] = per.get(game, 0) + 1
            if len(out) >= n:
                break
        return out

    t = cfg["tiers"]
    safe = pick(safe, t["player_safe"]["max_picks"], 2, lambda r: (r["hit"], r["point"] / r["avg"]))
    # One pick per player across both lists: a quiet night shouldn't sink two picks.
    leads = pick(leads, t["player_lead"]["max_picks"], 2, lambda r: (r["hit"] + 0.05 * r["boost"], r["point"] / r["avg"]),
                 skip={r["player"] for r in safe})
    return safe, leads


ALT = {"player_points": "player_points_alternate", "player_rebounds": "player_rebounds_alternate",
       "player_assists": "player_assists_alternate", "player_threes": "player_threes_alternate",
       "player_points_rebounds_assists": "player_points_rebounds_assists_alternate"}


PRICEABLE = set(ALT) | {"player_shots", "player_shots_on_target", "player_goal_scorer_anytime"}


class Pricer:
    """Real FanDuel prices for player legs, from The Odds API event odds (1 credit per market per game).
    Spends at most `budget` credits a day and never goes under the reserve. Returns the leg repriced,
    None if FanDuel doesn't offer it at a line worth taking, or the leg unchanged (estimated) when out
    of budget or the feed fails."""

    def __init__(self, cfg, budget):
        self.cfg, self.budget, self.spent, self.cache, self.events = cfg, budget, 0, {}, {}

    def _event_id(self, p):
        from .model import same_name
        if p["sport"] not in self.events:
            try:
                self.events[p["sport"]] = feeds.odds_events(p["sport"])  # free
            except Exception:
                self.events[p["sport"]] = []
        t = dt.datetime.fromisoformat(p["commence"].replace("Z", "+00:00"))
        for e in self.events[p["sport"]]:
            et = dt.datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00"))
            if same_name(e["home_team"], p["home"]) and abs((et - t).total_seconds()) < 12 * 3600:
                return e["id"]
        return None

    def _outcomes(self, p, market):
        from .model import sim
        eid = self._event_id(p)
        if not eid:
            return None
        key = (eid, market)
        if key not in self.cache:
            left = feeds.credits_left if feeds.credits_left is not None else 0
            if self.spent >= self.budget or left - 1 < self.cfg["min_api_credits"]:
                return None
            try:
                ev = feeds.event_odds(p["sport"], eid, [market], self.cfg["my_books"])
                self.spent += 1
            except Exception:
                return None
            self.cache[key] = [o for b in ev.get("bookmakers", []) if b["key"] in self.cfg["my_books"]
                               for m in b["markets"] if m["key"] == market for o in m["outcomes"]]
        if not p.get("player"):
            return self.cache[key]
        return [o for o in self.cache[key] if sim(o.get("description", ""), p["player"]) >= 0.6]

    def price(self, p, kind, min_hit):
        from .model import american
        if p.get("market") == "totals_corners":
            outs = self._outcomes(p, "alternate_totals_corners")
            o = next((o for o in outs or [] if o["name"] == "Over" and o.get("point") == p["point"]), None)
            return {**p, "odds": o["price"], "american": american(o["price"])} if o else None
        if not p.get("player"):
            return p if p["odds"] else None  # goals picks: only with FanDuel's price already on the card
        if p["market"] not in PRICEABLE:
            return None  # the odds feed has no such market: keep it out of the real-priced combos
        if p["market"] == "player_goal_scorer_anytime":
            outs = self._outcomes(p, p["market"])
            if outs is None:
                return None
            yes = [o for o in outs if o["name"] in ("Yes", "Over")]
            return {**p, "odds": yes[0]["price"], "american": american(yes[0]["price"])} if yes else None
        # NBA: alternate lines, so a lead can be bought at its take-it line and a milestone at its number.
        market = ALT.get(p["market"], p["market"]) if p["sport"] == "basketball_nba" else p["market"]
        outs = self._outcomes(p, market)
        if outs is None:
            return None  # no budget or no feed: leave it out rather than guess a price
        overs = sorted((o for o in outs if o["name"] == "Over" and "point" in o), key=lambda o: o["point"])
        if not overs:
            return None  # FanDuel doesn't offer it
        vals = p.get("vals") or []
        if kind == "safe":
            # The highest FanDuel milestone he still reaches in min_hit of games and 9 of his last 10:
            # the lowest milestones pay -2000 and add nothing to a parlay.
            ok = [o for o in overs if o["point"] >= p["point"] and _rate(vals, o["point"]) >= min_hit
                  and _rate(vals[:10], o["point"]) >= 0.9]
            o = ok[-1] if ok else None
        else:
            # A lead: of FanDuel's lines he clears in min_hit of games and 6 of his last 10, the one that
            # pays most for how often he clears it (hit rate capped at 80%, the past overstates it).
            ok = [o for o in overs if _rate(vals, o["point"]) >= min_hit and _rate(vals[:10], o["point"]) >= 0.8]
            o = max(ok, key=lambda o: min(_rate(vals, o["point"]), 0.74) * o["price"]) if ok else None
        if not o:
            return None
        hit = _rate(vals, o["point"]) if vals else p["hit"]
        if hit < min_hit:
            return None
        sel = (f'{p["player"]} {o["point"] + 0.5:g}+ {p["label"]}' if kind == "safe"
               else f'{p["player"]} over {o["point"]:g} {p["label"]}')
        note = "" if o["point"] == p["point"] else f" FanDuel's line is {o['point']:g}: {sum(v > o['point'] for v in vals)} of {len(vals)} games cleared it."
        return {**p, "point": o["point"], "selection": sel, "hit": hit, "odds": o["price"],
                "american": american(o["price"]), "reason": p["reason"] + note}


def combos(cands, safe, leads, cfg, pricer=None):
    """Two mixed parlays of moneylines and player picks, at most one leg per game.
    Safe combo: the surest moneylines plus the surest milestones, until about +70.
    Value combo: about +300 from likely moneylines and player leads.
    Player legs are priced at FanDuel when the pricer can (else at the tier's assumed price, marked
    est.); their chance is the historical hit rate, capped because the past overstates it.
    Returns (safe combo, value combo, repriced player legs by id)."""
    import math
    from .model import american, efficiency, same_name

    t = cfg["tiers"]
    dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
    p_odds = {"player_safe": dec(t["player_safe"]["assumed_american"]),
              "player_lead": dec(t["player_lead"]["assumed_american"])}
    mls = sorted((c for c in cands if c["market"] == "h2h" and c["team"] != "Draw"),
                 key=lambda c: c["fair_p"] - c.get("risk", 0), reverse=True)
    repriced = {}

    def build(name, ml_pool, n_ml, pl_pool, kind, cap, n_pl, min_hit, target=None, max_legs=6):
        legs, homes = [], []
        def free(home):
            return not any(same_name(home, h) for h in homes)
        def add(leg, home, odds, p):
            legs.append((leg, odds, p))
            homes.append(home)
        def odds_now():
            return math.prod(l[1] for l in legs)
        def done():
            return len(legs) >= max_legs or (len(legs) >= 3 and target and odds_now() >= target)
        for c in ml_pool:
            if sum(1 for l in legs if l[0]["market"] == "h2h") >= n_ml:
                break
            if free(c["home"]):
                add(c, c["home"], c["odds"], c["fair_p"])
        n = 0
        for p in pl_pool:
            if n >= n_pl or done():
                break
            if not free(p["home"]):
                continue
            q = pricer.price(p, "safe" if kind == "player_safe" else "lead", min_hit) if pricer else p
            if q is None:
                continue  # FanDuel doesn't offer it at a line worth taking: next one
            repriced[q["id"]] = q
            add(q, q["home"], q["odds"] or p_odds[kind], min(q["hit"], cap))
            n += 1
        for c in ml_pool:
            if done() or (len(legs) >= 3 and not target):
                break
            if c not in [l[0] for l in legs] and free(c["home"]):
                add(c, c["home"], c["odds"], c["fair_p"])
        if len(legs) < 3:
            return None
        odds = odds_now()
        p = math.prod(l[2] for l in legs)
        est = any(not l[0]["odds"] for l in legs)
        return {"name": name, "legs": [l[0]["id"] for l in legs], "odds": round(odds, 3),
                "american": american(odds), "fair_p": round(p, 4), "ev": None if est else round(p * odds - 1, 4),
                "est": est, "reached_target": not target or odds >= target}

    cs, cv = t["combo_safe"], t["combo_value"]
    sure_ml = [c for c in mls if c["fair_p"] >= cs["ml_min_prob"]]
    # Value combo: moneylines that add payout (not the -900 locks), best payout for the risk first.
    good_ml = sorted((c for c in mls if c["fair_p"] >= cv["ml_min_prob"]),
                     key=efficiency, reverse=True)
    safe_combo = build(cs["name"], sure_ml, 2, safe, "player_safe", 0.93, cs.get("max_players", 4), 0.88,
                       target=cs.get("target_odds"), max_legs=cs.get("max_legs", 5))
    value_combo = build(cv["name"], good_ml, 1, leads, "player_lead", 0.74, 3, 0.7,
                        target=cv["target_odds"], max_legs=5)
    return safe_combo, value_combo, repriced



def profit_parlay(cands, safe, leads, cfg, pricer, repriced):
    """A parlay built to make money: every leg pays more than its chance is worth, so the slip does too.
    Game legs (moneyline, win or draw, spread, total): FanDuel's price at or above the no-vig fair
    price from the sharp books, at a fair chance of min_prob or more. Player and goals legs: a real
    FanDuel price that beats the capped hit rate by min_ev_player (the past overstates the future).
    One leg per game, likeliest first, until about target_odds. None when fewer than min_legs qualify."""
    import math
    from .model import american, same_name

    t = cfg["tiers"]["profit"]
    pool = []  # (leg, chance)
    for c in cands:
        if c["market"] not in ("h2h", "double_chance", "spreads", "totals") or not c.get("odds"):
            continue
        p = c["fair_p"] - c.get("risk", 0)
        if (c.get("sharp") or c.get("n_books", 0) >= 3) and c["ev"] >= t["min_ev_game"] and p >= t["min_prob"]:
            pool.append((c, c["fair_p"]))
    # Caps from the Dec 22 season backtest: safe picks hit about 93%, leads about 72-75%.
    for kind, cap, lst, min_hit in (("safe", 0.93, safe, 0.88), ("lead", 0.74, leads, 0.7)):
        for p in lst:
            q = repriced.get(p["id"]) or (pricer.price(p, kind, min_hit) if pricer else None)
            if not q or not q.get("odds"):
                continue
            prob = min(q["hit"], cap if q.get("player") else 0.85)
            if prob >= t["min_prob"] and prob * q["odds"] - 1 >= t["min_ev_player"]:
                repriced[q["id"]] = q
                pool.append((q, prob))
    legs, homes, odds = [], [], 1.0
    for leg, p in sorted(pool, key=lambda x: (-x[1], -(x[1] * x[0]["odds"]))):
        if len(legs) >= t["max_legs"] or (len(legs) >= t["min_legs"] and odds >= t["target_odds"]):
            break
        if any(same_name(leg["home"], h) for h in homes):
            continue
        legs.append((leg, p))
        homes.append(leg["home"])
        odds *= leg["odds"]
    if len(legs) < t["min_legs"]:
        return None
    p = math.prod(x[1] for x in legs)
    return {"name": t["name"], "legs": [x[0]["id"] for x in legs], "odds": round(odds, 3),
            "american": american(odds), "fair_p": round(p, 4), "ev": round(p * odds - 1, 4),
            "est": False, "reached_target": odds >= t["target_odds"]}

SOCCER_STATS = {  # gamelog key, market, label, milestones
    "shots_on_target": ("shotsOnTarget", "player_shots_on_target", "shots on target", [1, 2, 3]),
    "shots": ("totalShots", "player_shots", "shots", [1, 2, 3, 4, 5]),
    "goals": ("totalGoals", "player_goal_scorer_anytime", "goal", [1]),
    "goal_or_assist": ("_ga", "player_goal_or_assist", "goal or assist", [1]),
}
ONE_LINE = ("goals", "goal_or_assist")  # yes/no markets: one 0.5 line, scored in half his games or more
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
                names = [c["team"]["displayName"] for c in ev["competitions"][0]["competitors"]]
                if not leagues.game_ok(key, names[0], names[-1], cfg):
                    continue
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

    # How many shots each side's opponent allows, against the league average (Dec 27 backtest).
    allow = {}
    for key, ev in games:
        path, lavg = cfg["sports"][key]["espn"], cfg.get("soccer_shots_avg", {}).get(key)
        for me in ev["competitions"][0]["competitors"]:
            allow[(ev["id"], me["team"]["displayName"])] = shots_allowed(path, me["team"]["id"], lavg)
    safe, leads = [], []
    for (key, path, ev, team, _aid, name), gl in zip(players, logs):
        if len(gl) < 8 or any(same_name(name, h) for h in hurt):
            continue
        comp = ev["competitions"][0]
        opp_name = next(x["team"]["displayName"] for x in comp["competitors"] if x["team"]["displayName"] != team)
        dfac = allow.get((ev["id"], opp_name), 1.0)
        home = next(x for x in comp["competitors"] if x["homeAway"] == "home")["team"]["displayName"]
        away = next(x for x in comp["competitors"] if x["homeAway"] == "away")["team"]["displayName"]
        base = {"sport": key, "league": cfg["sports"][key]["label"], "event": f"{away} at {home}", "home": home,
                "away": away, "commence": ev["date"], "team": "Over", "player": name, "book": "fanduel",
                "odds": None, "american": "", "fair_p": None, "flags": [],
                "notes": [f"Only bet this once {name} is in the starting lineup (out about an hour before kickoff)."]}
        for stat, (k, market, label, marks) in SOCCER_STATS.items():
            if k == "_ga":
                vals = [_num(g.get("totalGoals", 0)) + _num(g.get("goalAssists", 0)) for g in gl]
            else:
                vals = [_num(g.get(k, 0)) for g in gl]
            v6 = vals[:6]
            avg = sum(vals) / len(vals)
            if stat not in ONE_LINE and dfac >= 1.0:
                # Safe (backtest 91%, was 86%): 90%+ this season, every one of his last 6, a milestone
                # at least half a shot under his average, against a side that allows average shots or more.
                for m in sorted(marks, reverse=True):
                    if m > avg - 0.5:
                        continue
                    season, recent = _rate(vals, m - 0.5), _rate(v6, m - 0.5)
                    if season >= 0.90 and recent == 1.0:
                        hits = sum(v >= m for v in vals)
                        if m >= 2 and not any(l["id"] == f"pl:{ev['id']}:{name}:{stat}" for l in leads[-3:]):
                            # 2+ and 3+ shots hit 82-83% in the backtest, against 92% for 1+ (Dec 30 review):
                            # they go to the leads, rated 82%.
                            leads.append({**base, "id": f"pl:{ev['id']}:{name}:{stat}", "market": market, "point": m - 0.5,
                                          "selection": f"{name} {m}+ {label}", "hit": min(season, 0.82), "avg": avg,
                                          "vals": vals, "label": label, "boost": False, "season": season, "recent": recent,
                                          "american": f"{m}+",
                                          "reason": f"{m}+ {label} in {hits} of {len(vals)} games and all of his last 6. Averages {avg:.1f}. "
                                                    f"2+ shots swing more than 1+: rated 82%."})
                            continue  # and check 1+ for the safe list
                        if m >= 2:
                            continue
                        safe.append({**base, "id": f"ps:{ev['id']}:{name}:{stat}", "market": market, "point": m - 0.5,
                                     "selection": f"{name} {m}+ {label}", "hit": season, "avg": avg,
                                 "vals": vals, "label": label,
                                     "american": f"{round(100 * season)}%",
                                     "reason": f"{m}+ {label} in {hits} of {len(vals)} games and all of his last 6. Averages {avg:.1f}. "
                                               f"The opponent allows {round(100 * (dfac - 1)):+d}% shots against the league average."})
                        break
            # Leads: only goal and goal-or-assist. Shots leads hit 59% in the backtest and are out.
            # Goal (judged on FanDuel's price in run.py): scored in half his games and 5 of his last 6,
            # against a side that allows average shots or more (64%; the old 45% / 3 of 6 rule hit 42%).
            # Goal or assist: 70%+ this season, 3 of his last 6, same opponent check (74%, was 67%).
            if stat not in ONE_LINE:
                continue
            for line in [0.5]:
                season, recent = _rate(vals, line), _rate(v6, line)
                if stat == "goals":
                    ok = season >= 0.5 and sum(v > 0 for v in v6) >= 5 and dfac >= 1.0
                else:
                    ok = season >= 0.70 and recent >= 0.5 and dfac >= 1.0
                if ok:
                    desc = {"goals": "Scored", "goal_or_assist": "Scored or assisted"}.get(stat, f"Over {line:g} {label}")
                    leads.append({**base, "id": f"pl:{ev['id']}:{name}:{stat}", "market": market, "point": line,
                                  "selection": {"goals": f"{name} to score", "goal_or_assist": f"{name} to score or assist"}.get(stat, f"{name} over {line:g} {label}"),
                                  "hit": (season + recent) / 2, "avg": avg, "boost": False, "vals": vals, "label": label,
                                  "season": season, "recent": recent, "value_check": stat == "goals",
                                  "american": "any time" if stat in ONE_LINE else f"≤ {line:g}",
                                  "reason": f"{desc} in {sum(v > line for v in vals)} of {len(vals)} games, "
                                            f"{sum(v > line for v in v6)} of his last 6. Averages {avg:.1f}."
                                            + ("" if stat in ONE_LINE else f" Take it at {line:g} or lower.")})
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
    # Goalscorer candidates go out separately, to be judged on FanDuel's price (run.py: scorer_value).
    scorers = sorted((r for r in leads if r.get("value_check")), key=lambda r: -r["hit"])[:t["player_lead"].get("soccer_scorer_candidates", 6)]
    return (pick(safe, n_safe, lambda r: (r["hit"], r["point"] / max(r["avg"], 0.1))),
            pick([r for r in leads if not r.get("value_check")], n_lead, lambda r: (r["hit"], r["point"])) + scorers)


def scorer_value(cands, cfg, pricer, log):
    """Anytime goalscorer picks: a real FanDuel price that beats his scoring rate (capped at 62%) by
    min_edge. Without a price (no budget, or FanDuel doesn't offer him) he also needs 55%+ this
    season (build_soccer already asks for 5 of his last 6). At most soccer_scorer_max a day, best edge first."""
    from .model import american
    t = cfg["tiers"]["player_lead"]
    out = []
    for p in cands:
        q = pricer.price(p, "lead", 0)
        if q and q.get("odds"):
            p_hit = min(p["hit"], 0.62)  # the backtest's hit rate for this rule (64%), a little under
            edge = p_hit * q["odds"] - 1
            if edge >= t.get("scorer_min_edge", 0.05):
                out.append({**q, "edge": round(edge, 3), "reason": p["reason"] + f" FanDuel {american(q['odds'])} implies "
                            f"{1 / q['odds']:.0%}; he scores about {p_hit:.0%} of the time."})
        elif p["season"] >= 0.55:  # no price: 55%+ this season as well (70% in the backtest)
            out.append(p)
    for q in out:  # how risky: this season's scoring rate and his last 6 together
        add_risk(q, risk_note(q.get("season", q["hit"]), q.get("recent", q["hit"]), 6, "scorer"))
    out.sort(key=lambda q: -q.get("edge", 0))
    log.append(f"Goalscorers: {len(cands)} checked against FanDuel's price, {len(out[:t.get('soccer_scorer_max', 3)])} kept")
    return out[:t.get("soccer_scorer_max", 3)]


def _team_results(path, team_id):
    """[(goals for, goals against)] for a team's completed league games this season, most recent first."""
    try:
        d = feeds._get(f"{feeds.ESPN}/{path}/teams/{team_id}/schedule").json()
    except Exception:
        return []
    rows = []
    for e in d.get("events", []):
        c = e["competitions"][0]
        if not c["status"]["type"].get("completed"):
            continue
        me = next((x for x in c["competitors"] if x["team"]["id"] == str(team_id)), None)
        other = next((x for x in c["competitors"] if x is not me), None)
        if not me or not other:
            continue
        gf, ga = (me.get("score") or {}).get("value"), (other.get("score") or {}).get("value")
        if gf is not None and ga is not None:
            rows.append((e["date"], gf, ga))
    return [(gf, ga) for _d, gf, ga in sorted(rows, reverse=True)]


def build_soccer_games(start, end, cfg, cands):
    """Goals picks for tracked soccer league games: total goals and both teams to score, from each
    team's league results this season. Free. Each pick's chance blends the two teams' records (for
    both teams to score: how often each scores, against how often the other concedes). Totals carry
    FanDuel's price when the card already has that line; the rest are unpriced."""
    from .model import american, same_name
    safe, leads, corners_safe, corners_lead = [], [], [], []
    for key, s in cfg["sports"].items():
        if not key.startswith("soccer"):
            continue
        d = start.date()
        seen = set()
        for day in (d, d + dt.timedelta(days=1)):
            for ev in feeds.espn_scoreboard(s["espn"], day.strftime("%Y%m%d")):
                t = dt.datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                names = [c["team"]["displayName"] for c in ev["competitions"][0]["competitors"]]
                if not (start <= t <= end) or ev["id"] in seen or not leagues.game_ok(key, names[0], names[-1], cfg):
                    continue
                seen.add(ev["id"])
                comp = ev["competitions"][0]
                h = next(x for x in comp["competitors"] if x["homeAway"] == "home")
                a = next(x for x in comp["competitors"] if x["homeAway"] == "away")
                hr, ar = _team_results(s["espn"], h["team"]["id"]), _team_results(s["espn"], a["team"]["id"])
                if len(hr) < 6 or len(ar) < 6:
                    continue
                home, away = h["team"]["displayName"], a["team"]["displayName"]
                rate = lambda rows, f: sum(f(gf, ga) for gf, ga in rows) / len(rows)

                def probs(hr, ar):
                    """{(market, side, point): chance} from two teams' results."""
                    tot = lambda line: (rate(hr, lambda f, g: f + g > line) + rate(ar, lambda f, g: f + g > line)) / 2
                    h_sc = (rate(hr, lambda f, g: f > 0) + rate(ar, lambda f, g: g > 0)) / 2
                    a_sc = (rate(ar, lambda f, g: f > 0) + rate(hr, lambda f, g: g > 0)) / 2
                    out = {("totals", "Over", 1.5): tot(1.5), ("totals", "Under", 4.5): 1 - tot(4.5),
                           ("totals", "Over", 2.5): tot(2.5), ("totals", "Under", 2.5): 1 - tot(2.5),
                           ("btts", "Yes", None): h_sc * a_sc, ("btts", "No", None): 1 - h_sc * a_sc}
                    for side, mine, theirs in ((home, hr, ar), (away, ar, hr)):
                        for k in (1, 2):
                            out[("team_totals", side, k - 0.5)] = (rate(mine, lambda f, g: f >= k) + rate(theirs, lambda f, g: g >= k)) / 2
                    return out

                home, away = h["team"]["displayName"], a["team"]["displayName"]
                recent6 = probs(hr[:6], ar[:6])
                tot = lambda line: (rate(hr, lambda f, g: f + g > line) + rate(ar, lambda f, g: f + g > line)) / 2
                h_sc = (rate(hr, lambda f, g: f > 0) + rate(ar, lambda f, g: g > 0)) / 2
                a_sc = (rate(ar, lambda f, g: f > 0) + rate(hr, lambda f, g: g > 0)) / 2
                btts = h_sc * a_sc
                gpg = (sum(f + g for f, g in hr) / len(hr) + sum(f + g for f, g in ar) / len(ar)) / 2
                base = {"sport": key, "league": s["label"], "event": f"{away} at {home}", "home": home, "away": away,
                        "commence": ev["date"], "player": None, "book": "fanduel", "odds": None, "american": "",
                        "fair_p": None, "flags": [], "notes": [], "avg": gpg}
                ctx = f"{home} and {away} games average {gpg:.1f} goals ({len(hr)} and {len(ar)} league games)."
                opts = [
                    ("totals", "Over", 1.5, tot(1.5), "Over 1.5 goals"),
                    ("totals", "Under", 4.5, 1 - tot(4.5), "Under 4.5 goals"),
                    ("totals", "Over", 2.5, tot(2.5), "Over 2.5 goals"),
                    ("totals", "Under", 2.5, 1 - tot(2.5), "Under 2.5 goals"),
                    ("btts", "Yes", None, btts, "Both teams to score"),
                    ("btts", "No", None, 1 - btts, "Both teams to score: No"),
                ]
                # One team's goals: how often it scores k+, against how often the other side concedes k+.
                for side, mine, theirs in ((home, hr, ar), (away, ar, hr)):
                    for k in (1, 2):
                        pk = (rate(mine, lambda f, g: f >= k) + rate(theirs, lambda f, g: g >= k)) / 2
                        opts.append(("team_totals", side, k - 0.5, pk, f"{side} to score {k}+"))
                picks = []
                for market, side, point, p, label in opts:
                    q = {**base, "id": f"sg:{ev['id']}:{market}:{side}:{point}", "market": market, "team": side,
                         "point": point, "hit": p,
                         "selection": label if market == "team_totals" else f"{label} ({away} at {home})",
                         "reason": f"About {round(100 * p)}% from both teams' records this season. {ctx}"}
                    fd = next((c for c in cands if c["market"] == market and c.get("point") == point
                               and c["team"] == side and same_name(c["home"], home)), None)
                    if fd:
                        q.update(odds=fd["odds"], american=fd["american"])
                    else:
                        q["american"] = f"{round(100 * p)}%"
                    q["recent"] = recent6[(market, side, point)]
                    add_risk(q, risk_note(p, q["recent"], 6, "team"))
                    picks.append(q)
                # Rules from the Dec 27 backtest on every tracked league match this season (README).
                xg = {home: (sum(f for f, _ in hr) / len(hr) + sum(g for _, g in ar) / len(ar)) / 2,
                      away: (sum(f for f, _ in ar) / len(ar) + sum(g for _, g in hr) / len(hr)) / 2}

                def safe_ok(q):
                    if q["market"] == "totals" and q["point"] == 4.5:  # 91% (was 88%)
                        return q["hit"] >= 0.85 and q["recent"] >= 0.85
                    if q["market"] == "totals" and q["point"] == 1.5 and q["team"] == "Over":  # 90% (was 81%)
                        return q["hit"] >= 0.85 and q["recent"] >= 0.85 and gpg >= 3.2
                    if q["market"] == "team_totals" and q["point"] == 0.5:  # 93% (was 85%)
                        return q["hit"] >= 0.85 and xg[q["team"]] >= 2.2
                    return False

                def lead_ok(q):  # both teams to score and under 2.5 are out: 46% and too few
                    if q["market"] == "totals" and q["point"] == 2.5 and q["team"] == "Over":  # 75% (was 67%)
                        return q["hit"] >= 0.75 and q["recent"] >= 0.75 and gpg >= 3.2
                    if q["market"] == "team_totals" and q["point"] == 1.5:  # 75%
                        return q["hit"] >= 0.70 and xg[q["team"]] >= 2.0
                    if q["market"] == "team_totals" and q["point"] == 0.5:  # 87%
                        return q["hit"] >= 0.85 and xg[q["team"]] >= 1.8
                    return False
                sp = [q for q in picks if safe_ok(q)]
                lp = [q for q in picks if lead_ok(q) and not safe_ok(q)]
                if sp:
                    safe.append(max(sp, key=lambda q: q["hit"]))
                if lp:
                    leads.append(max(lp, key=lambda q: q["hit"]))
                cs_, cl_ = corner_picks(ev, key, s, cfg)
                corners_safe += [cs_] if cs_ else []
                corners_lead += [cl_] if cl_ else []
    t = cfg["tiers"]
    n = t["player_safe"].get("soccer_max_picks", 5)
    nc = cfg.get("corner_max_picks", 3)
    return (sorted(safe, key=lambda q: -q["hit"])[:n] + sorted(corners_safe, key=lambda q: -q["hit"])[:nc],
            sorted(leads, key=lambda q: -q["hit"])[:n] + sorted(corners_lead, key=lambda q: -q["hit"])[:nc])


_summary_cache = {}


def _match_stats(path, event_id):
    """{team id: {"corners": won corners, "shots": total shots}} for a finished match, from ESPN's
    match stats ({} if missing)."""
    key = (path, event_id)
    if key not in _summary_cache:
        out = {}
        try:
            for t in feeds.espn_summary(path, event_id)["boxscore"]["teams"]:
                st = {x["name"]: x.get("displayValue") for x in t.get("statistics", [])}
                if st.get("wonCorners") not in (None, "") and st.get("totalShots") not in (None, ""):
                    out[str(t["team"]["id"])] = {"corners": float(st["wonCorners"]), "shots": float(st["totalShots"])}
        except Exception:
            pass
        _summary_cache[key] = out if len(out) == 2 else {}
    return _summary_cache[key]


def _team_matches(path, team_id, n=40):
    """[(for, against)] corner and shot counts in a team's completed league matches, most recent
    first: [{"cf", "ca", "sf", "sa"}]."""
    try:
        d = feeds._get(f"{feeds.ESPN}/{path}/teams/{team_id}/schedule").json()
    except Exception:
        return []
    done = sorted(((e["date"], e["id"]) for e in d.get("events", [])
                   if e["competitions"][0]["status"]["type"].get("completed")), reverse=True)[:n]
    with ThreadPoolExecutor(8) as ex:
        stats = list(ex.map(lambda x: _match_stats(path, x[1]), done))
    rows = []
    for st in stats:
        me = st.get(str(team_id))
        other = next((v for k, v in st.items() if k != str(team_id)), None)
        if me and other:
            rows.append({"cf": me["corners"], "ca": other["corners"], "sf": me["shots"], "sa": other["shots"]})
    return rows


def shots_allowed(path, team_id, league_avg):
    """How many shots a team allows a match, against the league average (1.0 = average; at least 5
    matches, else 1.0)."""
    rows = _team_matches(path, team_id, 12)
    if len(rows) < 5 or not league_avg:
        return 1.0
    return sum(r["sa"] for r in rows) / len(rows) / league_avg


def corner_picks(ev, key, s, cfg):
    """(safe pick or None, lead pick or None) on total match corners for one game. Backtested on every
    tracked league match this season (Dec 27): safe needs both teams' last 8 matches and their whole
    season to clear the line 90%+ of the time, and each team's last 8 at 85%+ (88% hit, was 81%).
    Lead: 80%+ over the last 8, 75%+ this season, a line of 7.5-9.5, and both teams' corners for and
    against adding up to 2+ more than the line (76%, was 73%)."""
    comp = ev["competitions"][0]
    h = next(x for x in comp["competitors"] if x["homeAway"] == "home")
    a = next(x for x in comp["competitors"] if x["homeAway"] == "away")
    hs, as_ = _team_matches(s["espn"], h["team"]["id"]), _team_matches(s["espn"], a["team"]["id"])
    if len(hs) < 6 or len(as_) < 6:
        return None, None
    hc8, ac8 = [r["cf"] + r["ca"] for r in hs[:8]], [r["cf"] + r["ca"] for r in as_[:8]]
    hcs, acs = [r["cf"] + r["ca"] for r in hs], [r["cf"] + r["ca"] for r in as_]
    home, away = h["team"]["displayName"], a["team"]["displayName"]
    avg = (sum(hc8) / len(hc8) + sum(ac8) / len(ac8)) / 2
    mean = lambda rows, k: sum(r[k] for r in rows) / len(rows)
    exp = (mean(hs[:8], "cf") + mean(as_[:8], "ca")) / 2 + (mean(as_[:8], "cf") + mean(hs[:8], "ca")) / 2
    r_ = lambda v, line: sum(x > line for x in v) / len(v)

    def pick(line, prob, tag):
        recent = (r_(hc8[:4], line) + r_(ac8[:4], line)) / 2
        return add_risk({"id": f"sc:{ev['id']}:{tag}:{line}", "sport": key, "league": s["label"], "event": f"{away} at {home}",
                "home": home, "away": away, "commence": ev["date"], "player": None, "book": "fanduel",
                "odds": None, "american": f"{round(100 * prob)}%", "fair_p": None, "flags": [], "notes": [],
                "market": "totals_corners", "team": "Over", "point": line, "hit": prob, "avg": avg,
                "selection": f"Over {line:g} corners ({away} at {home})",
                "reason": f"About {round(100 * prob)}% from both teams' last {len(hc8)} and {len(ac8)} league matches "
                          f"({round(100 * (r_(hcs, line) + r_(acs, line)) / 2)}% all season). Their matches average {avg:.1f} corners; "
                          f"their corners for and against point to about {exp:.1f}.", "recent": recent},
                        risk_note(prob, recent, 4, "team").replace("this season", f"last {min(len(hc8), len(ac8))}"))
    safe_l, lead_l = [], []
    for line in [x + 0.5 for x in range(6, 13)]:
        p8 = (r_(hc8, line) + r_(ac8, line)) / 2
        ps = (r_(hcs, line) + r_(acs, line)) / 2
        if p8 >= 0.9 and ps >= 0.9 and min(r_(hc8, line), r_(ac8, line)) >= 0.85:
            safe_l.append((line, p8))
        elif p8 >= 0.8 and ps >= 0.75 and 7.5 <= line <= 9.5 and exp - line >= 2:
            lead_l.append((line, p8))
    return (pick(*max(safe_l), "safe") if safe_l else None,
            pick(*max(lead_l), "lead") if lead_l else None)
