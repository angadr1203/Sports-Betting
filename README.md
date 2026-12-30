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

## Claude's picks
The daily session adds 3–5 judgment picks after researching news, injuries and matchups, written to `data/claude/<date>.json` (Calgary date) as a list of:
```
{"sport": "basketball_nba", "event": "Away at Home", "home": "...", "away": "...", "commence": "2026-12-15T00:40:00Z",
 "market": "player_points", "player": "Derrick White", "team": "Over", "point": 17.5,
 "selection": "Derrick White over 17.5 points", "american": "-115", "reason": "..."}
```
`sport` is a key of `config.json` sports. `market` is `h2h`, `spreads` or `totals` (with `team` the side, `Over` or `Under`), or a player prop: `player_points`, `player_rebounds`, `player_assists`, `player_threes`, `player_receptions`, `player_reception_yds`, `player_pass_yds`, `player_pass_tds`, `player_rush_yds`, soccer `player_goal_scorer_anytime` (`team` "Yes"), and UFC `fight_distance` (`team` "Yes" or "No"), `win_inside_distance` or `win_by_decision` (`player` is the fighter). Claude's player picks are limited to NBA, soccer and UFC. Then `python3 run.py --no-odds` adds them to the card. They use no odds credits and are graded and tracked like every other slip.

## Player picks: NBA and soccer (free)

`sb/players.py` reads every rotation player's ESPN game log each morning (no Odds API credits) and adds two lists to the card:

- **Safe player picks** (up to 8): "X+" milestones reached in 92%+ of games this season and all of the last 10. Short prices, for adding to parlays.
- **Player leads** (up to 8): overs near the player's average that he cleared in 65%+ of games and 7+ of his last 10. Take one only if FanDuel's line is at or below the number shown.

Questionable players are skipped, non-rebound overs are skipped when a side is 85%+ to win (blowouts), and assists overs are skipped on teams missing two key scorers. Both lists have no book price, so their units are estimated at an assumed price (`assumed_american` in config.json: safe player picks -300, player leads -115) and shown in a separate "Player picks: units won" section, kept out of the main units total.

## Combo parlays

Two a day mixing NBA moneylines and player picks, one leg per game (`players.combos`):

- **Safe combo parlay**: the two surest moneylines (80%+ fair chance) plus the two surest milestones.
- **Value combo parlay**: about +300 (`target_odds` 4.0): one likely moneyline (62–80%, best payout for the risk), the two best player leads, then more moneylines until the target is reached.

Player legs are priced at the assumed odds, so the payout is an estimate. Both are tracked in the "Player picks: units won" section.

### Soccer player picks

`players.build_soccer` does the same for the tracked soccer leagues (no cups), using attacking players' ESPN league game logs: shots, shots on target, anytime goal and goal or assist. Safe picks need 85%+ of games and all of the last 6; leads 62%+. Injured players (API-Football) are skipped, and each pick says to bet only once the player is in the starting lineup. Up to 5 of each a day (`soccer_max_picks`). Shots and shots-on-target bets are graded from the ESPN match rosters; a player who doesn't come on is void. Combo parlays take moneylines from any sport on the card, never draws.

### Real prices for combo legs

`players.Pricer` prices each combo player leg at FanDuel through The Odds API event odds (NBA alternate lines; soccer shots and goalscorer markets), at most `combo_price_credits` (6) a day and never below the reserve. A milestone FanDuel doesn't offer at a safe enough number is swapped for the next pick. The old "NBA player points" pull (3 credits a day) is off to make room.

### Soccer goals picks and price cutoff

`players.build_soccer_games` adds total goals, both-teams-to-score and team goals (to score 1+ safe, 2+ lead) picks for tracked league games from both teams' ESPN league results (free): safe over 1.5 / under 4.5 at 85%+, leads over/under 2.5 or both teams to score at 62%+. They join the safe and lead lists.

Parlay and straight legs are dropped when FanDuel's price is more than 6% below fair. A soccer moneyline 6-10% below fair (6-12% for Barcelona, Real Madrid and Bayern, `model.ELITE`; 6-8% in Serie A, `model.LEAGUE_BAND`) is swapped for win or draw (double chance) at FanDuel's price, with a note on the leg; up to `win_or_draw_credits` (4) a day. If FanDuel doesn't price win or draw for that game, there's no swap.

## Card layout

The top of the card has the safe, banker and Hail Mary parlays across all sports. Below it, each sport with games (NBA, Soccer, NFL, UFC) gets its own section with every slip type built from that sport alone: safe, banker and Hail Mary parlays, safe and value combo parlays, safest straight bets, value bets, Claude's picks, safe player picks and player leads. Single-sport parlays are tracked as their own rows in the results; combo player legs without a FanDuel price are left out rather than estimated.

### Schedule

Two runs a day, Calgary time:

- **10pm, the night before:** `python3 run.py --group soccer` builds tomorrow's Soccer section.
- **10am:** `python3 run.py --group main` builds NBA, NFL and UFC, and the all-sports slips (safe, banker, Hail Mary, profit parlay). Soccer legs from the night before that haven't kicked off yet can join those slips, with a note to check FanDuel's current price.

Both runs write to the same date's card; a section or slip already on it never changes. Combo pricing is split between the runs (`combo_price_credits_by_run`: 4 at 10am, 2 at 10pm), so the two together spend no more credits than one run did. `python3 run.py` with no `--group` still does everything at once.

### Picks you didn't bet

A pick with `"not_bet": "<reason>"` in the card file is still graded and shown (marked "not bet"), but left out of the units. Ask Claude to mark one.

### Goalscorers

Anytime-goalscorer picks are judged on price, not a flat hit rate: a player who scored in 45%+ of his games this season and 3 of his last 6 is priced at FanDuel (up to `goal_price_credits`, 4, a day), and makes the card when his scoring rate (capped at 75%) beats FanDuel's price by 5% or more. Up to 3 a day, best edge first. Each goalscorer and team pick (goals, both teams to score, team to score, corners) carries a risk note from this season's rate and recent form together (last 6 matches; corners: last 8 against last 4). Goalscorers: lower risk at 60%+ both ways, medium at 50%+, otherwise risky. Team picks: lower risk at 80%+, medium at 65%+, otherwise risky. A recent rate 15+ points off the season rate is called out. If he can't be priced, the old bar applies (55%+ and 4 of his last 6). Goal-or-assist has no feed price, so it stays on hit rate: 70%+ this season, 3 of his last 6.

### Moneyline predictions

The NBA section lists every game's predicted winner: the side with the higher fair chance (no-vig, from the sharp books), labelled strong (75%+), lean (60-75%) or toss-up (under 60%). It's graded and its record shown, but it isn't a bet and isn't in the units. Use the parlays and straights for bets; they have stricter bars.

### News check

Each scheduled run, after `run.py` builds the card, the Claude session lists every pick (`python3 run.py --list <date>`), searches the news for each one, and writes `data/review/<date>.json`:

```json
[{"id": "<pick id>", "action": "drop", "reason": "Ruled out (ankle), per the team's injury report"}]
```

`run.py --no-odds` applies it: a dropped pick is marked "Dropped after news check" and kept out of the units, and so is any parlay with a dropped leg. Picks that pass are left as they are.

### Credits

Combo and profit pricing get extra credits when the month has room: what's left after the 25-credit reserve and a normal day's spend (`daily_base_credits`, 22) for each remaining day, spread evenly, at most `max_extra_pricing` (10) a day.

### What to bet

The main card is the safe player and goals picks and the profit parlay. The safe, banker and Hail Mary parlays are marked "for fun, small stakes": every leg carries FanDuel's margin, so they lose a little over time. Their moneyline legs need a 75%+ fair chance, and no game appears in all three. Leads need 70%+ this season and 8 of the last 10 (NBA), or 70%+ and 5 of the last 6 (soccer stats); anytime goalscorer 55%+. There's no cap on how many leads qualify beyond the tier's daily maximum. Keep 1 unit at about 2–3% of your bankroll.

### Profit parlay

`players.profit_parlay`, in the top section: a parlay built to make money over time rather than to hit most often. Every leg is priced by FanDuel above its chance: game legs (moneyline, win or draw, spread, total) at or above the no-vig fair price from the sharp books, at a 45%+ fair chance; player and goals legs at a real FanDuel price at least 5% above their hit rate (capped at 95% for milestones, 80% for leads). One leg per game, likeliest first, 2 to 4 legs, until about +200. It reuses the combo prices and may spend up to `profit_price_credits` (2) more a day. On days with fewer than 2 such legs there's no profit parlay.

### Which soccer games

A game is tracked when either side is a chosen team (so picks can be on that team or its opponent), set per league in `config.json` (`teams` or `top`):

- Bundesliga: Bayern Munich games only
- Ligue 1: PSG games only
- La Liga: Real Madrid and Barcelona games only
- Serie A: Lazio, Inter, AC Milan, Roma and Como games only
- Premier League and Champions League: every game

Cup games stay excluded. Fewer leagues on a given day means fewer odds credits.

### Corners

`players.corner_picks` adds total-corners picks for tracked soccer league games from each team's last 8 league matches (ESPN match stats, free): safe = highest line from 6.5 to 12.5 cleared in 85%+ of their matches, lead = highest at 62%+. Up to `corner_max_picks` (3) of each a day, alongside the goals picks. In the combo parlays they're priced from FanDuel's alternate corner totals. Graded from ESPN's match corners.

## Tiny stakes

Hail Mary parlays and value bets are long shots and went 0–6 through Dec 20. The dashboard labels them "tiny stake or skip". They are still graded and shown in the by-slip table, but kept out of the units total, the units line and the by-sport totals.

## NBA player picks: matchup and form (Dec 22)

A backtest over every NBA game this season (about 1,600 picks the rules would have made) set three checks:

- **Opposing defense.** For each stat, how much opponents put up against tonight's opponent compared with the league average, from every player's game log. Picks against a defense that allows less than 98% of average are skipped (`min_defense`). Safe picks hit 94% against those defenses and 86% against the tougher ones; leads 70% and 65%.
- **Recent cushion.** A lead needs his last-5 average at 1.15 times the line or more (`min_form_cushion`). Below that, leads hit 59-62%.
- **Minutes trend.** A lead needs his last-3 minutes at 97% of his season average or more (`min_minutes_trend`). Falling minutes: 63% against 69%.

The same backtest showed the past overstates the future: safe picks hit about 90-93% (not the 96-100% their records suggest) and leads about 68-75%. Parlays now cap their chance at 93% and 74%.

**3-pointers and PRA (Dec 22).** Points + rebounds + assists (PRA) picks are made the same way as points, rebounds and assists. In the backtest PRA leads under the new checks hit 78%, the best of any stat, and safe PRA milestones 91%. 3-pointers made are less steady: milestones the safe rule would pick hit about 80%, so they are listed as leads rated at 80%. Over-the-average 3PT leads hit 25-41% and are not made.

## Soccer and straights backtest (Dec 27)

Every completed league match this season in the six tracked leagues: 862 matches, 7,382 player starts and DraftKings' closing odds. Each rule was replayed using only data from before each match, and checked on both halves of the season (split on Nov 21) so it isn't fitted to luck.

| Pick | Old rule | New rule | Old → new hit rate |
|---|---|---|---|
| Under 4.5 goals (safe) | 85%+ this season | also 85%+ over each team's last 6 | 88% → 91% |
| Over 1.5 goals (safe) | 85%+ | also 85%+ last 6, and the two teams' games average 3.2+ goals | 81% → 90% |
| Team to score (safe) | 85%+ | also the team's expected goals (its goals for and the opponent's goals against) 2.2+ | 85% → 93% |
| Team to score (lead) | | 85%+, expected goals 1.8+ | 87% |
| Over 2.5 goals (lead) | 70%+ | 75%+ this season and last 6, 3.2+ goals a game | 67% → 75% |
| Team 2+ goals (lead) | 70%+ | also expected goals 2.0+ | 75% |
| Both teams to score, Under 2.5 | leads | removed | 46% |
| Corners (safe) | 85%+ last 8 | 90%+ last 8 and all season, each team 85%+ | 81% → 88% |
| Corners (lead) | 70%+ last 8 | 80%+ last 8, 75%+ season, line 7.5-9.5, expected corners 2+ over the line | 73% → 76% |
| Player shots (safe) | 85%+ season, last 6 | 90%+ season, all of last 6, milestone half a shot under his average, opponent allows league-average shots or more | 86% → 91% |
| Player shots (lead) | 70%+ | removed | 59% |
| Anytime goalscorer | 45%+ season, 3 of last 6 | 50%+ season, 5 of last 6, opponent allows average shots or more; FanDuel's price must beat 62% | 42% → 64% |
| Goal or assist | 70%+, 3 of last 6 | also opponent allows average shots or more | 67% → 74% |

`soccer_shots_avg` in config.json holds each league's shots per team per match this season.

**Straights.** At closing prices, favourites priced at 68–75% lost money this season (NBA −17% ROI on 70 games, soccer −5% on 57). Favourites at 75%+ roughly broke even (NBA +1.8u on 108). `straight.min_prob` is now 0.75. No rule here beats the closing moneyline: these are hit-rate picks, not edges.

**Goals markets against real prices.** On the 498 matches with an Over/Under 2.5 line, the team-record model didn't beat DraftKings. Overs it rated higher than the market won 51–59% at about even money, for −8% to +1% ROI. Goals picks are therefore safe and lead legs, judged on hit rate.

## No-repeat experiment (Dec 30 to Jan 4)

On Dec 27 two upsets (Rockets −1250, Heat −400) sat on six main slips and cost 6 units. From Dec 30 to Jan 4 (6 days), `config.json` → `experiment` makes every pick go on one slip only. Slips are filled best record first:
- **All-sports:** banker, then safe, then Hail Mary.
- **Each sport:** banker, safe, Hail Mary, straights, value, safe player picks, player leads, then the combos.
- **Profit parlay:** built from whatever is left.

Picks already on the night-before soccer card count as taken. From Jan 5 to Jan 10 (6 days) the cards go back to normal, and `python3 run.py --compare` sets the two periods side by side: main units, player picks and tiny stakes, with units per bet. `max_extra_pricing` is now 30, so spare odds credits go on pricing more legs. The 25-credit reserve still holds.

## Three models compared: original, no repeat, value (from Dec 30)

All three are scored at real FanDuel prices only (`sb/models.py`). Bets with no book price aren't counted, because their units would only be a guess. Tiny stakes are out of all three.
- **Original:** every bet the card makes, as before Dec 30. It's scored only on dates outside the no-repeat experiment.
- **No repeat:** each pick on one slip only. Dec 30 to Jan 4 uses the real cards. Other dates are simulated from the same cards: slips are taken best record first, and any slip that reuses an earlier pick is left out. That's close but not exact, because a real no-repeat card refills the slip with other legs.
- **Value:** only bets whose real price pays more than the pick's chance is worth.
  - Game legs need FanDuel at or above the sharp no-vig fair price.
  - Player and goals legs need hit rate × price ≥ 1.02. The hit rate is capped at 93% for safe-level picks, 74% for the rest and 62% for goalscorers.
  - A parlay counts only if every leg qualifies.

**Closing line value:** each graded moneyline is compared with DraftKings' closing no-vig line from ESPN, so +3% means our price paid 3% more than the close said it was worth. It's the most reliable long-run sign of an edge.

**To see it:** `python3 run.py --models` prints all three models for all dates, the no-repeat period (Dec 30 to Jan 4) and the normal period (Jan 5 to Jan 10). Add `[from] [to]` for any other dates. The dashboard's Results section shows the same table.

**At the start (Dec 14 to Dec 29):**
- **Original:** 155–53, −3.04u, worst day −7.75u, closing line value −3.6% on 32 moneylines. FanDuel's favourites were priced worse than the close.
- **No repeat (simulated):** 108–30, −2.20u, worst day −3.00u.
- **Value:** 38–15, +0.10u, worst day −2.13u. Its player picks went 20–3 for +3.56u, against −1.93u for all priced player picks.

## NFL and NBA: moneylines only (Dec 30)

Every card from Dec 14 to Dec 30 was checked. No NFL spread or total ever made a slip: all 9 NFL picks were moneylines. NBA had 109 moneylines, 1 total and no spreads. Both now fetch only `h2h`. That saves 2 credits on every NFL and NBA run, about 60–70 a month, which now go to pricing player picks.

## Risk review of every pick (Dec 30)

300 graded picks from the cards (Dec 14 to Dec 29) were checked against the NBA season backtest (3,543 picks) and the soccer backtest (7,382 starts). New rules:

**NBA safe picks**
- PRA milestones must be at most 70% of his average. PRA was the weakest safe stat on the cards (22–5, −3.48u at real prices), and in the backtest milestones at 70–80% of average hit 87%, against 93% below 60%.
- Assists milestones must be at most 60% of his average (82% above that).
- No PRA safe picks in lopsided games (a team at 85%+ to win): 86%, because starters sit late. Other safe picks in those games carry a blowout note.

**NBA leads**
- The line must be at most 90% of his average (lines closer to it hit 58%). Assists lines must be at most 80% (59% above).
- Points leads are capped at 24.5 (over 25 hit 62%) and PRA leads at 34.5 (over 35 hit 65%).
- No rebounds or assists leads on the second night of a back-to-back (44–50%, small sample).

**Threes** stay as milestone picks in the leads, rated 80%. Safe-level threes milestones hit 83% in the backtest, against 90–95% for points, rebounds and assists. Threes over/under lines hit 20–41% and are never used.

**Soccer:** 1+ shots stays safe (92%). 2+ and 3+ shots move to the leads, rated 82% (they hit 82–83%).

**Moneylines:** a 75%+ favourite against a side with 3+ players out gets a caution note and a small risk penalty in the rankings. Its price leans on the absences, as with the Rockets at −1250 against a Thunder bench on Dec 27.

**Strongest on the cards:**
- NBA safe rebounds 17–0, assists 18–0 and points 20–1.
- NBA rebounds leads at lines of 5.5 or under: 20–2.
- Soccer 1+ shots: 22–1.

**Weakest on the cards:**
- NBA safe PRA (22–5) and PRA leads over 25 (5–3).
- Points leads at 15.5–25 (16–7).
- Soccer corners leads (7–5, under the old rules).
- My NBA assists picks (2–3), and FanDuel moneylines at −200 to −400 (14–5, −0.45u).

## Context review: drop or caution (Dec 30)

The rules give each pick its numbers, then the daily session reads every game before the card goes out. It looks at the matchup and the opponent (defense, pace, style, who guards whom), both teams' and the player's current form, and the situation:
- rest and back-to-backs, travel
- minutes and role changes, teammates returning or out
- blowout risk, motivation, rotation before cup or European games
- weather for NFL

That covers moneylines and player picks alike. It writes `data/review/<date>.json` entries:
- `{"id", "action": "drop", "reason"}`: concrete news or a matchup that makes the pick unlikely to land. The pick stays on the card, marked, and out of the units.
- `{"id", "action": "caution", "reason"}`: a real risk that doesn't justify dropping. The reason shows under the pick as "Caution (Claude's read)", and the pick stays in.

## Warnings instead of hard caps (Dec 30)

The caps and the back-to-back rule no longer throw a player out. When no line fits inside the rules but he still clears a higher one on his numbers, that pick stays in its own section (safe picks or leads). It is marked ⚠ with a red warning saying which rule it breaks, and it ranks 5 points lower. The rules it can break:
- the PRA or assists cushion
- PRA in a lopsided game
- the 24.5 points or 34.5 PRA cap, or the 90%/80%-of-average cap
- rebounds or assists on the second night of a back-to-back

Warned picks never go into the auto-built parlays or combos. The daily review then decides each one on the matchup, form and situation:
- `caution`, with why it should land, keeps it
- `drop` removes it

"Caution (Claude's read)" notes also show as red warnings.

**Update (Dec 30): warned picks have their own section.** Each sport now has a "⚠ Warned picks" section, and warned picks are no longer listed in safe picks or leads. They get their own graded record, units and return (dashboard, Results, "⚠ Warned picks: separate record"; `python3 run.py --models` prints it last). They are not in the overall units, the % return, any of the three models, or any parlay. A warned pick the daily review drops is left out of the warned record too.
