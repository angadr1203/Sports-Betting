"""Data feeds: The Odds API (odds), ESPN (schedules, results, NBA injuries), API-Football (soccer injuries).

API keys are never read from code: the cloud environment's network proxy injects them into
requests to their hosts. Locally, set ODDS_API_KEY / APIFOOTBALL_KEY instead.
"""
import functools
import os
import requests

ODDS = "https://api.the-odds-api.com/v4"
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
APIF = "https://v3.football.api-sports.io"

credits_left = None


def _get(url, headers=None, params=None):
    r = requests.get(url, headers=headers or {}, params=params or {}, timeout=30)
    r.raise_for_status()
    return r


def odds_events(sport):
    """Upcoming events for a sport. Free: does not use API credits."""
    h = {"x-api-key": os.environ.get("ODDS_API_KEY", "proxy-injected")}
    return _get(f"{ODDS}/sports/{sport}/events", h).json()


def odds(sport, markets, bookmakers):
    """Odds for one sport. Costs one credit per market (up to 10 bookmakers)."""
    global credits_left
    h = {"x-api-key": os.environ.get("ODDS_API_KEY", "proxy-injected")}
    r = _get(f"{ODDS}/sports/{sport}/odds", h, {
        "markets": ",".join(markets),
        "bookmakers": ",".join(bookmakers[:10]),
        "oddsFormat": "decimal",
    })
    credits_left = int(r.headers.get("x-requests-remaining", 0))
    return r.json()


def event_odds(sport, event_id, markets, bookmakers):
    """Odds for one event, needed for player props. Costs one credit per market."""
    global credits_left
    h = {"x-api-key": os.environ.get("ODDS_API_KEY", "proxy-injected")}
    r = _get(f"{ODDS}/sports/{sport}/events/{event_id}/odds", h, {
        "markets": ",".join(markets),
        "bookmakers": ",".join(bookmakers[:10]),
        "oddsFormat": "decimal",
    })
    credits_left = int(r.headers.get("x-requests-remaining", credits_left or 0))
    return r.json()


def espn_summary(path, event_id):
    return _get(f"{ESPN}/{path}/summary", params={"event": event_id}).json()


def odds_credits():
    """Remaining monthly credits, read from the free events call's headers."""
    global credits_left
    h = {"x-api-key": os.environ.get("ODDS_API_KEY", "proxy-injected")}
    r = _get(f"{ODDS}/sports/", h)
    credits_left = int(r.headers.get("x-requests-remaining", 0))
    return credits_left


def espn_scoreboard(path, yyyymmdd):
    return _get(f"{ESPN}/{path}/scoreboard", params={"dates": yyyymmdd}).json().get("events", [])


def espn_injuries(path):
    """{team display name: [(player, status, fantasy status, note)]} from ESPN, e.g. path "basketball/nba"."""
    out = {}
    for team in _get(f"{ESPN}/{path}/injuries").json().get("injuries", []):
        rows = []
        for i in team.get("injuries", []):
            status = i.get("status", "")
            fantasy = (i.get("details") or {}).get("fantasyStatus", {}).get("abbreviation", "")
            link = next((l["href"] for l in i["athlete"].get("links", []) if "/id/" in l.get("href", "")), "")
            aid = link.split("/id/")[1].split("/")[0] if link else ""
            rows.append((i["athlete"]["displayName"], status, fantasy, i.get("shortComment", ""), aid))
        out[team.get("displayName", "")] = rows
    return out


_impact = {}


def player_impact(path, athlete_id):
    """(short stat line, is a key player) from ESPN season stats. Key: NBA 14+ points or 28+ minutes
    a game; NFL a starting quarterback (1,000+ passing yards) or 400+ rushing and receiving yards."""
    if not athlete_id:
        return "", False
    if (path, athlete_id) not in _impact:
        try:
            st = _get(f"https://site.web.api.espn.com/apis/common/v3/sports/{path}/athletes/{athlete_id}/overview").json()["statistics"]
            vals = dict(zip(st["names"], st["splits"][0]["stats"]))
            num = lambda k: float(str(vals.get(k, "0")).replace(",", "") or 0)
            if path.endswith("nba"):
                ppg, mins = num("avgPoints"), num("avgMinutes")
                _impact[(path, athlete_id)] = (f"{ppg:g} pts, {mins:g} min a game", ppg >= 14 or mins >= 28)
            else:
                pas, yds = num("passingYards"), num("rushingYards") + num("receivingYards")
                if pas >= 1000:
                    _impact[(path, athlete_id)] = (f"{pas:,.0f} passing yards", True)
                else:
                    _impact[(path, athlete_id)] = (f"{yds:,.0f} scrimmage yards", yds >= 400)
        except Exception:
            _impact[(path, athlete_id)] = ("", False)
    return _impact[(path, athlete_id)]


soccer_injury_error = None  # set when API-Football answers with an error (e.g. account suspended)


@functools.lru_cache(maxsize=8)
def soccer_injuries(date_iso):
    """{team name: [(player, reason)]} for fixtures on a date (free plan: today +/- 1 day)."""
    h = {"x-apisports-key": os.environ.get("APIFOOTBALL_KEY", "proxy-injected")}
    out = {}
    try:
        data = _get(f"{APIF}/injuries", h, {"date": date_iso}).json()
    except requests.RequestException:
        return out
    global soccer_injury_error
    if data.get("errors"):
        soccer_injury_error = str(data["errors"])[:200]
    for row in data.get("response", []):
        team = row["team"]["name"]
        out.setdefault(team, []).append((row["player"]["name"], row["player"].get("reason") or row["player"].get("type", "")))
    return out
