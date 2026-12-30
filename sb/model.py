"""Pricing model: sharp no-vig fair probabilities, FanDuel expected value, and the daily tiers.

The fair probability of an outcome is the average no-vig probability at the sharp books
(Pinnacle, Betfair exchange). Those markets take the biggest bets and are the hardest to beat,
so their prices are the best free estimate of the true chance. A bet has value when the price at
your book is longer than the fair price.
"""
import math
import re
import unicodedata

INJURY_FLAGS = ("questionable", "doubtful", "day-to-day", "gtd")


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", s.replace("&", "and")).split()


STOP = {"fc", "cf", "ac", "afc", "sc", "de", "the", "and", "cd", "ud", "sd", "ssc", "as", "club"}


def sim(a, b):
    """Name similarity across feeds, 0..1 ("Brighton & Hove Albion" = "Brighton and Hove Albion" = 1,
    "Los Angeles Lakers" vs "Los Angeles Clippers" = 0.5, "Manchester United" vs "Manchester City" = 0.33)."""
    ta, tb = norm(a), norm(b)
    if not ta or not tb:
        return 0.0
    ja, jb = " ".join(ta), " ".join(tb)
    if ja == jb:
        return 1.0
    if f" {ja} " in f" {jb} " or f" {jb} " in f" {ja} ":
        return 0.9
    sa, sb = set(ta) - STOP, set(tb) - STOP
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def same_name(a, b):
    return sim(a, b) > 0.5


def best_match(name, options, floor=0.34):
    """The option most like name, or None."""
    best = max(options, key=lambda o: sim(name, o), default=None)
    return best if best is not None and sim(name, best) >= floor else None


def american(d):
    if d is None or d <= 1:
        return ""
    return f"+{round((d - 1) * 100)}" if d >= 2 else f"-{round(100 / (d - 1))}"


def _same_line(mkey, x, o):
    """Outcomes priced against each other: same player and line (spreads: the mirrored line)."""
    if mkey == "h2h":
        return True
    if x.get("description") != o.get("description"):
        return False
    if mkey == "spreads":
        return abs(x.get("point", 0)) == abs(o.get("point", 0))
    return x.get("point") == o.get("point")


def _book_prob(book, mkey, o):
    """One book's no-vig probability for outcome o, or None if it doesn't price the same line."""
    for m in book.get("markets", []):
        if m["key"] != mkey:
            continue
        outs = [x for x in m["outcomes"] if _same_line(mkey, x, o)]
        me = [x for x in outs if x["name"] == o["name"] and x.get("point") == o.get("point")]
        if len(outs) < 2 or not me:
            return None
        return (1 / me[0]["price"]) / sum(1 / x["price"] for x in outs)
    return None


def _label(mkey, o):
    if mkey == "h2h":
        return o["name"]
    if mkey == "spreads":
        return f'{o["name"]} {o["point"]:+g}'
    if mkey == "totals":
        return f'{o["name"]} {o["point"]:g}'
    stat = mkey.replace("player_", "")
    return f'{o.get("description", "")} {o["name"].lower()} {o["point"]:g} {stat}'


def candidates(event, cfg, sport_key):
    """Every FanDuel-priced outcome of one event with its fair probability and EV."""
    books = {b["key"]: b for b in event.get("bookmakers", [])}
    mine = [books[k] for k in cfg["my_books"] if k in books]
    out = []
    for my in mine:
        for m in my.get("markets", []):
            for o in m["outcomes"]:
                sharp = [p for k in cfg["sharp_books"] if k in books
                         for p in [_book_prob(books[k], m["key"], o)] if p]
                ref = [p for k in cfg["reference_books"] + cfg["my_books"] if k in books
                       for p in [_book_prob(books[k], m["key"], o)] if p]
                if m["key"].startswith("player_"):
                    # No exchange prices props: use every other book's no-vig price, not FanDuel's own.
                    probs = sharp + [p for k in cfg["reference_books"] if k in books
                                     for p in [_book_prob(books[k], m["key"], o)] if p]
                else:
                    probs = sharp or ref
                if not probs:
                    continue
                p = sum(probs) / len(probs)
                d = o["price"]
                player = o.get("description")
                out.append({
                    "id": f'{event["id"]}:{m["key"]}:{player or ""}:{o["name"]}:{o.get("point", "")}',
                    "event_id": event["id"], "sport": sport_key, "league": cfg["sports"][sport_key]["label"],
                    "event": f'{event["away_team"]} at {event["home_team"]}',
                    "home": event["home_team"], "away": event["away_team"],
                    "commence": event["commence_time"], "market": m["key"],
                    "team": o["name"], "player": player, "point": o.get("point"), "selection": _label(m["key"], o),
                    "book": my["key"], "odds": d, "american": american(d),
                    "fair_p": round(p, 4), "fair_american": american(1 / p),
                    "ev": round(p * d - 1, 4), "sharp": bool(sharp), "n_books": len(probs),
                    "flags": [],
                })
    return out


def _uncertain(st, fs):
    return (fs or st).lower() in INJURY_FLAGS


def apply_injuries(cands, espn_inj, soccer_inj, impact=None, paths=None):
    """Flags injuries on each pick and adds a decision note for every game-time decision that
    matters: whether to still take the bet if that player is ruled out. The card is built in the
    morning, before most of these are decided, so the note is what to check before betting."""
    impact = impact or (lambda path, aid: ("", False))
    paths = paths or {}
    for c in cands:
        c.setdefault("notes", [])
        inj = espn_inj.get(c["sport"], {})
        path = paths.get(c["sport"], "")
        if c.get("player"):
            hits = [(n, fs or st) for rows in inj.values() for n, st, fs, _, _ in rows if sim(n, c["player"]) >= 0.8]
            if hits:
                c["flags"].append(f"{hits[0][0]} listed {hits[0][1]}")
                c["notes"].append(f"Only bet this once {hits[0][0]} is confirmed playing.")
            c["risk"] = 0.03 if hits else 0
            continue
        if inj:
            home, away = best_match(c["home"], inj, 0.6), best_match(c["away"], inj, 0.6)
            if c["market"] == "totals":
                mine, theirs = [home, away], []
            else:
                mine_t = best_match(c["team"], inj, 0.6)
                mine = [mine_t]
                theirs = [t for t in (home, away) if t and t != mine_t]
            rows = inj.get(mine[0], []) if c["market"] != "totals" else []
            q = [f"{n} ({fs or st})" for n, st, fs, _, _ in rows if _uncertain(st, fs)]
            out = [n for n, st, fs, _, _ in rows if st.lower() == "out" and fs.upper() != "GTD"]
            if q:
                c["flags"].append("Questionable: " + ", ".join(q[:4]))
            if out:
                c["flags"].append("Out: " + ", ".join(out[:4]))
            risk = 0.0
            for side, teams in (("mine", mine), ("theirs", theirs)):
                for t in teams:
                    for n, st, fs, _, aid in inj.get(t, []):
                        if not _uncertain(st, fs):
                            continue
                        line, key = impact(path, aid)
                        if not key:
                            continue
                        who = f"{n} ({line})" if line else n
                        if c["market"] == "totals":
                            note = (f"If {who} is ruled out, skip the Over." if c["team"] == "Over"
                                    else f"If {who} is ruled out, the Under gets stronger: still take it.")
                        elif side == "mine":
                            note = f"If {who} is ruled out, don't take this: find a replacement leg."
                            risk += 0.02
                        else:
                            note = (f"If {n} ({t}{', ' + line if line else ''}) is ruled out, "
                                    "this gets stronger: still take it.")
                        c["notes"].append(note)
            # A heavy favourite against a side with 3+ players out (Rockets -1250 lost to a Thunder bench
            # that shot 18 of 36 from three, Dec 27): the price leans on the absences, so take care.
            opp_out = [n for t in theirs for n, st, fs, _, _ in inj.get(t, []) if st.lower() == "out"]
            if c["market"] == "h2h" and c.get("fair_p", 0) >= 0.75 and len(opp_out) >= 3:
                c["notes"].append(f"Caution: the opponent has {len(opp_out)} players out, so much of this price comes from "
                                  "their absences. Depleted benches can shoot hot: a straight, not a parlay leg.")
                risk += 0.02
            c["risk"] = min(0.05, risk + 0.01 * len(q))
        elif c["sport"].startswith("soccer") and c["market"] == "h2h" and c["team"] != "Draw":
            team = best_match(c["team"], soccer_inj)
            miss = soccer_inj.get(team, [])
            if miss:
                c["flags"].append(f"{len(miss)} absent: " + ", ".join(n for n, _ in miss[:4]))
            c["risk"] = 0.01 if len(miss) >= 4 else 0
        else:
            c["risk"] = 0
    return cands


def efficiency(c):
    """log(p)/log(odds): -1 is a fair price, above -1 beats the book. Ranks how cheaply a leg buys payout."""
    p = max(1e-6, c["fair_p"] - c.get("risk", 0))
    return math.log(p) / math.log(c["odds"]) if c["odds"] > 1 else -99


# Most a leg's FanDuel price may sit below fair before it's dropped from parlays and straights.
DEFAULT_PRICE_GAP = 0.06
# Soccer: a moneyline 6-10% below fair is swapped for "win or draw" (double chance); for Barcelona,
# Real Madrid and Bayern the band runs to 12%. The win-or-draw leg itself may sit up to the band's top.
WIN_OR_DRAW_BAND = 0.10
ELITE_BAND = 0.12
ELITE = ("Barcelona", "Real Madrid", "Bayern Munich")
LEAGUE_BAND = {"soccer_italy_serie_a": 0.08}  # Serie A: win or draw only at 6-8% below fair


def _band(c):
    if any(same_name(c.get("team") or "", t) for t in ELITE):
        return ELITE_BAND
    return LEAGUE_BAND.get(c.get("sport"), WIN_OR_DRAW_BAND)


def _price_gap(c):
    return _band(c) if c.get("market") == "double_chance" else DEFAULT_PRICE_GAP


def win_or_draw_needed(cands, min_prob=0.66):
    """Soccer moneylines priced 6-10% (elite 6-12%, Serie A 6-8%) below fair, where win-or-draw would be likely
    enough for a parlay: [(moneyline candidate, fair chance of a draw)]."""
    out = []
    for c in cands:
        if not (c["sport"].startswith("soccer") and c["market"] == "h2h" and c["team"] != "Draw"):
            continue
        if not (-_band(c) <= c["ev"] < -DEFAULT_PRICE_GAP):
            continue
        draw = next((d for d in cands if d["event_id"] == c["event_id"] and d["market"] == "h2h"
                     and d["team"] == "Draw"), None)
        if draw and c["fair_p"] + draw["fair_p"] >= min_prob:
            out.append((c, draw["fair_p"]))
    return out


def win_or_draw_cand(c, draw_p, price):
    """A double-chance candidate built from the moneyline it replaces, at FanDuel's price."""
    p = round(c["fair_p"] + draw_p, 4)
    gap = round(-c["ev"] * 100, 1)
    return {**c, "id": f'{c["event_id"]}:double_chance::{c["team"]}:', "market": "double_chance",
            "selection": f'{c["team"]} or draw', "odds": price, "american": american(price),
            "fair_p": p, "fair_american": american(1 / p) if p < 1 else "", "ev": round(p * price - 1, 4),
            "notes": [f'Win or draw instead of the moneyline: FanDuel\'s {c["team"]} moneyline ({c["american"]}) '
                      f'was {gap}% below the fair price.'] + list(c.get("notes", []))}


def _best_per_event(cands, min_prob, markets=("h2h", "double_chance")):
    best = {}
    for c in cands:
        if c["market"] not in markets or c["fair_p"] - c.get("risk", 0) < min_prob or c["ev"] < -_price_gap(c):
            continue
        if c["event_id"] not in best or efficiency(c) > efficiency(best[c["event_id"]]):
            best[c["event_id"]] = c
    return sorted(best.values(), key=efficiency, reverse=True)


def parlay(cands, t):
    """Fewest, most efficient legs (one per game) that reach the target payout. On thin days the
    probability floor steps down (to floor_prob at most) until the slip can be built."""
    floor = t.get("floor_prob", t["min_prob"])
    mp = t["min_prob"]
    while True:
        built = _parlay(cands, t, mp)
        if (built and built["reached_target"]) or mp <= floor + 1e-9:
            if built:
                built["min_prob"] = round(mp, 2)
            return built
        mp = max(floor, mp - 0.02)


def _parlay(cands, t, min_prob):
    legs, odds = [], 1.0
    for c in _best_per_event(cands, min_prob):
        if len(legs) >= t["max_legs"]:
            break
        legs.append(c)
        odds *= c["odds"]
        if len(legs) >= t["min_legs"] and odds >= t["target_odds"]:
            break
    if len(legs) < t["min_legs"]:
        return None
    p = math.prod(c["fair_p"] for c in legs)
    return {"name": t["name"], "legs": [c["id"] for c in legs], "odds": round(odds, 3),
            "american": american(odds), "fair_p": round(p, 4), "ev": round(p * odds - 1, 4),
            "reached_target": odds >= t["target_odds"]}


def predictions(cands):
    """Every game's moneyline prediction: the side with the higher fair chance, by start time.
    Strong at 75%+, lean at 60-75%, toss-up under 60%. A record only, not a bet: not in the units."""
    best = {}
    for c in cands:
        if c["market"] != "h2h" or c["team"] == "Draw":
            continue
        if c["event_id"] not in best or c["fair_p"] > best[c["event_id"]]["fair_p"]:
            best[c["event_id"]] = c
    return [c["id"] for c in sorted(best.values(), key=lambda c: c["commence"])]


def straights(cands, t):
    picks = [c for c in _best_per_event(cands, t["min_prob"], ("h2h", "spreads", "double_chance")) if c["ev"] >= t["min_ev"]]
    return [c["id"] for c in sorted(picks, key=lambda c: c["fair_p"] - c.get("risk", 0), reverse=True)[:t["max_picks"]]]


def value(cands, t):
    best = {}
    for c in cands:
        if c["market"].startswith("player_"):
            continue
        if (c["sharp"] or c["n_books"] >= 3) and c["ev"] >= t["min_ev"] and c["fair_p"] >= 0.2:
            if c["event_id"] not in best or c["ev"] > best[c["event_id"]]["ev"]:
                best[c["event_id"]] = c
    picks = sorted(best.values(), key=lambda c: c["ev"], reverse=True)[:t["max_picks"]]
    for c in picks:
        c["kelly_pct"] = round(100 * t["kelly_fraction"] * c["ev"] / (c["odds"] - 1), 2)
    return [c["id"] for c in picks]


def props(cands, t):
    """Player props where FanDuel pays more than the other books' no-vig consensus. Props have no
    exchange-grade sharp price, so a pick needs at least min_books books on the same line."""
    best = {}
    for c in cands:
        if not c["market"].startswith("player_") or c["n_books"] < t["min_books"] or c["ev"] < t["min_ev"]:
            continue
        k = (c["event_id"], c["player"])
        if k not in best or c["ev"] > best[k]["ev"]:
            best[k] = c
    picks = sorted(best.values(), key=lambda c: c["ev"], reverse=True)[:t["max_picks"]]
    for c in picks:
        c["kelly_pct"] = round(100 * t["kelly_fraction"] * c["ev"] / (c["odds"] - 1), 2)
    return [c["id"] for c in picks]
