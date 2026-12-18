"""Which soccer games the card covers in each league (config "teams" or "top" per league).

A game counts when either side is one of the league's chosen teams, so picks can be on that team or
the team it plays. "top": N means the league's top N in ESPN's current table, read once a run.
"""
import functools

from . import feeds
from .model import same_name

# Names that differ between ESPN and the odds feed.
ALIASES = [
    {"Internazionale", "Inter Milan", "Inter"},
    {"Paris Saint-Germain", "Paris Saint Germain", "PSG"},
    {"Bayern Munich", "Bayern München", "FC Bayern Munich"},
    {"Barcelona", "FC Barcelona"},
    {"Real Madrid", "Real Madrid CF"},
    {"AC Milan", "Milan"},
    {"AS Roma", "Roma"},
    {"Juventus", "Juventus FC"},
]


def _group(name):
    for i, group in enumerate(ALIASES):
        if any(name.lower() == x.lower() for x in group):
            return i
    return None


def team_match(a, b):
    ga, gb = _group(a), _group(b)
    if ga is not None or gb is not None:  # known names: exact alias match only (keeps Inter and AC Milan apart)
        return ga == gb or (ga is None and any(same_name(a, x) for x in ALIASES[gb])) \
            or (gb is None and any(same_name(b, x) for x in ALIASES[ga]))
    return same_name(a, b)


@functools.lru_cache(maxsize=16)
def top_teams(espn_path, n):
    """The top n teams in a league's current ESPN table."""
    try:
        d = feeds._get(f"https://site.api.espn.com/apis/v2/sports/{espn_path}/standings").json()
        entries = d["children"][0]["standings"]["entries"]
    except Exception:
        return ()
    ranked = []
    for e in entries:
        stats = {s["name"]: s.get("value") for s in e.get("stats", [])}
        ranked.append((stats.get("rank") or 99, e["team"]["displayName"]))
    return tuple(name for _r, name in sorted(ranked)[:n])


def allowed(key, cfg):
    """The chosen teams for a league, or None for every game."""
    s = cfg["sports"].get(key, {})
    if s.get("teams"):
        return tuple(s["teams"])
    if s.get("top"):
        return top_teams(s["espn"], s["top"]) or None  # table unavailable: don't drop the league
    return None


def game_ok(key, home, away, cfg):
    teams = allowed(key, cfg)
    if teams is None:
        return True
    return any(team_match(side, t) for side in (home, away) for t in teams)
