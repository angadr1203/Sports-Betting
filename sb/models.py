"""Three models scored at real book prices only. Bets with no book price (player picks FanDuel didn't
price) aren't counted, because their units would only be a guess. Tiny stakes (Hail Mary, value bets)
are out of all three.

Original: the model used before Dec 30, every bet the card makes. Only on dates outside the no-repeat
experiment (config "experiment"), because on those dates the cards were built without repeats.

No repeat: each pick on one slip only. On experiment dates, the cards as built. On other dates,
simulated from the same card: slips are taken best record first, and a slip that reuses a pick
already on an earlier slip is left out (a real no-repeat card would refill it with other legs, so this
is close, not exact).

Value: only bets whose real price pays more than the pick's chance is worth.
- Game legs (moneyline, spread, total): FanDuel's price at or above the sharp books' no-vig fair price (EV >= 0).
- Player and goals legs: a real FanDuel price, and the hit rate (capped: 93% for safe-level picks, 74%
  for the rest, 62% for goalscorers, because the past overstates the future) times the price is at
  least 1.02. That drops picks like 92% at -5000, which risk 50 to win 1.
- Parlays count only if every leg qualifies. Claude's picks count as in Current. Tiny stakes (Hail
  Mary, value bets) are out of both models, so the comparison is only about the price filter.
"""
from .grade import bets

TINY = ("hailmary", "sport_hailmary", "value")


def leg_value(p):
    if p["id"].startswith("claude:"):
        return bool(p.get("odds"))
    if not p.get("odds"):
        return False
    if p.get("fair_p") is not None and p.get("ev") is not None:
        return p["ev"] >= 0
    hit = p.get("hit")
    if hit is None:
        return False
    cap = 0.62 if p["market"] == "player_goal_scorer_anytime" else 0.93 if hit >= 0.85 else 0.74
    return min(hit, cap) * p["odds"] >= 1.02


ORDER = ["banker", "safe", "sport_banker", "sport_safe", "straight", "player_safe", "player_lead",
         "combo_safe", "combo_value", "profit", "props", "claude"]
MODELS = ("original", "no_repeat", "value")


def in_experiment(date, cfg):
    e = cfg.get("experiment") or {}
    return bool(e) and e["start"] <= date <= e["end"]


def scored(days, cfg, model):
    """[bet] counted by a model, from grade.bets."""
    out = []
    for day in days:
        exp = in_experiment(day["date"], cfg)
        if model == "original" and exp:
            continue
        if model == "no_repeat" and not exp:
            taken = set()
            day_bets = sorted((b for b in bets(day, cfg) if b["tier"] not in TINY),
                              key=lambda b: ORDER.index(b["tier"]) if b["tier"] in ORDER else len(ORDER))
            for b in day_bets:
                if b["tier"] != "claude" and taken & set(b["ids"]):
                    continue
                taken |= set(b["ids"])
                if not b["est"]:
                    out.append(b)
            continue
        for b in bets(day, cfg):
            if model in ("original", "no_repeat"):
                if b["tier"] in TINY or b["est"]:
                    continue
            else:
                if b["tier"] in TINY:
                    continue
                if not all(leg_value(day["picks"][i]) for i in b["ids"]):
                    continue
            out.append(b)
    return out


def summary(rows):
    done = [b for b in rows if b["result"] in ("W", "L", "P") and b["profit"] is not None]
    w = sum(b["result"] == "W" for b in done)
    l = sum(b["result"] == "L" for b in done)
    units = sum(b["profit"] for b in done)
    days = {}
    for b in done:
        days[b["date"]] = days.get(b["date"], 0) + b["profit"]
    clv = [b["clv"] for b in done if b.get("clv") is not None]
    return {"bets": len(done), "w": w, "l": l, "units": round(units, 2),
            "per_bet": round(units / len(done), 3) if done else 0,
            "days": len(days), "per_day": round(units / len(days), 2) if days else 0,
            "worst_day": round(min(days.values()), 2) if days else 0,
            "clv": round(sum(clv) / len(clv), 3) if clv else None, "clv_n": len(clv)}


def compare(days, cfg, start=None, end=None):
    days = [d for d in days if (not start or d["date"] >= start) and (not end or d["date"] <= end)]
    return {m: summary(scored(days, cfg, m)) for m in MODELS}


def periods(cfg):
    """[(name, start, end)]: all dates, the no-repeat experiment, and the normal cards after it."""
    e = cfg.get("experiment") or {}
    out = [("All dates", None, None)]
    if e:
        out += [(f"No-repeat cards ({e['start']} to {e['end']})", e["start"], e["end"]),
                (f"Normal cards ({e['compare_with'][0]} to {e['compare_with'][1]})", *e["compare_with"])]
    return out
