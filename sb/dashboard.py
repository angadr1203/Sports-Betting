"""Builds docs/index.html: today's card, results tracking and stats, as one self-contained page."""
import datetime as dt
import json
from zoneinfo import ZoneInfo

from .grade import bets, warned_bets
from . import models

TIER_ORDER = ["safe", "banker", "hailmary", "profit", "sport_safe", "sport_banker", "sport_hailmary", "straight", "value",
              "props", "claude", "player_safe", "player_lead", "combo_safe", "combo_value"]
UNPRICED = ("player_safe", "player_lead", "combo_safe", "combo_value")  # from game logs, no book price: record only
TINY = ("hailmary", "sport_hailmary", "value")  # long shots, 0-6 to Dec 20: tiny stake or skip, kept out of the units


def _summary(all_bets):
    done = [b for b in all_bets if b["result"]]
    w = sum(b["result"] == "W" for b in done)
    l = sum(b["result"] == "L" for b in done)
    units = round(sum(b["profit"] or 0 for b in done), 2)
    staked = sum(1 for b in done if b["result"] != "P" and b["profit"] is not None)
    return {"bets": len(done), "w": w, "l": l, "p": len(done) - w - l, "units": units,
            "roi": round(100 * units / staked, 1) if staked else 0, "pending": len(all_bets) - len(done)}


def _curve(rows):
    out, run = [], 0.0
    for b in sorted((b for b in rows if b["result"] and b["profit"] is not None), key=lambda b: b["date"]):
        run += b["profit"]
        out.append([b["date"], round(run, 2)])
    return out


def _today(days):
    """Today's Calgary card; before it exists, the latest earlier one. A card built the night before for
    tomorrow shows from midnight."""
    if not days:
        return None
    now = dt.datetime.now(ZoneInfo("America/Edmonton")).date().isoformat()
    past = [d for d in days if d["date"] <= now]
    return past[-1] if past else days[0]


def build(days, cfg, out_path):
    all_bets = [b for d in days for b in bets(d, cfg)]
    stats = {"all": _summary([b for b in all_bets if b["tier"] not in UNPRICED + TINY])}
    for t in TIER_ORDER:
        stats[t] = _summary([b for b in all_bets if b["tier"] == t])
    priced = [b for b in all_bets if b["tier"] not in UNPRICED + TINY]
    sports = sorted({b["sport"] for b in priced if b["sport"] != "Mixed"})
    by_sport = {s: _summary([b for b in priced if b["sport"] == s]) for s in sports}
    curve = _curve(priced)
    preds = [d["picks"][i].get("result") for d in days for st in (d.get("sports") or {}).values()
             for i in st.get("predictions", [])]
    data = {
        "pred": {"w": preds.count("W"), "l": preds.count("L")},
        "today": _today(days),
        "stats": stats, "by_sport": by_sport, "curve": curve,
        "recent": sorted(all_bets, key=lambda b: b["date"], reverse=True)[:60],
        "tier_names": {k: v["name"] for k, v in cfg["tiers"].items()},
        "players": {"all": _summary([b for b in all_bets if b["tier"] in UNPRICED]),
                    **{t: _summary([b for b in all_bets if b["tier"] == t]) for t in UNPRICED},
                    "assumed": {t: cfg["tiers"][t].get("assumed_american") for t in UNPRICED},
                    "curve": _curve([b for b in all_bets if b["tier"] in UNPRICED])},
        "models": [[name, models.compare(days, cfg, a, b)] for name, a, b in models.periods(cfg)],
        "warned": _summary([b for d in days for b in warned_bets(d, cfg)]),
    }
    blob = json.dumps(data).replace("</", "<\\/")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(PAGE.replace("__DATA__", blob))


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Daily betting card</title>
<meta name="claude:search" content="A daily sports betting card and results tracker for NFL, NBA, soccer and UFC. It lists the day's safe parlay, banker parlay, hail mary parlay, safest straight moneylines value bets and NBA player points props with FanDuel prices, fair odds and injury flags, then tracks record, units and ROI over time. Laid out like a stark railway timetable or bet slip, black on white with signal red.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@100..125,400..800&display=swap" rel="stylesheet">
<style>
:root{color-scheme:light dark;--bg:light-dark(#fff,#0e0e0e);--ink:light-dark(#000,#f2f2f2);--mut:light-dark(#6b6b6b,#9a9a9a);--ln:light-dark(#d9d9d9,#2c2c2c);--red:light-dark(#e4002b,#ff3b55);--pan:light-dark(#f3f3f3,#171717)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Archivo,system-ui,sans-serif;overflow-x:clip}
.band{padding-block:clamp(24px,4vw,52px);padding-inline:max(5vw,16px);border-top:6px solid var(--ink)}
.in{max-width:1240px;margin:0 auto}
h1,h2,.num{font-family:Archivo,system-ui,sans-serif;font-stretch:112%;font-weight:800;line-height:1.05;margin:0}
h1{font-size:clamp(32px,6vw,52px)}
h2{font-size:clamp(24px,3.4vw,34px);margin-bottom:16px}
.mut{color:var(--mut)}
.red{color:var(--red)}
.top{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;font-size:14px;color:var(--mut);margin-bottom:14px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:0;margin-top:28px;border-top:1px solid var(--ln)}
.kpi{padding:14px 16px 4px 0;border-right:1px solid var(--ln)}
.kpi:last-child{border-right:0}
.kpi .num{font-size:clamp(34px,5vw,52px)}
.kpi div:last-child{font-size:14px;color:var(--mut)}
.slips{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:20px}
.slip{border:2px solid var(--ink);background:var(--bg);display:flex;flex-direction:column}
.slip header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;padding:14px 16px;border-bottom:2px solid var(--ink)}
.slip header b{font-size:20px;font-stretch:112%;font-weight:800}
.slip header .num{font-size:34px;text-align:right}
.slip.hot header{background:var(--ink);color:var(--bg)}
.slip.hot header .num{color:var(--bg)}
.leg{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;padding:10px 16px;border-bottom:1px solid var(--ln)}
.leg:last-of-type{border-bottom:0}
.leg .sel{font-weight:700}
.leg .px{font-weight:800;font-variant-numeric:tabular-nums;text-align:right}
.leg .meta{grid-column:1/-1;font-size:13px;color:var(--mut)}
.leg .flag{grid-column:1/-1;font-size:13px;color:var(--red)}
.warn{grid-column:1/-1;background:var(--red);color:#fff;font-weight:700;font-size:14px;padding:6px 10px;margin:4px 0}
.res{font-weight:800;margin-left:6px}
.note{grid-column:1/-1;font-size:14px;font-weight:700;border-left:3px solid var(--red);padding-left:8px;margin-top:4px}
.check{font-weight:700}
.slip footer{margin-top:auto;padding:10px 16px;background:var(--pan);font-size:14px;display:flex;flex-wrap:wrap;gap:4px 16px}
.empty{padding:16px;color:var(--mut)}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:32px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{text-align:left;font-size:13px;color:var(--mut);font-weight:600;border-bottom:2px solid var(--ink);padding:6px 8px 6px 0}
td{border-bottom:1px solid var(--ln);padding:8px 8px 8px 0;vertical-align:top}
td.r,th.r{text-align:right}
.scroll{overflow-x:auto}
.bar{height:10px;background:var(--ln);position:relative}
.bar i{position:absolute;top:0;bottom:0;background:var(--ink)}
.bar i.neg{background:var(--red)}
svg{display:block;width:100%;height:220px}
nav.scroll{display:flex;gap:18px;font-weight:700;padding:12px max(5vw,16px);border-top:1px solid var(--ln)}
nav a{color:var(--ink);text-decoration:none;white-space:nowrap;min-height:44px;display:flex;align-items:center}
nav a:focus-visible{outline:2px solid var(--red);outline-offset:2px}
details{margin-top:12px}
summary{cursor:pointer;font-weight:700;min-height:44px;display:flex;align-items:center}
ul{padding-left:20px}
@media(max-width:600px){table{font-size:13px}.stack thead{display:none}.stack tr{display:grid;padding-block:10px;border-bottom:1px solid var(--ln)}.stack td{display:flow-root;border:0;padding:3px 0;padding-inline-start:8em;text-align:start}.stack td::before{content:attr(data-l);float:inline-start;width:7.5em;margin-inline-start:-8em;white-space:normal;color:var(--mut)}.stack td:empty{display:none}}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
</style><script>new MutationObserver(()=>{for(const c of document.querySelectorAll('.stack td:not([data-l])')){let i=0,p=c;while(p=p.previousElementSibling)i+=p.colSpan;c.dataset.l=c.closest('table').rows[0].cells[i]?.textContent||''}}).observe(document,{childList:true,subtree:true})</script>
</head>
<body>
<section class="band" style="border-top:0">
 <div class="in">
  <div class="top"><span id="date">Daily betting card</span><span id="gen"></span></div>
  <h1 id="headline">Daily betting card</h1>
  <div class="kpis" id="kpis"></div>
 </div>
</section>
<nav class="scroll"><a href="#card">Today</a><a href="#results">Results</a><a href="#board">Market board</a><a href="#method">How picks are made</a></nav>
<section class="band" id="card"><div class="in">
 <h2>Today's card</h2>
 <p class="mut" style="margin-top:-8px">Prices are FanDuel's at the time of the run. bet365 isn't in the free odds feed, so each leg shows the lowest bet365 price worth taking.</p>
 <h3>All sports</h3>
 <div class="slips" id="slips"></div>
 <div id="bysport-card"></div>
</div></section>
<section class="band" id="results"><div class="in">
 <h2>Results</h2>
 <p class="mut" style="margin-top:-8px">Every slip is tracked as a flat 1-unit bet.</p>
 <h3>Three models compared (real FanDuel prices only)</h3>
 <p class="mut" style="margin-top:-4px">Original: the model used before Dec 30, every bet on the card. No repeat: each pick on one slip only (the real cards Dec 30 to Jan 4; simulated from the same cards on other dates). Value: only bets whose real price pays more than the pick's chance is worth. Tiny stakes and bets with no book price aren't counted. Closing line value: how our moneyline price compared with the closing line (positive is good).</p>
 <div class="scroll"><table id="models"></table></div>
 <svg id="curve" role="img" aria-label="Cumulative units won over time"></svg>
 <div class="two" style="margin-top:24px">
  <div><h3>By slip type</h3><div class="scroll"><table id="bytier"></table></div></div>
  <div><h3>By sport</h3><div id="bysport"></div></div>
 </div>
 <h3 style="margin-top:32px">Player picks: units won</h3>
 <p class="mut" style="margin-top:-4px" id="pnote"></p>
 <div class="kpis" id="pkpis" style="margin-top:8px"></div>
 <svg id="pcurve" role="img" aria-label="Cumulative estimated units won on player picks"></svg>
 <h3 style="margin-top:32px">⚠ Warned picks: separate record</h3>
 <p class="mut" style="margin-top:-4px">Picks that broke a backtested rule but were kept for the player's form. Not in the units or the models above. Player picks without a FanDuel price use the estimated price.</p>
 <div class="kpis" id="wkpis" style="margin-top:8px"></div>
 <h3 style="margin-top:32px">Recent bets</h3>
 <div class="scroll"><table class="stack" id="recent"></table></div>
</div></section>
<section class="band" id="board"><div class="in">
 <h2>Market board</h2>
 <p class="mut" style="margin-top:-8px">Every FanDuel moneyline today, most likely first.</p>
 <div class="scroll"><table class="stack" id="boardt"></table></div>
</div></section>
<section class="band" id="method"><div class="in">
 <h2>How picks are made</h2>
 <ul>
  <li><b>Fair chance.</b> Pinnacle and the Betfair exchange take the largest bets and set the sharpest prices. Their odds with the bookmaker margin removed are the estimate of each outcome's true chance.</li>
  <li><b>Value.</b> A pick has value when FanDuel pays more than the fair price. The edge shown is the expected profit per unit at FanDuel.</li>
  <li><b>Parlays.</b> One leg per game. Legs are chosen for the most payout per unit of risk, and the fewest legs that reach the target are used, because every extra leg adds the book's margin again.</li>
  <li><b>Totals and props.</b> Over/unders are priced the same way as sides. NBA player points props are pulled for the 3 highest-scoring games each day; with no exchange price for props, the fair chance is the no-vig average of at least 3 books.</li>
  <li><b>Player picks (soccer).</b> From each attacking player's ESPN game log this league season: <i>safe</i> picks are shots or shots-on-target milestones reached in 85%+ of games and all of his last 6; <i>leads</i> are shots lines he clears in 62%+ of games, or to score for players who score in half their games. Players on the injury list are left out, and every soccer pick needs him in the starting lineup, out about an hour before kickoff. The game logs count substitute appearances, so the hit rates run a little low.</li>
  <li><b>Which soccer games.</b> Bundesliga: Bayern games only. Ligue 1: PSG only. La Liga: Real Madrid and Barcelona only. Serie A: Lazio, Inter, AC Milan, Roma and Como only. Premier League and Champions League: every game. A game counts when either side is one of those teams.</li>
  <li><b>Soccer goals picks.</b> For each tracked league game, both teams' league results this season give the chance of over/under goals and both teams to score (for both teams to score: how often each side scores, against how often the other concedes). <i>Safe</i>: over 1.5 or under 4.5 goals at 85%+. <i>Leads</i>: the likeliest of over/under 2.5 and both teams to score, at 62%+. Totals carry FanDuel's price when the card has that line.</li>
  <li><b>Player picks (NBA).</b> Built each morning from every rotation player's ESPN game log, with no odds credits. <i>Safe player picks</i> are "X+" milestones the player reached in at least 92% of games and all of his last 10. <i>Player leads</i> are overs near his average that he cleared in 65%+ of games and 7 of his last 10: take one only if FanDuel's line is at or below the number shown. Questionable players are left out, overs are skipped in likely blowouts, and assists overs are skipped on teams missing two key scorers.</li>
  <li><b>News check.</b> Before each card goes out, Claude searches the news for every pick (injuries, lineups, minutes limits, rotation, line moves) and drops the ones the news turns against. Dropped picks stay on the card, marked, and are kept out of the units.</li>
  <li><b>What to bet.</b> The main card is the safe player and goals picks and the profit parlay. The safe, banker and Hail Mary parlays lose a little over time by design (each leg carries FanDuel's margin): treat them as small-stakes fun. Hail Mary and value bets are long shots (0–6 through Dec 20): bet a tiny stake or skip them. They are still graded but kept out of the units. Moneyline legs need a 75%+ fair chance, and no game is in all three. Keep 1 unit at about 2–3% of your bankroll, and skip slips of 10+ legs.</li>
  <li><b>Profit parlay.</b> Built to make money over time, not to hit most often: every leg is priced by FanDuel above its chance (game legs at or above the sharp books' fair price; player and goals legs at least 5% above their capped hit rate). Likeliest legs first, one per game, until about +200. Some days there isn't one. Expect it to lose more often than the safe parlay and win more in the long run.</li>
  <li><b>Win or draw.</b> Legs are dropped when FanDuel's price is more than 6% below fair. A soccer moneyline 6-10% below fair (6-12% for Barcelona, Real Madrid and Bayern; 6-8% in Serie A) is replaced by win or draw at FanDuel's price, and the leg says so.</li>
  <li><b>Combo parlays.</b> Two a day mixing NBA moneylines and player picks, one leg per game. Moneylines come from any sport on the card (no draws). The <i>safe combo</i> takes the two surest moneylines (80%+) and the two surest milestones. The <i>value combo</i> aims for about +300: one likely moneyline (62%+), the two best player leads, then more moneylines until the payout is reached. Player legs are priced at FanDuel's real odds, using alternate lines: the safe combo takes the highest milestone the player still reaches in 88%+ of games and 9 of his last 10; the value combo takes the line that pays most for how often he clears it (60%+). This costs up to 6 odds credits a day and never touches the reserve; if credits run short a leg falls back to an estimated price, marked est.</li>
  <li><b>Claude's picks.</b> Each morning Claude reads injury news, matchups and previews and adds a few judgment calls with the reason for each. They use no odds credits and are tracked separately, so you can see whether judgment beats the model.</li>
  <li><b>Injuries.</b> ESPN NFL and NBA injury reports and API-Football soccer absences. Teams with questionable players are ranked lower and flagged in red.</li>
  <li><b>Game-time decisions.</b> The card is built in the morning, before most questionable players are decided. For every questionable key player (NBA 14+ points or 28+ minutes a game; NFL starting quarterback or 400+ scrimmage yards), the leg says what to do if he's ruled out: skip it if he's on your side, still take it if he's on the other side.</li>
  <li><b>No guarantee.</b> A 75% leg still loses one time in four. Stake sizes on value bets are a quarter of the Kelly stake.</li>
 </ul>
 <details><summary>Run log</summary><pre id="log"></pre></details>
</div></section>
<script>
{
const D=__DATA__;
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct=p=>Math.round(p*100)+'%';
const am=d=>d>=2?'+'+Math.round((d-1)*100):'-'+Math.round(100/(d-1));
const u=x=>(x>0?'+':'')+x.toFixed(2)+'u';
const T=D.today, S=D.stats;
const time=iso=>new Date(iso).toLocaleString([], {weekday:'short',hour:'numeric',minute:'2-digit'});
const resTag=r=>r?`<span class="res ${r==='L'?'red':''}">${r==='W'?'Won':r==='L'?'Lost':'Void'}</span>`:'';
if(T){
 $('date').textContent=new Date(T.date+'T12:00').toLocaleDateString([], {weekday:'long',month:'long',day:'numeric',year:'numeric'});
 $('gen').textContent='Updated '+new Date(T.generated_at).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})+' · '+T.credits_left+' odds credits left';
 const b=T.tiers.banker;
 $('headline').textContent=b?`Today's banker: ${b.legs.length} legs at ${b.american}, about ${pct(b.fair_p)} to hit`:(T.tiers.straight.length?`${T.tiers.straight.length} straight bets on today's card`:'No bets clear the bar today');
 $('log').textContent=(T.log||[]).join('\n');
}
const k=S.all;
$('kpis').innerHTML=[
 [k.w+'–'+k.l+(k.p?'–'+k.p:''),'Record, all slips'],
 [u(k.units),'Units won'],
 [(k.roi>0?'+':'')+k.roi+'%','Return on stakes'],
 [k.pending,'Bets still open'],
].map(([n,l],i)=>`<div class="kpi"><div class="num ${i===1&&k.units<0?'red':''}">${esc(n)}</div><div>${l}</div></div>`).join('');
const leg=p=>`<div class="leg"><div class="sel">${p.warning?'⚠ ':''}${esc(p.selection)}${resTag(p.result)}${p.not_bet?' <span class="mut" style="font-size:13px">· not bet, not in units</span>':''}</div><div class="px">${esc(p.american)}</div>
 <div class="meta">${esc(p.league)} · ${esc(p.event)} · ${time(p.commence)}</div>
 ${p.fair_p==null?`<div class="meta">${esc(p.reason||'')}</div>`:`<div class="meta">Fair chance ${pct(p.fair_p)} · bet365: take ${esc(p.fair_american)} or better${p.ev>0?` · <b class="red">edge +${(p.ev*100).toFixed(1)}%</b>`:''}${p.kelly_pct?` · stake ${p.kelly_pct}% of bankroll`:''}${p.sharp?'':' · no sharp price'}</div>`}
 ${p.warning?`<div class="warn">⚠ ${esc(p.warning)}</div>`:''}
 ${(p.flags||[]).map(f=>`<div class="flag">${esc(f)}</div>`).join('')}
 ${(p.notes||[]).map(n=>/^Caution/.test(n)?`<div class="warn">⚠ ${esc(n)}</div>`:`<div class="note">${esc(n)}</div>`).join('')}</div>`;
const SUB={straight:'Highest chance to win',value:'FanDuel pays more than fair',props:'FanDuel pays more than the other books',claude:'Judgment calls from news and matchups',player_safe:'Milestones and goals lines that almost always hit: add to parlays',player_lead:'Ranked safest to weakest by hit rate',warned:'⚠ These break a backtested rule. Tracked on their own, not in the units: bet only if you agree with the note.',predictions:'Who we think wins each game. Strong 75%+, lean 60-75%, toss-up under 60%. A record only, not in the units.'};
const parSlip=(t,par,name)=>!par?null:`<div class="slip ${t==='banker'?'hot':''}"><header><div><b>${esc(name)}</b><div style="font-size:14px">${par.legs.length} legs · about ${pct(par.fair_p)} to hit${par.est?' (est.)':''}</div></div><div class="num">${esc(par.american)}${par.est?'<div style="font-size:12px;font-weight:600">est.</div>':''}</div></header>
  ${par.dropped?`<footer class="check">${esc(par.dropped)}</footer>`:''}
  ${par.legs.map(i=>leg(T.picks[i])).join('')}
  ${(()=>{const n=par.legs.flatMap(i=>T.picks[i].notes||[]).length;return n?`<footer class="check">Check ${n} note${n>1?'s':''} before betting: see each leg.</footer>`:''})()}
  <footer><span>$10 pays about $${(10*par.odds).toFixed(2)}</span>${par.ev==null?'<span>Some legs at estimated prices: check FanDuel</span>':`<span>Edge ${(par.ev*100).toFixed(1)}%</span>`}${par.reached_target?'':'<span class="red">Short of target payout</span>'}</footer></div>`;
const listSlip=(t,ids,name)=>{
  if(!ids||!ids.length)return null;
  const all=t==='player_safe'?ids.slice(0,4).reduce((a,i)=>a*T.picks[i].hit,1):null;
  return `<div class="slip"><header><div><b>${esc(name)}</b><div style="font-size:14px">${SUB[t]||''}</div></div><div class="num">${ids.length}</div></header>
  ${t==='predictions'?`<footer class="mut"><span>Prediction record so far: ${D.pred.w}–${D.pred.l}</span></footer>`:''}
  ${t==='predictions'?ids.map(i=>{const p=T.picks[i],c=p.fair_p>=0.75?'Strong':p.fair_p>=0.6?'Lean':'Toss-up';return `<div class="mut" style="font-size:13px;margin-top:10px">${c} · ${pct(p.fair_p)} to win</div>`+leg(p)}).join(''):''}
  ${t==='predictions'?'':((t==='player_lead'?[...ids].sort((a,b)=>(T.picks[b].hit||0)-(T.picks[a].hit||0)):ids).map((i,n)=>(t==='player_lead'?`<div class="mut" style="font-size:13px;margin-top:10px">#${n+1} · ${pct(T.picks[i].hit)} hit rate</div>`:'')+leg(T.picks[i])).join(''))}
  ${all?`<footer><span>Top 4 together: all hit in about ${pct(all)} of past games</span></footer>`:''}
  ${t.startsWith('player_')?`<footer class="mut"><span>From ESPN game logs and team results, no odds credits. Lines without a FanDuel price show the hit rate.</span></footer>`:''}</div>`};
const grp=k=>k.startsWith('basketball_nba')?'NBA':k.startsWith('soccer')?'Soccer':k.startsWith('americanfootball')?'NFL':k.startsWith('mma')?'UFC':'Other';
const ORDER=[['player_safe','Safe player picks'],['player_lead','Player leads'],['warned','⚠ Warned picks (separate record, not in units)'],['predictions','Moneyline predictions: every game'],['combo_safe','Safe combo parlay'],['combo_value','Value combo parlay'],['straight','Safest straight bets'],['value','Value bets (tiny stake or skip, not in units)'],['claude',"Claude's picks"],['safe','Safe parlay (for fun, small stakes)'],['banker','Banker parlay (for fun, small stakes)'],['hailmary','Hail Mary (tiny stake or skip, not in units)']];
const PARS=['safe','banker','hailmary','combo_safe','combo_value'];
const slips=[];let bySport='';
const emptySlip=(name,msg)=>`<div class="slip"><header><b>${esc(name)}</b></header><div class="empty">${msg}</div></div>`;
if(T){
 if(T.sports){
  const later=T.built&&!T.built.some(b=>b==='main'||b==='all');
  for(const t of ['profit','safe','banker','hailmary']){if(t==='profit'&&!('profit' in T.tiers))continue;slips.push(parSlip(t,T.tiers[t],D.tier_names[t]+': all sports'+(t==='profit'?'':t==='hailmary'?' (tiny stake or skip, not in units)':' (for fun, small stakes)'))||emptySlip(D.tier_names[t]+': all sports',later?'Comes with the 10am run (NBA, NFL, UFC, plus soccer games not yet started).':t==='profit'?'Fewer than 2 legs are priced above their chance today: no bet beats skipping it.':"Not enough games clear this slip's bar today."))}
  for(const [label,st] of Object.entries(T.sports)){
   const out=[],none=[];
   for(const [t,name] of ORDER){
    const ids=t==='claude'?(T.tiers.claude||[]).filter(i=>grp(T.picks[i].sport)===label):st[t];
    const html=PARS.includes(t)?parSlip(t,st[t],label+' · '+name):listSlip(t,ids,label+' · '+name);
    if(html)out.push(html);else if(t!=='warned')none.push(name);
   }
   bySport+=`<section id="sport-${esc(label)}"><h2 style="margin-top:40px">${esc(label)}</h2>${none.length?`<p class="mut" style="margin-top:-8px">Nothing clears the bar today: ${none.map(esc).join(', ')}.</p>`:''}<div class="slips">${out.join('')}</div></section>`;
  }
 } else {
  for(const t of PARS){
   if(t.startsWith('combo')&&!(t in T.tiers))continue;
   slips.push(parSlip(t,T.tiers[t],D.tier_names[t])||emptySlip(D.tier_names[t],"Not enough games clear this slip's bar today."));
  }
  for(const t of ['straight','value','props','claude','player_safe','player_lead']){
   if(t.startsWith('player_')&&!(t in T.tiers))continue;
   if(t==='props'&&!(T.tiers[t]||[]).length)continue;
   slips.push(listSlip(t,T.tiers[t],D.tier_names[t])||emptySlip(D.tier_names[t],'Nothing clears the bar today.'));
  }
 }
}
$('slips').innerHTML=slips.join('')||'<p class="mut">No card yet.</p>';
$('bysport-card').innerHTML=bySport;
const tiers=['safe','banker','hailmary','profit','sport_safe','sport_banker','sport_hailmary','straight','value','props','claude','player_safe','player_lead','combo_safe','combo_value'];
$('bytier').innerHTML='<tr><th>Slip</th><th class="r">Record</th><th class="r">Units</th><th class="r">ROI</th></tr>'+tiers.map(t=>{const s=S[t];return `<tr><td>${esc(D.tier_names[t])}</td><td class="r">${s.w}–${s.l}</td><td class="r ${s.units<0?'red':''}">${u(s.units)}${/^(player|combo)_/.test(t)?' est.':''}${/hailmary|^value$/.test(t)?' · tiny stake, not in units':''}</td><td class="r">${s.roi}%</td></tr>`}).join('');
const sp=Object.entries(D.by_sport), mx=Math.max(1,...sp.map(([,s])=>Math.abs(s.units)));
$('bysport').innerHTML=sp.length?sp.map(([n,s])=>`<div style="margin-bottom:12px"><div style="display:flex;justify-content:space-between"><b>${esc(n)}</b><span>${s.w}–${s.l} · <span class="${s.units<0?'red':''}">${u(s.units)}</span></span></div><div class="bar"><i class="${s.units<0?'neg':''}" style="left:${s.units<0?50-50*Math.abs(s.units)/mx:50}%;width:${50*Math.abs(s.units)/mx}%"></i></div></div>`).join(''):'<p class="mut">Results appear here once the first bets settle.</p>';
$('recent').innerHTML='<thead><tr><th>Date</th><th>Bet</th><th>Slip</th><th class="r">Odds</th><th>Result</th><th class="r">Units</th></tr></thead>'+D.recent.map(b=>`<tr><td>${esc(b.date)}</td><td>${esc(b.label)}</td><td>${esc(D.tier_names[b.tier])}</td><td class="r">${b.odds?esc(am(b.odds))+(b.est?' est.':''):'—'}</td><td>${b.result?resTag(b.result):'Open'}</td><td class="r ${b.profit<0?'red':''}">${b.profit==null?'':u(b.profit)}</td></tr>`).join('');
$('boardt').innerHTML='<thead><tr><th>Pick</th><th>Game</th><th class="r">FanDuel</th><th class="r">Fair chance</th><th class="r">Edge</th></tr></thead>'+(T?T.board:[]).map(c=>`<tr><td><b>${esc(c.selection)}</b></td><td>${esc(c.league)} · ${esc(c.event)}</td><td class="r">${esc(c.american)}</td><td class="r">${pct(c.fair_p)}</td><td class="r ${c.ev>0?'red':''}">${(c.ev*100).toFixed(1)}%</td></tr>`).join('');
const P=D.players;
{const s=D.warned;$('wkpis').innerHTML=[[s.w+'–'+s.l+(s.p?'–'+s.p:''),'Record'],[u(s.units),'Units'],[(s.roi>0?'+':'')+s.roi+'%','Return on stakes'],[s.pending,'Still open']].map(([n,l],i)=>`<div class="kpi"><div class="num ${i===1&&s.units<0?'red':''}">${esc(n)}</div><div>${l}</div></div>`).join('')}
$('models').innerHTML='<tr><th>Period</th><th>Model</th><th class="r">Record</th><th class="r">Units</th><th class="r">Per bet</th><th class="r">Per day</th><th class="r">Worst day</th><th class="r">Closing line value</th></tr>'+D.models.map(([name,m])=>['original','no_repeat','value'].map(k=>{const r=m[k];return `<tr><td>${esc(name)}</td><td>${{original:'Original',no_repeat:'No repeat',value:'Value'}[k]}</td><td class="r">${r.w}–${r.l}</td><td class="r ${r.units<0?'red':''}">${u(r.units)}</td><td class="r">${r.per_bet>=0?'+':''}${r.per_bet.toFixed(3)}</td><td class="r">${u(r.per_day)}</td><td class="r">${u(r.worst_day)}</td><td class="r">${r.clv==null?'–':(r.clv>=0?'+':'')+(100*r.clv).toFixed(1)+'% ('+r.clv_n+')'}</td></tr>`}).join('')).join('');
$('pnote').textContent=`A flat 1-unit bet on every safe player pick and player lead, tracked separately from the card above. The feed has no FanDuel price for these, so units are estimated: safe player picks at ${P.assumed.player_safe}, player leads at ${P.assumed.player_lead}. The combo parlays use the real FanDuel price for moneyline legs and these estimates for player legs. Your real price can be shorter or longer.`;
$('pkpis').innerHTML=[['all','All player picks and combos'],['player_safe',D.tier_names.player_safe],['player_lead',D.tier_names.player_lead],['combo_safe',D.tier_names.combo_safe],['combo_value',D.tier_names.combo_value]].map(([t,l])=>{const s=P[t];return `<div class="kpi"><div class="num ${s.units<0?'red':''}">${u(s.units)}</div><div>${esc(l)} · ${s.w}–${s.l}${s.pending?` · ${s.pending} open`:''}</div></div>`}).join('');
function drawCurve(svg,pts){
 const w=svg.clientWidth,h=220;
 if(!pts.length){svg.innerHTML=`<text x="0" y="110" fill="currentColor" font-size="15">The units line starts once the first bets settle.</text>`;return}
 const ys=pts.map(p=>p[1]).concat(0),lo=Math.min(...ys),hi=Math.max(...ys),r=(hi-lo)||1;
 const X=i=>pts.length<2?w/2:40+i*(w-56)/(pts.length-1),Y=v=>12+(h-36)*(hi-v)/r;
 svg.innerHTML=`<line x1="40" x2="${w}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--ln)"/><text x="0" y="${Y(0)+4}" font-size="13" fill="var(--mut)">0u</text>
 <polyline fill="none" stroke="var(--ink)" stroke-width="3" points="${pts.map((p,i)=>X(i)+','+Y(p[1])).join(' ')}"/>
 <circle cx="${X(pts.length-1)}" cy="${Y(pts.at(-1)[1])}" r="5" fill="var(--red)"/>
 <text x="${Math.max(40,X(pts.length-1)-80)}" y="${Math.max(14,Y(pts.at(-1)[1])-10)}" font-size="14" font-weight="800" fill="currentColor">${u(pts.at(-1)[1])}</text>`;
}
const svg=$('curve'),psvg=$('pcurve');
const draw=()=>{drawCurve(svg,D.curve);drawCurve(psvg,P.curve)};
const ro=new ResizeObserver(draw);ro.observe(svg);
}
</script>
</body>
</html>
"""
