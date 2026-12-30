"""Daily run: grade earlier cards, pull odds and injuries, build the card and the dashboard.

    python3 run.py                 # full run: every sport, today's card
    python3 run.py --group main    # 10am run: NBA, NFL and UFC for today, plus the all-sports slips
    python3 run.py --group soccer  # 10pm run: tomorrow's soccer section, the night before
    python3 run.py --group main --date 2026-12-20  # a set day's card, e.g. tomorrow's the night before
    python3 run.py --list 2026-12-20  # every pick with its id, for the news check (no credits)
    python3 run.py --no-odds       # grade and rebuild the dashboard only (spends no API credits)
"""
import datetime as dt
import json
import pathlib
import sys
from zoneinfo import ZoneInfo

from sb import feeds, grade, model, dashboard, players, leagues, models

ROOT = pathlib.Path(__file__).parent
DATA = ROOT / "data" / "cards"
CLAUDE = ROOT / "data" / "claude"
CFG = json.loads((ROOT / "config.json").read_text())
TZ = ZoneInfo(CFG["timezone"])
DATE = sys.argv[sys.argv.index("--date") + 1] if "--date" in sys.argv else None  # --date YYYY-MM-DD


def load_days():
    return [json.loads(f.read_text()) for f in sorted(DATA.glob("*.json"))]


def save_day(day):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f'{day["date"]}.json').write_text(json.dumps(day, indent=1))


def window(group="all", date=None):
    """The card's date and its games: from now until 6am tomorrow, local time. The soccer run at
    10pm builds tomorrow's card instead: tomorrow's games, midnight to midnight."""
    now = dt.datetime.now(TZ)
    if date:  # build a set day's card (e.g. tomorrow's, the night before): its games from now on
        day = dt.date.fromisoformat(date)
        stop = dt.time(0) if group == "soccer" else dt.time(6)
        return day, max(now, dt.datetime.combine(day, dt.time(0), TZ)), dt.datetime.combine(day + dt.timedelta(days=1), stop, TZ)
    if group == "soccer":
        day = now.date() + dt.timedelta(days=1)
        return day, dt.datetime.combine(day, dt.time(0), TZ), dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), TZ)
    return now.date(), now, dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(6), TZ)


def in_group(key, group):
    return group == "all" or (group == "soccer") == key.startswith("soccer")


POOL_MARKETS = ("h2h", "double_chance", "spreads", "totals")


def three_parlays(cands, t):
    """Safe, banker and Hail Mary, with no game in all three: one upset can sink two slips, not three."""
    safe, banker = model.parlay(cands, t["safe"]), model.parlay(cands, t["banker"])
    used = {}
    for par in (safe, banker):
        for leg in (par or {}).get("legs", []):
            ev = leg.split(":")[0]
            used[ev] = used.get(ev, 0) + 1
    # Soccer stat legs carried from last night's card (ids "sc:..."/"ps:...") have no event_id;
    # they never join these slips, so key them by their id prefix.
    rest = [c for c in cands if used.get(c.get("event_id") or c["id"].split(":")[0], 0) < 2]
    return safe, banker, model.parlay(rest, t["hailmary"])


def experiment(day):
    """The no-repeat experiment (config "experiment"): on these card dates no pick goes on more than one
    slip, so one upset sinks one slip, not five."""
    e = CFG.get("experiment") or {}
    return bool(e) and e["start"] <= day.isoformat() <= e["end"]


def slip_legs(card):
    """Every pick id already on one of a saved card's slips (straights and player lists included)."""
    out = set()
    for st in [card.get("tiers") or {}] + list((card.get("sports") or {}).values()):
        for k, v in st.items():
            if k in ("predictions", "claude", "props") or not v:
                continue
            out |= set(v["legs"] if isinstance(v, dict) else v)
    return out


def ufc_names(start, end):
    """Fighters on ESPN's UFC cards in the window, to keep UFC fights and drop other MMA promotions."""
    names = []
    d = start.date()
    while d <= end.date():
        for ev in feeds.espn_scoreboard("mma/ufc", d.strftime("%Y%m%d")):
            for comp in ev.get("competitions", []):
                names += [x["athlete"]["displayName"] for x in comp["competitors"] if x.get("athlete")]
        d += dt.timedelta(days=1)
    return names


SPORT_GROUPS = [("NBA", "basketball_nba"), ("Soccer", "soccer"), ("NFL", "americanfootball"), ("UFC", "mma")]


def build_card(group="all", old=None):
    """group: "all", "main" (every sport but soccer) or "soccer". old: the card already saved for that
    date, whose soccer legs (from the night before) can join the all-sports slips if not started yet."""
    day, start, end = window(group, DATE)
    log = []
    credits = feeds.odds_credits()
    log.append(f"Odds API credits left this month: {credits}")
    books = CFG["my_books"] + CFG["sharp_books"] + CFG["reference_books"]
    cands = []
    ufc = None
    for key, s in CFG["sports"].items():
        if not in_group(key, group):
            continue
        events = [e for e in feeds.odds_events(key)
                  if start <= dt.datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) <= end]
        if key.startswith("mma"):
            ufc = ufc if ufc is not None else ufc_names(start, end)
            events = [e for e in events if any(model.same_name(e["home_team"], n) for n in ufc)]
        if key.startswith("soccer"):  # only the chosen teams' games in leagues that set "teams" or "top"
            events = [e for e in events if leagues.game_ok(key, e["home_team"], e["away_team"], CFG)]
        if not events:
            continue
        if credits - len(s["markets"]) < CFG["min_api_credits"]:
            log.append(f"Skipped {s['label']}: keeping the last {CFG['min_api_credits']} credits in reserve")
            continue
        ids = {e["id"] for e in events}
        data = [e for e in feeds.odds(key, s["markets"], books) if e["id"] in ids]
        credits = feeds.credits_left
        n = 0
        for e in data:
            c = model.candidates(e, CFG, key)
            cands += c
            n += bool(c)
        log.append(f"{s['label']}: {len(events)} games in window, {n} priced at FanDuel")
        pr = s.get("props")
        if pr and data:
            # Featured games: the ones with the highest FanDuel total, where scoring props are deepest.
            def total_line(e):
                return max((o.get("point", 0) for b in e["bookmakers"] if b["key"] in CFG["my_books"]
                            for m in b["markets"] if m["key"] == "totals" for o in m["outcomes"]), default=0)
            got = 0
            for e in sorted(data, key=total_line, reverse=True)[:pr["games"]]:
                if credits - len(pr["markets"]) < CFG["min_api_credits"]:
                    log.append("Skipped player props: keeping credits in reserve")
                    break
                ev = feeds.event_odds(key, e["id"], pr["markets"], books)
                credits = feeds.credits_left
                c = [x for x in model.candidates(ev, CFG, key) if x["market"].startswith("player_")]
                cands += c
                got += len(c)
            log.append(f"{s['label']} player props: {got} lines priced at FanDuel in {min(pr['games'], len(data))} games")

    # Soccer moneylines 6-10% below fair (12% for Barcelona, Real Madrid, Bayern): try win or draw instead.
    swaps = model.win_or_draw_needed(cands)
    added, spent = 0, 0
    for c, draw_p in swaps:
        if spent >= CFG.get("win_or_draw_credits", 4) or credits - 1 < CFG["min_api_credits"]:
            log.append("Win or draw: credit cap reached, the rest skipped")
            break
        try:
            ev = feeds.event_odds(c["sport"], c["event_id"], ["double_chance"], CFG["my_books"])
        except Exception:
            continue
        spent += 1
        credits = feeds.credits_left
        price = next((o["price"] for b in ev.get("bookmakers", []) if b["key"] in CFG["my_books"]
                      for m in b["markets"] if m["key"] == "double_chance" for o in m["outcomes"]
                      if model.sim(o["name"], f'{c["team"]} or Draw') > 0.6), None)
        if price:
            cands.append(model.win_or_draw_cand(c, draw_p, price))
            added += 1
    if swaps:
        log.append(f"Win or draw: {len(swaps)} soccer moneylines 6-10% below fair, {added} priced at FanDuel ({spent} credits)")
    sports_in = {c["sport"] for c in cands}
    espn_inj = {k: feeds.espn_injuries(s["espn"]) for k, s in CFG["sports"].items() if s.get("injuries") and k in sports_in}
    soc_inj = feeds.soccer_injuries(start.date().isoformat()) if any(c["sport"].startswith("soccer") for c in cands) else {}
    model.apply_injuries(cands, espn_inj, soc_inj, feeds.player_impact,
                         {k: s["espn"] for k, s in CFG["sports"].items()})

    t = CFG["tiers"]
    by_id = {c["id"]: c for c in cands}
    # Soccer legs priced at last night's 10pm run that haven't kicked off: they can join today's
    # all-sports slips, with a note to check FanDuel's current price.
    soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=15)
    pool = [] if group == "soccer" or not old else [
        {**c, "notes": ["Price from last night's 10pm soccer run: check FanDuel's current price."] + list(c.get("notes", []))}
        for c in old.get("pool", [])
        if dt.datetime.fromisoformat(c["commence"].replace("Z", "+00:00")) > soon]
    top = cands + [c for c in pool if not c["id"].startswith(("ps:", "pl:"))]
    top_ps = [c for c in pool if c["id"].startswith("ps:")]
    top_pl = [c for c in pool if c["id"].startswith("pl:")]
    for c in pool:
        by_id[c["id"]] = c
    if pool:
        log.append(f"All-sports slips: {len(pool)} soccer legs from last night's run still to kick off")
    top_slips = group != "soccer"
    # No-repeat experiment: each pick goes on one slip only, best-performing slips first.
    exp = experiment(day)
    taken = slip_legs(old) if exp and old else set()
    if exp:
        log.append(f"No-repeat experiment ({CFG['experiment']['start']} to {CFG['experiment']['end']}): every pick is on one slip only")

    def free(pool):
        return [c for c in pool if c["id"] not in taken] if exp else pool

    def mark(slip):
        if exp and slip:
            taken.update(slip["legs"] if isinstance(slip, dict) else slip)
        return slip

    if exp and top_slips:  # banker (8-2) first, then safe, then Hail Mary, each from what's left
        banker = mark(model.parlay(free(top), t["banker"]))
        safe = mark(model.parlay(free(top), t["safe"]))
        hail = mark(model.parlay(free(top), t["hailmary"]))
    else:
        safe, banker, hail = three_parlays(top, t) if top_slips else (None, None, None)
    tiers = {
        "safe": safe,
        "banker": banker,
        "hailmary": hail,
        "straight": [],
        "value": [],
        "props": model.props(cands, t["props"]),
    }
    # Player picks from ESPN game logs (NBA and soccer): free, so they run even when odds credits are low.
    ps, pl = [], []
    if "basketball_nba" in CFG["sports"] and in_group("basketball_nba", group):
        win = {c["team"]: c["fair_p"] for c in cands if c["market"] == "h2h" and c["sport"] == "basketball_nba"}
        try:
            s_, l_ = players.build(start, end, win, CFG)
        except Exception as e:
            s_, l_ = [], []
            log.append(f"NBA player picks skipped: {e}")
        else:
            log.append(f"NBA player picks from game logs: {len(s_)} safe, {len(l_)} leads "
                       f"({sum(bool(p.get('warning')) for p in s_ + l_)} with a warning)")
        ps, pl = ps + s_, pl + l_
    if group != "main" and any(k.startswith("soccer") for k in CFG["sports"]):
        try:
            s_, l_ = players.build_soccer(start, end, CFG)
            gp = players.Pricer(CFG, CFG.get("goal_price_credits", 4))
            l_ = [p for p in l_ if not p.get("value_check")] + players.scorer_value(
                [p for p in l_ if p.get("value_check")], CFG, gp, log)
        except Exception as e:
            s_, l_ = [], []
            log.append(f"Soccer player picks skipped: {e}")
        else:
            log.append(f"Soccer player picks from game logs: {len(s_)} safe, {len(l_)} leads")
        ps, pl = ps + s_, pl + l_
        try:
            s_, l_ = players.build_soccer_games(start, end, CFG, cands)
        except Exception as e:
            s_, l_ = [], []
            log.append(f"Soccer goals picks skipped: {e}")
        else:
            log.append(f"Soccer goals picks from team results: {len(s_)} safe, {len(l_)} leads")
        ps, pl = ps + s_, pl + l_
    if feeds.soccer_injury_error:
        log.append(f"Soccer injury feed unavailable ({feeds.soccer_injury_error}): injured players are not filtered out, check team news")
    for p in ps + pl:
        by_id[p["id"]] = p
    # One section per sport with every slip type; the top keeps the mixed-sport safe, banker and Hail Mary.
    # Combo player legs are priced at FanDuel (a few credits a day, capped, never past the reserve).
    # Each run gets its own share: the night soccer run and the 10am run together spend what one run did.
    budget = CFG.get("combo_price_credits", 6)
    if group != "all":
        budget = CFG.get("combo_price_credits_by_run", {}).get(group, budget)
    extra = spare_credits(credits, group)
    if extra:
        log.append(f"Spare credits this month: up to {extra} more today to price player legs at FanDuel")
    pricer = players.Pricer(CFG, budget + extra)
    sports, all_repriced = {}, {}
    for label, prefix in SPORT_GROUPS:
        gc = [c for c in cands if c["sport"].startswith(prefix)]
        gps = [p for p in ps if p["sport"].startswith(prefix)]
        gpl = [p for p in pl if p["sport"].startswith(prefix)]
        if not (gc or gps or gpl):
            continue
        if exp:  # order: sport banker, safe, Hail Mary, straights, value, player singles, then combos
            g_banker = mark(model.parlay(free(gc), t["banker"]))
            g_safe = mark(model.parlay(free(gc), t["safe"]))
            g_hail = mark(model.parlay(free(gc), t["hailmary"]))
            g_str = mark(model.straights(free(gc), t["straight"]))
            g_val = mark(model.value(free(gc), t["value"]))
            g_ps = mark([p["id"] for p in free(gps)])
            g_pl = mark([p["id"] for p in free(gpl)])
        else:
            g_safe, g_banker, g_hail = three_parlays(gc, t)
            g_str, g_val = model.straights(gc, t["straight"]), model.value(gc, t["value"])
            g_ps, g_pl = [p["id"] for p in gps], [p["id"] for p in gpl]
        warned = [i for i in g_ps + g_pl if by_id[i].get("warning")]  # own section, own record, not in the units
        g_ps = [i for i in g_ps if i not in warned]
        g_pl = [i for i in g_pl if i not in warned]
        st = {
            "warned": warned,
            "safe": g_safe,
            "banker": g_banker,
            "hailmary": g_hail,
            "straight": g_str,
            "value": g_val,
            "player_safe": g_ps,
            "player_lead": g_pl,
        }
        if prefix == "basketball_nba":
            st["predictions"] = model.predictions(gc)
        calm = lambda rows: [p for p in rows if not p.get("warning")]  # warned picks stay out of parlays
        st["combo_safe"], st["combo_value"], repriced = players.combos(free(gc), calm(free(gps)), calm(free(gpl)), CFG, pricer)
        mark(st["combo_safe"]), mark(st["combo_value"])
        all_repriced.update(repriced)
        for q in repriced.values():
            by_id[q["id"]] = q  # the standalone lists show the FanDuel line and price too
        sports[label] = st
    # Profit parlay: only legs FanDuel prices above their chance, across all sports. Reuses the combo
    # prices and may price a few more player legs (profit_price_credits a day, never past the reserve).
    # The soccer run builds no all-sports slips: they come with the 10am run.
    if top_slips:
        pricer.budget += CFG.get("profit_price_credits", 2)
        rep = {**{c["id"]: c for c in top_ps + top_pl if c.get("odds")}, **all_repriced}
        tiers["profit"] = mark(players.profit_parlay(free(top), [p for p in free(ps + top_ps) if not p.get("warning")],
                                                     [p for p in free(pl + top_pl) if not p.get("warning")], CFG, pricer, rep))
        all_repriced.update(rep)
        if not tiers["profit"]:
            log.append("Profit parlay: fewer than 2 legs priced above their chance today")
    else:
        tiers["profit"] = None
    for q in all_repriced.values():
        by_id[q["id"]] = q
    # Singles are tracked once each, from the sport sections.
    for k in ("straight", "value", "player_safe", "player_lead", "warned"):
        tiers[k] = [i for st in sports.values() for i in st.get(k, [])]
    if pricer.spent:
        log.append(f"Combo and profit parlays: {pricer.spent} credits to price player legs at FanDuel")
    credits = feeds.credits_left if feeds.credits_left is not None else credits
    used = set(tiers["straight"]) | set(tiers["value"]) | set(tiers["props"])
    used |= set(tiers.get("player_safe", [])) | set(tiers.get("player_lead", [])) | set(tiers.get("warned", []))
    for st in sports.values():
        used |= set(st.get("predictions", []))
    for st in [tiers] + list(sports.values()):
        for k in ("safe", "banker", "hailmary", "profit", "combo_safe", "combo_value"):
            if st.get(k):
                used |= set(st[k]["legs"])
    board = sorted((c for c in cands if c["market"] == "h2h"), key=lambda c: -c["fair_p"])[:40]
    # Soccer legs the 10am run can still use in the all-sports slips: game prices and FanDuel-priced picks.
    new_pool = [] if group != "soccer" else (
        [c for c in cands if c["market"] in POOL_MARKETS and c.get("odds")]
        + [q for q in all_repriced.values() if q.get("odds")]
        + [p for p in ps + pl if p.get("odds") and p["id"] not in all_repriced])
    return {
        "date": day.isoformat(),
        "pool": new_pool,
        "built": [group],
        "experiment": "no_repeat" if exp else None,
        "generated_at": dt.datetime.now(TZ).isoformat(timespec="minutes"),
        "credits_left": credits,
        "log": log,
        "picks": {i: by_id[i] for i in used},
        "board": [{k: c[k] for k in ("league", "event", "selection", "american", "fair_p", "ev", "commence")} for c in board],
        "tiers": tiers,
        "sports": sports,
    }


def spare_credits(credits, group):
    """Extra pricing credits for this run: what's left this month after the reserve and a normal day's
    spend for every remaining day, spread evenly over those days. Never more than max_extra_pricing a
    day, and the Pricer still stops at the reserve. Assumes the quota resets on the 1st; if it resets
    later, the reserve guard still keeps the plan from going over."""
    today = dt.datetime.now(TZ).date()
    nxt = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    days_left = (nxt - today).days
    spare = credits - CFG["min_api_credits"] - CFG.get("daily_base_credits", 22) * days_left
    if spare <= 0:
        return 0
    share = {"main": 2 / 3, "soccer": 1 / 3}.get(group, 1)
    return min(int(spare / days_left * share), CFG.get("max_extra_pricing", 10))


def apply_review(day):
    """News and matchup check from the daily session (data/review/<date>.json): "drop" picks the news or
    the matchup turned against, "caution" adds Claude's reasoning under a pick that stays on the card.
    A dropped pick stays on the card, marked, and out of the units; a parlay with a dropped leg too."""
    f = ROOT / "data" / "review" / f'{day["date"]}.json'
    if not f.exists():
        return False
    changed = False
    for r in json.loads(f.read_text()):
        p = day["picks"].get(r.get("id", ""))
        if p and r.get("action") == "caution":  # Claude's read of the matchup: shown under the pick, still bet
            note = f'Caution (Claude\'s read): {r.get("reason", "")}'.strip()
            if note not in p.setdefault("notes", []):
                p["notes"].append(note)
                p["caution"] = True
                changed = True
            continue
        if not p or r.get("action") != "drop" or p.get("dropped"):
            continue
        p["dropped"] = True
        p["not_bet"] = f'Dropped after news check: {r.get("reason", "")}'.strip()
        changed = True
    if changed:
        dropped = {i for i, p in day["picks"].items() if p.get("dropped")}
        slips = [day["tiers"]] + list((day.get("sports") or {}).values())
        for st in slips:
            for k in ("safe", "banker", "hailmary", "profit", "combo_safe", "combo_value"):
                par = st.get(k)
                if par and dropped & set(par["legs"]):
                    par["dropped"] = "A leg was dropped after the news check: skip this slip or swap that leg."
    return changed


def list_picks(date):
    """Every pick on a day's card with its id, for the daily news check."""
    f = DATA / f"{date}.json"
    day = json.loads(f.read_text())
    seen = set()
    for i, p in sorted(day["picks"].items(), key=lambda x: x[1]["commence"]):
        if i in seen:
            continue
        seen.add(i)
        bits = [i, p["league"], p["event"], p["commence"], p["selection"], str(p.get("american"))]
        if p.get("warning"):
            bits.append(f"WARNING: {p['warning']} Keep it only if the matchup review says it's strong; else drop it")
        bits += [f"flag: {x}" for x in p.get("flags", [])] + [f"note: {x}" for x in p.get("notes", [])]
        print(" | ".join(bits))


def merge_cards(old, new):
    """Join a run's card into the one already saved for that date. A sport section or slip already
    on the card stays as it was (picks never change once published); new ones are added."""
    if not old:
        return new
    card = {**new, "picks": {**new["picks"], **old["picks"]}}
    for pid, p in new["picks"].items():  # a soccer leg reused at 10am keeps its "check the price" note
        extra = [n for n in p.get("notes", []) if n not in card["picks"][pid].get("notes", [])]
        if extra:
            card["picks"][pid] = {**card["picks"][pid], "notes": extra + list(card["picks"][pid].get("notes", []))}
    card["sports"] = {**new.get("sports", {}), **(old.get("sports") or {})}
    tiers = {**new["tiers"]}
    for k, v in (old.get("tiers") or {}).items():
        if v:
            tiers[k] = v
    for k in ("straight", "value", "player_safe", "player_lead", "warned"):
        tiers[k] = list(dict.fromkeys((old["tiers"].get(k) or []) + (new["tiers"].get(k) or [])))
    card["tiers"] = tiers
    card["pool"] = list({c["id"]: c for c in (old.get("pool") or []) + new.get("pool", [])}.values())
    card["built"] = list(dict.fromkeys((old.get("built") or ["all"]) + new["built"]))
    card["board"] = list({b["selection"] + b["event"]: b for b in (old.get("board") or []) + new["board"]}.values())
    card["log"] = (old.get("log") or []) + new["log"]
    return card


def american_to_decimal(a):
    a = float(str(a).replace("+", ""))
    return round(1 + (a / 100 if a > 0 else 100 / -a), 4)


def merge_claude(day):
    """Adds Claude's judgment picks from data/claude/<date>.json (written by the daily session) to the card."""
    f = CLAUDE / f'{day["date"]}.json'
    if not f.exists():
        return False
    ids = []
    for n, c in enumerate(json.loads(f.read_text())):
        pid = f'claude:{n}:{c["selection"]}'
        old = day["picks"].get(pid, {})
        sport = c["sport"]
        day["picks"][pid] = {**c, "id": pid, "league": CFG["sports"][sport]["label"],
                             "odds": american_to_decimal(c["american"]), "flags": c.get("flags", []),
                             "result": old.get("result")}
        ids.append(pid)
    day["tiers"]["claude"] = ids
    return True


def compare():
    """The no-repeat experiment against the normal cards that follow it (config "experiment")."""
    e = CFG["experiment"]
    periods = {"No repeats (" + e["start"] + " to " + e["end"] + ")": (e["start"], e["end"]),
               "Normal (" + e["compare_with"][0] + " to " + e["compare_with"][1] + ")": tuple(e["compare_with"])}
    for name, (a, b) in periods.items():
        rows = {}
        n_days = 0
        for day in load_days():
            if not a <= day["date"] <= b:
                continue
            n_days += 1
            for x in grade.bets(day, CFG):
                if x["result"] not in ("W", "L", "P"):
                    continue
                grp = ("tiny" if x["tier"] in dashboard.TINY else "player" if x["tier"] in dashboard.UNPRICED else "main")
                r = rows.setdefault(grp, [0, 0, 0.0, 0])
                r[0 if x["result"] == "W" else 1] += x["result"] != "P"
                r[2] += x["profit"] or 0
                r[3] += 1
        print(f"\n{name}: {n_days} days")
        for grp, (w, l, u, n) in rows.items():
            print(f"  {grp:7} {w}-{l}  {u:+.2f}u on {n} bets ({u / max(n, 1):+.1%} a bet)")


def warned_report(days):
    rows = [b for d in days for b in grade.warned_bets(d, CFG) if b["result"] in ("W", "L", "P")]
    w, l = sum(b["result"] == "W" for b in rows), sum(b["result"] == "L" for b in rows)
    u = sum(b["profit"] or 0 for b in rows)
    print(f"\nWarned picks (separate, not in any model or the units): {w}-{l}, {u:+.2f}u on {len(rows)} bets")


def compare_models():
    """`--models [from] [to]`: the original, no-repeat and value models (sb/models.py), real prices only.
    With no dates: all dates, the no-repeat cards and the normal cards after them."""
    i = sys.argv.index("--models")
    args = [a for a in sys.argv[i + 1:i + 3] if not a.startswith("--")]
    days = load_days()
    pers = [(f"{args[0]} to {args[1] if len(args) > 1 else 'today'}", args[0], args[1] if len(args) > 1 else None)] if args else models.periods(CFG)
    names = {"original": "Original", "no_repeat": "No repeat", "value": "Value"}
    for name, a, b in pers:
        print(f"\n{name} (real book prices only)")
        for m, r in models.compare(days, CFG, a, b).items():
            if not r["bets"]:
                print(f"  {names[m]:9} no bets" + (" (these cards were built without repeats)" if m == "original" and a and models.in_experiment(a, CFG) else ""))
                continue
            clv = f"{r['clv']:+.1%} on {r['clv_n']} moneylines" if r["clv"] is not None else "none yet"
            print(f"  {names[m]:9} {r['w']}-{r['l']} on {r['bets']} bets  {r['units']:+.2f}u  {r['per_bet']:+.3f}u a bet  "
                  f"{r['per_day']:+.2f}u a day over {r['days']} days  worst day {r['worst_day']:+.2f}u  closing line value {clv}")
    warned_report(days)


def main():
    if "--models" in sys.argv:
        compare_models()
        return
    if "--compare" in sys.argv:
        compare()
        return
    if "--list" in sys.argv:
        list_picks(sys.argv[sys.argv.index("--list") + 1])
        return
    cache = {}
    days = load_days()
    for day in days:
        if grade.grade_day(day, CFG, cache):
            save_day(day)
    if "--no-odds" not in sys.argv:
        group = sys.argv[sys.argv.index("--group") + 1] if "--group" in sys.argv else "all"
        assert group in ("all", "main", "soccer"), "--group is all, main or soccer"
        day = window(group, DATE)[0].isoformat()
        old = next((d for d in days if d["date"] == day), None)
        card = merge_cards(old, build_card(group, old))
        save_day(card)
        days = load_days()
        print("\n".join(card["log"]))
    for day in days:
        if merge_claude(day) | apply_review(day):
            save_day(day)
    dashboard.build(days, CFG, ROOT / "docs" / "index.html")
    print("Dashboard written to docs/index.html")


if __name__ == "__main__":
    main()
