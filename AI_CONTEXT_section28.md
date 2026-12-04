## 28. AASC notifications, analysis strategy tags, nested-position lock (this change set)

**AASC forming-candle notifications (15m only)**
- Cause of "no notification": the bot only printed POTENTIAL detections to the server console; nothing reached the chart.
- New `aasc_alerts.py` (blueprint registered in main.py): `GET /api/strategy/alerts?since=<epoch s>` derives alerts from the `signals`
  table (kind `forming` = potential 15m candle, `confirmed` = closed). Also returns `forming`, `watching`, `bot` status.
  `init()` (called in main.py before the bot starts) migrates stored AASC params to timeframe 15m once (meta `aasc_tf15_only`).
- Notification text constants: `FORMING_TEXT` in aasc_alerts.py and `AASC_TXT` in chart.html (owner's Persian wording; UI rule 9.1 is English - change both constants to switch).
- chart.html: `pollAasc()` every 15 s -> toast (class `p`) + beep + browser Notification, purple `AASC ▲/▼` badge in the watchlist, sidebar panel
  (watcher status, forming list, "Check this candle" = /api/strategy/diagnose of the live 15m candle). Shown keys are remembered in localStorage `cl_alseen`.
- `syncSG()` now sends ALL watchlist assets (manual items + rows of every list that have `sym`), excluding DEMO/CUSTOM, every 5 min too.

**Analysis strategy tag + sticky analysis mode**
- analysis_api.py: columns `strategy` (one of strategy_engine.FORWARD_IDS or '') and `grp` (session id); filters `?strategy=`, `?grp=`; stats `?strategy=`.
- chart.html: strategy list is the first element of the analysis bar; colours in `STCOL` (also in analyses.html `STC`). `ANS` (localStorage `cl_ans`) = analysis MODE that
  survives moving between watchlist assets; the analysis of a new asset is created lazily (first tool / first text) with the same strategy + grp. "End analysis" needs a tag. "✕ Close mode" leaves the mode.
- analyses.html: tag pill first in every row, strategy filter, tag editor in the detail, session siblings, per-strategy stats.

**Nested positions (backtest / live)**: double-click on a position's lock label toggles only that position; otherwise the SMALLEST zone under the cursor wins
(`G.pz` now has lx1/lx2/ly1/ly2 for the label); dragging picks the nearest line (`hitPos`).
