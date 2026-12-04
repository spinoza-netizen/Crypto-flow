# -*- coding: utf-8 -*-
"""Run in the project folder:  python update_ai_context.py   -> adds the dated revision log + sections 28 / 29 to AI_CONTEXT.md."""
REV_LOG = """
## Revision log (read this first - newest change last; dates are YYYY-MM-DD)
> The repository had exactly two commits when revisions 18-19 were written: *Initial commit* 2026-11-27 and *Liq Price calculation added to positions, and improve journal* 2026-12-01. Revisions 1-17 (sections 1-27) are all contained in them; the exact day of each older revision is not recorded - **their order is the revision number**. When two statements disagree, **the higher revision number wins**; superseded statements are marked `[SUPERSEDED by §N]` in place.

| Rev | Date | Sections | What changed |
|---|---|---|---|
| 1-17 | 2026-11-27 .. 2026-12-01 (committed) | §1-§27 | Consolidated single-server project, strategies / AASC, swings, forward tests, analyses, scaled exits, look, manual backtest, risk calculator (details below) |
| 18 | 2026-12-03 | §28 | AASC forming-candle notifications (15m only), strategy tag + sticky mode for analyses, nested-position lock fix |
| 19 | 2026-12-03 | §29 | Analyses use the normal drawing tools, S/R / range / alert alarms name the strategy, Analyses page by strategy + day + overlap detector, all UI text English, documentation merged |
"""

FILE_ROW = "| `aasc_alerts.py` | **(rev 18)** AASC notifications: `GET /api/strategy/alerts` (alerts derived from `strategy.db` signals, 15m only) + one-time migration of the AASC timeframes to 15m. Blueprint `al_bp`, `aasc_alerts.init()` is called in `main.py` before the bot starts. See §28. |\n"

S28 = """
## 28. AASC notifications, analysis strategy tag, nested-position lock (revision 18, 2026-12-03)
**Date: 2026-12-03 - newer than §1-§27, older than §29.**
**AASC forming-candle notifications (15m only)**
- Cause of "no notification": the bot only printed POTENTIAL detections to the server console; nothing reached the chart. In addition the bot watched six timeframes (AASC is a 15m setup) and only the assets of the *manual* watchlists were synchronised.
- New `aasc_alerts.py` (blueprint `al_bp`, registered in `main.py`): `GET /api/strategy/alerts?since=<epoch s>` derives alerts from the `signals` table (kind `forming` = potential 15m candle, `confirmed` = closed). It also returns `forming` (candles qualifying now), `watching` (assets the bot scans) and `bot` (status, last scan, last error). `init()` (called in `main.py` before `strategy_bot.start()`) migrates the stored AASC parameters to timeframe 15m once (meta key `aasc_tf15_only`; a later change on the Edit page is kept). Alerts are derived from stored detections, so they survive restarts and page reloads. No detection or alarm rule was touched.
- chart.html: `pollAasc()` every 15 s -> toast (class `p`, purple) + beep + browser Notification, purple blinking `AASC ▲/▼` badge in the watchlist (`AFORM`, `badges()`), sidebar panel `#aasc` (watcher status, forming list, button **Check this candle** = `/api/strategy/diagnose` of the live 15m candle with every failed rule). Already shown alerts are remembered in localStorage `cl_alseen`. Texts (English): `AASC_TXT`, `AASC_OK` in chart.html and `FORMING_TEXT`, `CONFIRMED_TEXT` in aasc_alerts.py.
- `syncSG()` now sends ALL watchlist assets (manual items + rows with `sym` of every list, DEMO/CUSTOM excluded) to `/api/strategy/assets`, also every 5 minutes.
**Analysis strategy tag + sticky mode [partly SUPERSEDED by §29 for the bar / tools]**
- `analysis_api.py`: columns `strategy` (one of `strategy_engine.FORWARD_IDS` or '') and `grp` (session id shared by the analyses of one analysis-mode session); filters `?strategy=`, `?grp=`; `GET /api/analysis/stats?strategy=`.
- chart.html: the strategy list is the first element of the analysis bar; colours `STCOL` (AASC blue, G-TCP amber, G-Aligator green, G-Arzineh purple, G-Me red, G-Saman cyan, G-MRA pink; the same map `STC` is in analyses.html). `ANS` (localStorage `cl_ans`) = the analysis MODE; it survives moving between watchlist assets. The analysis of a new asset is created lazily (`anEnsure()`) with the same strategy and `grp`. "End analysis" needs a tag. One open analysis per symbol is still the DB rule; "several assets in one analysis" = the analyses that share `grp`.
**Nested positions (journal / backtest)**: double-click on a position's lock label toggles only that position; elsewhere the SMALLEST zone under the cursor wins (`G.pz` entries now carry `lx1/lx2/ly1/ly2` = the lock label rectangle); dragging picks the nearest line (`hitPos`).
**Tested:** stub-DOM harness (poll, toasts, badge, sync, analysis flow, lock selection, real `draw()` with two nested positions), Flask test client for `aasc_alerts` and `analysis_api`. **Not tested:** a real browser, the real Binance feed, the real `strategy_api` bot thread (stubbed).
"""

S29 = """
## 29. Analyses use the normal tools, strategy-aware alarms, overlap detector, English-only texts (revision 19, 2026-12-03)
**Date: 2026-12-03 - the newest section. It supersedes the analysis bar / tools description of §20, §21, §22 and §28.**
**1. Analysis tools**
- While the analysis mode (`ANS.on`) is on, the NORMAL tools of the `Drawing tools` menu draw into the analysis of the chart symbol: arrow, extended arrow, **Line, Box, Text (new menu buttons `tLN/tBX/tTX`, tools `ln/bx/tx`)**; the pen is not allowed in analyses and stays a normal drawing. `anTool()` decides (`DXK` maps tool -> kind; the old `nar/nln/nbx/ntx` tools are kept only as aliases). Outside analysis mode the same tools draw into `S.dx`. The first click without an analysis on that asset creates it (`anEnsure()`).
- The bar above the chart (`#anbar`) now holds ONLY the strategy drop-down (+ a short info text). **"Move chart", the tool buttons and "Delete selected" were removed** (the chart can always be moved; Delete key still works). `End analysis`, `Discard` and `✕ Close mode` moved to the sidebar panel `#anp`.
- Support / Resistance, Trend S/R, Range, Trend Range and Price Alert created while the mode is on are tagged: `o.an` = analysis id (0 while the analysis is being created), `o.st` = strategy id (`anTag()`); the sidebar rows show a coloured strategy chip (`anChip`). Changing the strategy in the bar re-tags them. `Discard` removes them too.
**2. Alarm messages (English, only for analysis-tagged objects; untagged ones keep their old messages)**
- Level: `in SOLUSDT in G-Me strategy resistance of 67.50 is touched` (or `support`), range: `in SOLUSDT in G-Me strategy range of 65.69 - 69.25 is touched`, price alert: `in SOLUSDT in G-Me strategy price alert of 67.50 is reached` (`anTouch()`, used in `checkAll()`). **New: entering a tagged range now raises a toast + beep (previously a range only showed the RANGE badge).** The trigger / armed / re-arm logic of §5 is untouched.
**3. Overlap detector**
- `save()` calls `anMarksSync()` (debounced 800 ms, per analysis, only when something changed): the levels (`{k:'lv', id, s, p, rearm, tol, tr}`) and ranges (`{k:'zn', id, s, lo, hi, tr}`) of each analysis are PATCHed to `analysis.marks` (`check_marks`, max 300, Binance symbols only). Trend lines / trend ranges are stored as the value at the last save.
- `GET /api/analysis/overlaps?days=30&strategy=<id>`: band of a level = price ± its re-arm % (e.g. 58000 and 58800 with re-arm 2 % -> 56840-59160 and 57624-59976), band of a range = [lo, hi]. Marks of the SAME symbol are clustered greedily (sorted by lower edge); a cluster with marks from at least two DIFFERENT analyses is an overlap and its reported zone is the interval shared by all members (here 57624 - 59160). With `strategy` only clusters that involve that strategy are returned.
**4. Analyses page (`templates/analyses.html`)**
- Strategies first: one card per strategy (colour, analyses count, assets count, "No strategy"); clicking one filters the list and shows the **assets analysed in that strategy** as chips (click = filter by asset). Every group of the list has a **date header** (`📅 Thu, Dec 3, 2026 · N analyses`). Below the list/detail grid a box shows the overlapping zones (look-back 7-365 days, link to every analysis involved). The detail has the strategy drop-down and lists the other analyses of the same session (`grp`). The stats tab can be limited to one strategy.
**5. Language**
- Every notification / alarm / toast text is English (`AASC_TXT`, `AASC_OK`, `FORMING_TEXT`, `CONFIRMED_TEXT` were Persian in the first draft of §28). Scan of this session (Arabic-script characters): `chart.html`, `analyses.html`, `analysis_api.py`, `aasc_alerts.py`, `main.py`, `strategy_api.py`, `lcw_preview.html` contain none; `strategy_engine.py` only names a Persian specification file in a docstring (a comment, not UI). **[NEEDS CHECK]** not re-scanned in this session: `strategies.html`, `journal.html`, `dashboard.html`, `backtest_journal.html`, `candel_shape_viewer.html`, `journal_api.py`, `market_feed.py`, `backtest_api.py`, `bt_*.py`.
**6. Documentation**
- `AI_CONTEXT_section25.md` was an older copy of §25 (already contained in this file) and `BACKTEST_API.md` is the source of Appendix A: the separate section file can be deleted; keep `BACKTEST_API.md` only if you want the standalone contract. A **revision log with dates** now sits at the top of this file (the repository has two commits, 2026-11-27 and 2026-12-01; revisions 1-17 are inside them).
**Tested (stub DOM, no browser):** tool routing (line / arrow / text into the analysis, box into `S.dx` outside the mode), tagging, the three alarm messages, marks PATCH, discard, bar content, strategy list / chips / date headers / overlap box of analyses.html (mock API), Flask test client for `marks` validation and `overlaps` (the 58000 / 58800 example -> 57624-59160), a real `draw()`. **Not tested:** a real browser, real alarms firing on live prices, the Drawing-tools menu layout with three more buttons.
**Known limits:** one open analysis per symbol; the marks of trend lines are not refreshed until the next `save()`; overlap clusters are greedy, not a full interval graph; the overlap box does not yet ignore marks of analyses that were ended long ago except through the look-back.
"""

GIT_PS = """

### Revision 18 + 19 (2026-12-03) - commit (PowerShell)
```powershell
cd "C:\\path\\to\\project"
git status --short
git rm AI_CONTEXT_section25.md          # old copy of section 25 (already inside AI_CONTEXT.md)
git add main.py aasc_alerts.py analysis_api.py AI_CONTEXT.md templates/chart.html templates/analyses.html
git commit -m "feat: AASC 15m notifications, analysis strategy tags with normal drawing tools, strategy-aware alarms, overlap detector, English texts, nested-position lock"
```
"""

REPLACEMENTS = [
 ("# AI_CONTEXT.md — Project memory for future Claude sessions  (revision 2: consolidated single-server project)",
  "# AI_CONTEXT.md — Project memory for future Claude sessions  (last updated 2026-12-03, revision 19; see the revision log below)"),
 ("| `bt_engine.py`, `bt_data.py`, `backtest_api.py`, `bt_assets.json`, `test_backtest.py` |", None),   # handled separately (insert row before)
 ("every setup timeframe (default 15m,30m,1h,2h,4h,1d)",
  "every setup timeframe (default 15m,30m,1h,2h,4h,1d; **[SUPERSEDED by §28] AASC is switched to 15m only**)"),
 ("tools `nar/nln/nbx/ntx` (bar above the chart, `#anbar`) draw into `AN.items`",
  "tools `nar/nln/nbx/ntx` (bar above the chart, `#anbar`) draw into `AN.items` **[SUPERSEDED by §29: the bar only holds the strategy list; the normal Drawing tools draw into the analysis]**"),
 ('or the analysis bar button "Move chart"', 'or the analysis bar button "Move chart" **[SUPERSEDED by §29: the button was removed]**'),
 ("1. UI language English everywhere; chat replies Persian.",
  "1. UI language English everywhere (labels, alarms, toasts, notifications, API error messages - **rev 19 re-confirmed**); chat replies Persian."),
]

# ---------------------------------------------------------------- logic
import shutil, sys, os
path = sys.argv[1] if len(sys.argv) > 1 else "AI_CONTEXT.md"
t = open(path, encoding="utf-8").read()
if "## 29. Analyses use the normal tools" in t:
    sys.exit("AI_CONTEXT.md already contains section 29 - nothing to do.")
shutil.copyfile(path, path + ".bak")

def once(old, new, label):
    global t
    n = t.count(old)
    assert n == 1, f"anchor '{label}' found {n} times - the file differs from the one this script was written for"
    t = t.replace(old, new)

for old, new in REPLACEMENTS:
    if new is None:
        once(old, FILE_ROW + old, "file map row")
    else:
        once(old, new, old[:40])
once("\n---\n\n## 1. What the project is", "\n" + REV_LOG + "\n---\n\n## 1. What the project is", "revision log")
once("\n---\n\n## Git Handoff", "\n" + S28 + S29 + "\n---\n\n## Git Handoff", "new sections")
t = t.rstrip("\n") + "\n" + GIT_PS
open(path, "w", encoding="utf-8").write(t)
print("AI_CONTEXT.md updated (backup: " + path + ".bak). Sections 28 and 29 and the dated revision log were added.")
if os.path.exists("AI_CONTEXT_section25.md"):
    print("Note: AI_CONTEXT_section25.md is an older copy of section 25 (already inside AI_CONTEXT.md). Delete it: git rm AI_CONTEXT_section25.md")
