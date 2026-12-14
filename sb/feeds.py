"""Data feeds: The Odds API (odds), ESPN (schedules, results, NBA injuries), API-Football (soccer injuries).

API keys are never read from code: the cloud environment's network proxy injects them into
requests to their hosts. Locally, set ODDS_API_KEY / APIFOOTBALL_KEY instead.
"""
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
            rows.append((i["athlete"]["displayName"], status, fantasy, i.get("shortComment", "")))
        out[team.get("displayName", "")] = rows
    return out


def soccer_injuries(date_iso):
    """{team name: [(player, reason)]} for fixtures on a date (free plan: today +/- 1 day)."""
    h = {"x-apisports-key": os.environ.get("APIFOOTBALL_KEY", "proxy-injected")}
    out = {}
    try:
        data = _get(f"{APIF}/injuries", h, {"date": date_iso}).json()
    except requests.RequestException:
        return out
    for row in data.get("response", []):
        team = row["team"]["name"]
        out.setdefault(team, []).append((row["player"]["name"], row["player"].get("reason") or row["player"].get("type", "")))
    return out
