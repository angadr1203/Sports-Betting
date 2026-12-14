# Sports-Betting

Daily betting card for NFL, NBA, soccer (Premier League, La Liga, Serie A, Bundesliga, Ligue 1, Champions League) and UFC, priced for FanDuel, with results tracking. The dashboard is `docs/index.html`.

## What it builds each morning
- **Safe parlay**: 2–4 legs, each about 74%+ to win. Smallest payout, highest hit rate.
- **Banker parlay**: 2–4 legs, each about 70%+, aiming for +100 or better.
- **Hail Mary**: 5–12 legs, each 52%+, aiming for +1400.
- **Safest straight bets**: the most likely winners (moneyline or spread) at a fair-enough FanDuel price.
- **Value bets**: picks where FanDuel pays more than the sharp market's fair price, with quarter-Kelly stakes.

## How
1. `sb/feeds.py` pulls odds from The Odds API (FanDuel, Pinnacle, Betfair exchange and US books), schedules and results from ESPN, NFL and NBA injuries from ESPN and soccer absences from API-Football.
2. `sb/model.py` removes the bookmaker margin from the Pinnacle and Betfair prices to get each outcome's fair chance, then compares FanDuel's price with it. bet365 isn't in the feed, so each pick also shows the lowest bet365 price worth taking.
3. `sb/grade.py` grades past picks from ESPN final scores. Every slip is tracked as a flat 1-unit bet.
4. `sb/dashboard.py` writes the dashboard.

## Run
```
python3 run.py            # grade, build today's card, rebuild dashboard
python3 run.py --no-odds  # grade and rebuild only (spends no odds credits)
```
API keys are injected by the cloud environment's network proxy. Locally, set `ODDS_API_KEY` and `APIFOOTBALL_KEY`.
The Odds API free plan has 500 credits a month. A run spends about 1 credit per market for each sport with games that day, and stops when 25 remain.

Settings (books, leagues, tier thresholds, time zone) are in `config.json`.
