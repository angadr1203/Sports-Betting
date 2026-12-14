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


def _book_probs(book, market_key, point_of):
    """No-vig probabilities {(name, point): p} for one book's market. point_of filters spreads."""
    for m in book.get("markets", []):
        if m["key"] != market_key:
            continue
        outs = m["outcomes"]
        if point_of is not None:
            if not any(o["name"] == point_of[0] and o.get("point") == point_of[1] for o in outs):
                return {}
        tot = sum(1 / o["price"] for o in outs)
        return {(o["name"], o.get("point")): (1 / o["price"]) / tot for o in outs}
    return {}


def candidates(event, cfg, sport_key):
    """Every FanDuel-priced outcome of one event with its fair probability and EV."""
    books = {b["key"]: b for b in event.get("bookmakers", [])}
    mine = [books[k] for k in cfg["my_books"] if k in books]
    out = []
    for my in mine:
        for m in my.get("markets", []):
            for o in m["outcomes"]:
                key = (o["name"], o.get("point"))
                point_of = key if m["key"] == "spreads" else None
                sharp = [p for k in cfg["sharp_books"] if k in books
                         for p in [_book_probs(books[k], m["key"], point_of).get(key)] if p]
                ref = [p for k in cfg["reference_books"] + cfg["my_books"] if k in books
                       for p in [_book_probs(books[k], m["key"], point_of).get(key)] if p]
                probs = sharp or ref
                if not probs:
                    continue
                p = sum(probs) / len(probs)
                d = o["price"]
                sel = o["name"] if m["key"] == "h2h" else f'{o["name"]} {o["point"]:+g}'
                out.append({
                    "id": f'{event["id"]}:{m["key"]}:{o["name"]}:{o.get("point", "")}',
                    "event_id": event["id"], "sport": sport_key, "league": cfg["sports"][sport_key]["label"],
                    "event": f'{event["away_team"]} at {event["home_team"]}',
                    "home": event["home_team"], "away": event["away_team"],
                    "commence": event["commence_time"], "market": m["key"],
                    "team": o["name"], "point": o.get("point"), "selection": sel,
                    "book": my["key"], "odds": d, "american": american(d),
                    "fair_p": round(p, 4), "fair_american": american(1 / p),
                    "ev": round(p * d - 1, 4), "sharp": bool(sharp),
                    "flags": [],
                })
    return out


def apply_injuries(cands, espn_inj, soccer_inj):
    """Flag picks whose team has uncertain players. Markets price confirmed absences; a
    questionable star is the main risk a 'safe' leg can carry, so those legs are ranked lower."""
    for c in cands:
        if c["sport"] in espn_inj:
            inj = espn_inj[c["sport"]]
            team = best_match(c["team"], inj, 0.6)
            q = [f"{n} ({fs or st})" for n, st, fs, _ in inj.get(team, [])
                 if (fs or st).lower() in INJURY_FLAGS]
            out = [n for n, st, fs, _ in inj.get(team, []) if st.lower() == "out" and fs.upper() != "GTD"]
            if q:
                c["flags"].append("Questionable: " + ", ".join(q[:4]))
            if out:
                c["flags"].append("Out: " + ", ".join(out[:4]))
            c["risk"] = min(0.04, 0.015 * len(q))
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


def _best_per_event(cands, min_prob, markets=("h2h",)):
    best = {}
    for c in cands:
        if c["market"] not in markets or c["fair_p"] - c.get("risk", 0) < min_prob or c["ev"] < -0.06:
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


def straights(cands, t):
    picks = [c for c in _best_per_event(cands, t["min_prob"], ("h2h", "spreads")) if c["ev"] >= t["min_ev"]]
    return [c["id"] for c in sorted(picks, key=lambda c: c["fair_p"] - c.get("risk", 0), reverse=True)[:t["max_picks"]]]


def value(cands, t):
    best = {}
    for c in cands:
        if c["sharp"] and c["ev"] >= t["min_ev"] and c["fair_p"] >= 0.2:
            if c["event_id"] not in best or c["ev"] > best[c["event_id"]]["ev"]:
                best[c["event_id"]] = c
    picks = sorted(best.values(), key=lambda c: c["ev"], reverse=True)[:t["max_picks"]]
    for c in picks:
        c["kelly_pct"] = round(100 * t["kelly_fraction"] * c["ev"] / (c["odds"] - 1), 2)
    return [c["id"] for c in picks]
