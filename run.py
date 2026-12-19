"""Daily run: grade yesterday's card, pull today's odds and injuries, build today's card and the dashboard.

    python3 run.py            # full run
    python3 run.py --no-odds  # grade and rebuild the dashboard only (spends no API credits)
"""
import datetime as dt
import json
import pathlib
import sys
from zoneinfo import ZoneInfo

from sb import feeds, grade, model, dashboard, players, leagues

ROOT = pathlib.Path(__file__).parent
DATA = ROOT / "data" / "cards"
CLAUDE = ROOT / "data" / "claude"
CFG = json.loads((ROOT / "config.json").read_text())
TZ = ZoneInfo(CFG["timezone"])


def load_days():
    return [json.loads(f.read_text()) for f in sorted(DATA.glob("*.json"))]


def save_day(day):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f'{day["date"]}.json').write_text(json.dumps(day, indent=1))


def window():
    """Games starting from now until 6am tomorrow, local time."""
    now = dt.datetime.now(TZ)
    end = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(6), TZ)
    return now, end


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


def build_card():
    start, end = window()
    log = []
    credits = feeds.odds_credits()
    log.append(f"Odds API credits left this month: {credits}")
    books = CFG["my_books"] + CFG["sharp_books"] + CFG["reference_books"]
    cands = []
    ufc = None
    for key, s in CFG["sports"].items():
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
    tiers = {
        "safe": model.parlay(cands, t["safe"]),
        "banker": model.parlay(cands, t["banker"]),
        "hailmary": model.parlay(cands, t["hailmary"]),
        "straight": model.straights(cands, t["straight"]),
        "value": model.value(cands, t["value"]),
        "props": model.props(cands, t["props"]),
    }
    by_id = {c["id"]: c for c in cands}
    # Player picks from ESPN game logs (NBA and soccer): free, so they run even when odds credits are low.
    ps, pl = [], []
    if "basketball_nba" in CFG["sports"]:
        win = {c["team"]: c["fair_p"] for c in cands if c["market"] == "h2h" and c["sport"] == "basketball_nba"}
        try:
            s_, l_ = players.build(start, end, win, CFG)
        except Exception as e:
            s_, l_ = [], []
            log.append(f"NBA player picks skipped: {e}")
        else:
            log.append(f"NBA player picks from game logs: {len(s_)} safe, {len(l_)} leads")
        ps, pl = ps + s_, pl + l_
    if any(k.startswith("soccer") for k in CFG["sports"]):
        try:
            s_, l_ = players.build_soccer(start, end, CFG)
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
    for p in ps + pl:
        by_id[p["id"]] = p
    # One section per sport with every slip type; the top keeps the mixed-sport safe, banker and Hail Mary.
    # Combo player legs are priced at FanDuel (a few credits a day, capped, never past the reserve).
    pricer = players.Pricer(CFG, CFG.get("combo_price_credits", 6))
    sports, all_repriced = {}, {}
    for label, prefix in SPORT_GROUPS:
        gc = [c for c in cands if c["sport"].startswith(prefix)]
        gps = [p for p in ps if p["sport"].startswith(prefix)]
        gpl = [p for p in pl if p["sport"].startswith(prefix)]
        if not (gc or gps or gpl):
            continue
        st = {
            "safe": model.parlay(gc, t["safe"]),
            "banker": model.parlay(gc, t["banker"]),
            "hailmary": model.parlay(gc, t["hailmary"]),
            "straight": model.straights(gc, t["straight"]),
            "value": model.value(gc, t["value"]),
            "player_safe": [p["id"] for p in gps],
            "player_lead": [p["id"] for p in gpl],
        }
        st["combo_safe"], st["combo_value"], repriced = players.combos(gc, gps, gpl, CFG, pricer)
        all_repriced.update(repriced)
        for q in repriced.values():
            by_id[q["id"]] = q  # the standalone lists show the FanDuel line and price too
        sports[label] = st
    # Profit parlay: only legs FanDuel prices above their chance, across all sports. Reuses the combo
    # prices and may price a few more player legs (profit_price_credits a day, never past the reserve).
    pricer.budget += CFG.get("profit_price_credits", 2)
    tiers["profit"] = players.profit_parlay(cands, ps, pl, CFG, pricer, all_repriced)
    for q in all_repriced.values():
        by_id[q["id"]] = q
    if not tiers["profit"]:
        log.append("Profit parlay: fewer than 2 legs priced above their chance today")
    # Singles are tracked once each, from the sport sections.
    for k in ("straight", "value", "player_safe", "player_lead"):
        tiers[k] = [i for st in sports.values() for i in st[k]]
    if pricer.spent:
        log.append(f"Combo and profit parlays: {pricer.spent} credits to price player legs at FanDuel")
    credits = feeds.credits_left if feeds.credits_left is not None else credits
    used = set(tiers["straight"]) | set(tiers["value"]) | set(tiers["props"])
    used |= set(tiers.get("player_safe", [])) | set(tiers.get("player_lead", []))
    for st in [tiers] + list(sports.values()):
        for k in ("safe", "banker", "hailmary", "profit", "combo_safe", "combo_value"):
            if st.get(k):
                used |= set(st[k]["legs"])
    board = sorted((c for c in cands if c["market"] == "h2h"), key=lambda c: -c["fair_p"])[:40]
    return {
        "date": start.date().isoformat(),
        "generated_at": dt.datetime.now(TZ).isoformat(timespec="minutes"),
        "credits_left": credits,
        "log": log,
        "picks": {i: by_id[i] for i in used},
        "board": [{k: c[k] for k in ("league", "event", "selection", "american", "fair_p", "ev", "commence")} for c in board],
        "tiers": tiers,
        "sports": sports,
    }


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


def main():
    cache = {}
    days = load_days()
    for day in days:
        if grade.grade_day(day, CFG, cache):
            save_day(day)
    if "--no-odds" not in sys.argv:
        today = dt.datetime.now(TZ).date().isoformat()
        old = next((d for d in days if d["date"] == today), None)
        card = build_card()
        if old:  # re-run on the same day: keep earlier picks and their results, add new ones
            card["picks"] = {**card["picks"], **old["picks"]}
            if any(old["tiers"].values()):
                card["tiers"] = old["tiers"]
                card["sports"] = old.get("sports", card["sports"])
        save_day(card)
        days = load_days()
        print("\n".join(card["log"]))
    for day in days:
        if merge_claude(day):
            save_day(day)
    dashboard.build(days, CFG, ROOT / "docs" / "index.html")
    print("Dashboard written to docs/index.html")


if __name__ == "__main__":
    main()
