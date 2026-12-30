"""Two models scored on the same cards, at real book prices only.

Current: every bet the card makes except the tiny stakes (Hail Mary, value bets). Bets with no book
price (player picks FanDuel didn't price) aren't counted, because their units would only be a guess.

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


def scored(days, cfg, model):
    """[bet] counted by a model, from grade.bets."""
    out = []
    for day in days:
        for b in bets(day, cfg):
            if model == "current":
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
    return {m: summary(scored(days, cfg, m)) for m in ("current", "value")}
