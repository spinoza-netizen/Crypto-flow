# AI_CONTEXT.md — Project memory for future Claude sessions  (last updated 2026-12-08, revision 21; see the revision log below)

> **SINGLE-FILE RULE:** this is the ONLY memory / documentation file. Do not create or edit any other context file (`AI_CONTEXT_*.md`, section drafts, `*.bak`, notes). New knowledge = a new numbered section added with `python add_section.py <draft>`; a correction = edit the old section here and mark replaced statements `[SUPERSEDED by §N]`. Draft heading format: `## N. Title (revision R, YYYY-MM-DD)`. Details: §9, rule 11.

> Language: English for Claudes; the final `Git Handoff` section is Persian for the owner (Windows / PowerShell).
> **Honesty note:** the Claude sessions that built this had **no browser and no access to Binance / TradingView / CoinGecko / LiveCoinWatch and could not see the owner's repository**. Everything was verified only with `node --check`, Node `vm` harnesses with stubbed DOM/canvas/fetch (including simulated pointer events), Flask test clients with fake SQLite data and a fake WebSocket. Anything that needs a real browser or real network is **[UNVERIFIED]**; anything never seen is **[NEEDS CHECK]**.


## Revision log (read this first - newest change last; dates are YYYY-MM-DD)
> The repository had exactly two commits when revisions 18-19 were written: *Initial commit* 2026-11-27 and *Liq Price calculation added to positions, and improve journal* 2026-12-01. Revisions 1-17 (sections 1-27) are all contained in them; the exact day of each older revision is not recorded - **their order is the revision number**. When two statements disagree, **the higher revision number wins**; superseded statements are marked `[SUPERSEDED by §N]` in place.

| Rev | Date | Sections | What changed |
|---|---|---|---|
| 1-17 | 2026-11-27 .. 2026-12-01 (committed) | §1-§27 | Consolidated single-server project, strategies / AASC, swings, forward tests, analyses, scaled exits, look, manual backtest, risk calculator (details below) |
| 18 | 2026-12-03 | §28 | AASC forming-candle notifications (15m only), strategy tag + sticky mode for analyses, nested-position lock fix |
| 19 | 2026-12-03 | §29 | Analyses use the normal drawing tools, S/R / range / alert alarms name the strategy, Analyses page by strategy + day + overlap detector, all UI text English, documentation merged |
| 20 | 2026-12-07 | §30 | AASC candle tags a / b / c / d (double-click a triangle, pick missed candles), strategy_tags.py, counter + export of an AI review file |
| 21 | 2026-12-08 | §31 | Alarm sound files (mp3), analysis-bar Done/Cancel, middle-button pan guard |

---

## 1. What the project is
A local **TradingView-like crypto terminal**: candle chart (Binance), watchlists, market monitor (TradingView CRYPTOCAP), LiveCoinWatch rank signals, trading journal (real + demo), candle-shape generator. Owner chats in **Persian**; **the application UI is English only** (explicit rule). Delivered as **local files** (a hosted Claude artifact blocks outbound network). Windows + PowerShell user.

Run: `pip install -r requirements.txt` (flask, requests, websocket-client) then `python main.py` → `http://127.0.0.1:5000/`.

## 2. File map (current)
| File | Role |
|---|---|
| `main.py` | **Single entry point, single port 5000.** Flask app, registers blueprints, serves pages, starts `LcwCollector` + `MarketFeed`. Routes: `/` chart, `/market` dashboard, `/lcw` signals page, `/journal`, `/candle-shape`, `/api/market*`, `/api/history`, `/api/health`, `/api/lcw/coins`. |
| `market_feed.py` | **Replaces** `dominance.py + collector.py + database.py + analytics.py`. TradingView CRYPTOCAP WebSocket (in-process thread, heartbeat echo, reconnect with back-off) → real **1-minute OHLC** in `market_data.db` table `tv_ohlc`; higher TFs aggregated from it; analytics for the dashboard; one-time backfill of the old 10-s `market_snapshots` table. |
| `lcw_collector.py` | Owner's LiveCoinWatch collector (20 s, `lcw_data.db`, 2-day retention). Only change by Claude: the two debug prints (`print(response)`, `print(coins)`) removed. |
| `lcw_signals.py` | Owner's rank-signal engine + blueprint (`/api/lcw/signals`, `/api/lcw/status`). Unchanged. UI = `lcw_preview.html` at `/lcw`. |
| `journal_api.py` | Journal blueprint: positions (real+demo), accounts, deposits/withdrawals ledger, candles, CSV export, `/journal` route. DB `journal.db`; CSV mirrors `journal.csv` + `ledger.csv`. |
| `templates/chart.html` | The chart app (single file, inline JS, canvas, no libs). **Unversioned name on purpose** (owner: the version suffix is dropped because it will change a lot; git keeps history). |
| `templates/journal.html` | Journal UI: tabs Positions / Ledger / Accounts. |
| `templates/dashboard.html` | Market monitor UI (owner's file, unchanged; consumes `/api/market` + `/api/history`). |
| `templates/lcw_preview.html` | LCW signals UI (owner's, unchanged). |
| `templates/candel_shape_viewer.html` | Candle shape viewer (the filename really is `candel_…`; no typo problem). Client-side only. Change: **Export JSON now exports rules only (no `candles` key)** → `candle_rules.json`; the generated candles are only for viewing/CSV on that page. |
| `strategy_engine.py`, `strategy_api.py`, `templates/strategies.html` | Strategies (see §14) |
| `analysis_api.py`, `templates/analyses.html` | Chart analyses: written text + drawings, highlights, notes, review reminders, frequent good / bad points (see §20, §21). DB `analysis.db`. |
| `aasc_alerts.py` | **(rev 18)** AASC notifications: `GET /api/strategy/alerts` (alerts derived from `strategy.db` signals, 15m only) + one-time migration of the AASC timeframes to 15m. Blueprint `al_bp`, `aasc_alerts.init()` is called in `main.py` before the bot starts. See §28. |
| `bt_engine.py`, `bt_data.py`, `backtest_api.py`, `bt_assets.json`, `test_backtest.py` | Manual backtest / bar replay **backend** (see §25 + Appendix A). DBs `backtest.db`, `bt_cache.db`; CSV `manual_backtest.csv`. Optional: `main.py` registers it inside `try/except ImportError`. |
| `templates/backtest_journal.html` | Manual backtest journal page at `/backtest-journal` (see §26). |
| `requirements.txt` | flask, requests, websocket-client |
| `strategy_tags.py`, `test_strategy_tags.py` | **(rev 20)** AASC candle tags a / b / c / d: blueprint `tg_bp` (register in `main.py`), table `tags` + `strategy_tags/<setup>_tags.jsonl`, counter, Markdown export for an AI review. See §30. |
| `alarm_sounds/` | **(rev 21)** your *.mp3 alarm files (folder created by main.py, served by /alarm_sounds/<file>) |
Data files (do not commit): `market_data.db`, `lcw_data.db`, `journal.db`, `journal.csv`, `ledger.csv`, `analysis.db`, `backtest.db`, `bt_cache.db`, `manual_backtest.csv`, `journal_shots/` (chart / transfer screenshots).

### 2.1 Files that were deleted as obsolete (owner confirmed "delete everything unused")
`app.py`, `lcw2.py`, `templates/index.html` (old "BTC Movers" Jinja page, port-5000 conflict) · `livecoinwatch.py` (ran at import, API-key variant) · `probe_lcw.py` (one-off probe) · `crypto_meter.py` (unused infinite loop) · `__init__.py` (unused Blueprint package `candle_shape`, belonged to the strategy program) · `dominance.py`, `collector.py`, `database.py`, `analytics.py`, old `main.py` (merged into `market_feed.py` / new `main.py`) · `lcw_server.py` (merged into new `main.py`) · every `chart-live*.html` / `chart-lite.html`.
Owner's old setup ran **two** servers (8765 and 5000) and both started `LcwCollector` → duplicate collection; now there is one.

## 3. Architecture
### 3.1 Backend
- **Market data (single source of truth):** `market_feed.SYMBOLS` = `TOTAL, TOTAL2, TOTAL3, OTHERS, BTC.D, ETH.D, USDT.D` ↔ `CRYPTOCAP:*`. Ticks are merged into the current minute candle (`tick()`); a flusher thread (every 2 s) upserts (`ON CONFLICT … h=MAX, l=MIN, c=excluded.c`), rolls minutes (new open = previous close), writes flat candles for quiet minutes while connected (last tick < 120 s), cleans after 180 days. Old `market_snapshots` (10 s) rows are converted once into 1m candles (`meta.backfilled`).
  - Endpoints: `GET /api/market/index?name=&tf=<minutes>&limit=` (OHLC, UTC buckets: epoch-aligned < 1 day, UTC day, Monday week, 1st-of-month), `GET /api/market/dominance` (rows `{name,v,v24,hist}`), `GET /api/market/status`, `GET /api/market` and `GET /api/history` (same JSON shape as the old dashboard API; computed from 1m closes), `GET /api/health`.
  - `TOTAL*` and `OTHERS` are **USD market caps** (TradingView); `*.D` are percentages. **The previous LCW-based approximation (`lcw_index`, `idx_value`, `/api/lcw/dominance`, `/api/lcw/index`) and the CoinGecko dominance fallback were removed** — never re-introduce a second calculation of dominance/TOTAL.
- **LCW:** `GET /api/lcw/coins?minutes=60` (latest snapshot + thinned price history; prices in **BTC**, `delta_*` are ratios). Collector DB `lcw_data.db`.
- **Journal** (see §8). Pages are served with `send_from_directory` from `templates/` (fallback: next to `main.py`); never `render_template` (JS braces vs Jinja).
- CORS `*` so `chart.html` also works from `file://` (then API base `http://127.0.0.1:5000`, constant `LCWB`).

### 3.2 Frontend (`templates/chart.html`)
Script order (top → bottom): constants/state → indicator math + registry → demo/custom aggregation → sources (Binance REST/WS, index charts, symbol search, demo, custom WS) → levels/alerts/zones + sidebar lists → `draw()` → pointer handlers/`setTool` → trading sessions + `initInd/initView` → ruler/positions/journal client → drag&drop/trend/oscillator-level/cursor helpers → **alarm engine** → watchlists → init line.
- Data: `TF=['1','5','15','60','240','D','W','M']`, `data[tf]=[{t,o,h,l,c,v}]`, **history length `MAX` is a setting** (100–1000, default 300; sidebar "History bars", persisted `S.vw.hist`, reload on change). **Visible bars** (`view.n`, 10…MAX, default 80) is a separate setting (sidebar + wheel zoom).
- Sources for `sym`: Binance symbol (REST klines ×8 + one combined WS; hosts `api.binance.com`/`stream.binance.com:9443`, fallback `*.binance.vision`), `IDX:<NAME>` (index charts from `/api/market/index`, refresh 20 s), `DEMO`, `CUSTOM` (user WS: 1m candle or tick).
- localStorage: `chartlite` (= `S`: `lv, al, zn, pl, cfg, ind, ses, lay, vw`), `cl_sym`, `cl_rec`, `cl_wl`, `cl_w`.
- **Draw order:** background/grid → **tolerance bands (under candles)** → candles+volume → overlay indicators → session strips → *(manual scale applied before everything via `view.man`)* → range zones → re-arm dotted lines → S/R lines + labels + axis tags → price alerts → last-price line **+ candle-close countdown tag** → position boxes/pending orders/**entry markers & closed positions** → creation guides/ghosts → ruler → oscillator panes (+ oscillator levels) → time axis → crosshair/legend. `G` (geometry + hit-test registries `G.dr`, `G.pl`, `G.sep`, `G.panes`) is rebuilt every draw; pointer handlers depend on it.

## 4. Feature inventory
Chart, 8 TFs, symbol search, demo (virtual clock, speed ×1/×10/×60), custom WS; tools: S/R, **Trend S/R**, Range, **Trend Range**, Ruler, Long, Short, Alert; indicators (SMA/EMA/BB overlay; RSI(+MA, +BB), DMI/ADX(+BB) panes, add/remove manager); trading sessions; watchlists (Manual / Crypto Dominances / Top 10 / LCW + custom manual & JSON-feed lists); positions + journal; split panes; manual vertical price scale.

## 5. Support / Resistance and Alarm logic — AUTHORITATIVE SPEC
> Owner rule: **do not change trigger / armed / disarmed / re-arm logic unless explicitly asked.** The only generalisation made (v7) is that the *level price* may come from a trend line (`lvP`); for horizontal lines it is exactly the old `l.p`.

### 5.1 Data (persisted in `S`)
- **Level** `S.lv[]`: `{id, s, p, t:'R'|'S' (cache), al, n, armed, tol|null, rearm|null, tr?:{t1,p1,t2,p2}}`. `tr` present ⇒ **trend line** (time in ms, price); `p` is kept equal to the line's current price.
- **Defaults** `S.cfg={tol:0.1, rearm:0.4}` (% of level price) — sidebar "Alarm defaults"; applied live on `input`; `rearm=max(tol,rearm)`. Per-line overrides in the row's `tol` / `re-arm` inputs. `lt(l)=l.tol??cfg.tol`; `lr(l)=max(lt(l), l.rearm??cfg.rearm)`.
- **Level price:** `lvP(l,t=nowT())` = `l.p` for horizontal; `p1+(p2-p1)*(t-t1)/(t2-t1)` for trend lines.
- One-shot **Price Alert** `S.al[]`: `{id,s,p,dir:'up'|'down',done}`. **Range** `S.zn[]`: `{id,s,lo,hi,in,tr?:{t1,p1,t2,p2,off}}` (trend range = baseline + parallel line at `+off`; bounds by `znB(z,t)`). **Oscillator levels** `S.pl[]`: `{id,k:'line'|'range',ind:<indicator id>,a,b}` (visual only, **no alarm**, shared across symbols/TFs).

### 5.2 Creation / dynamic kind
`addLv(p)`: `t = p>last?'R':'S'`, `al:true`, `n:0`, `armed = |p-last|/p·100 > cfg.tol`. **Dynamic S/R (owner rule):** `kindOf(l,p)= lvP(l)>p ? 'R' : 'S'` (above price = Resistance/red, below = Support/green; equality → Support); `l.t` is only a fallback/cache refreshed in `checkAll`. At trigger time the kind uses the side the price came from: `k = pv!=null ? (LP>pv?'R':'S') : kindOf(l,p)`.

### 5.3 `checkAll()` (called on every WS message of the open symbol and every 8 s ticker refresh)
```
for each symbol x with levels/alerts/zones/open|pending positions:
    p = price(x)   # open chart symbol -> `last` (WS / demo tick); others -> SM[x].p (8 s poll)
    pv = PV[x]; PV[x] = p
    positions: posTick(q,x,p)
    alerts: if !done and ((up and p>=a.p) or (down and p<=a.p)): done=true; yellow badge; beep(660)
    levels (al !== false):  LP = lvP(l); if trend: l.p = LP
        tl = lt(l); rr = lr(l); d = |p-LP|/LP*100
        if armed !== false:
            if d <= tl OR (pv != null and (pv-LP)*(p-LP) < 0):    # touch OR crossed between samples
                k = pv!=null ? (LP>pv?'R':'S') : kindOf(l,p)
                armed=false; n++; green badge/toast; beep(k=='R'?520:880)          # DISARM
        else if d >= rr: armed = true                                              # RE-ARM (distance from the LEVEL, not from the band edge)
        l.t = kindOf(l,p)
    zones: if trend: lo,hi = znB(z); z.in = lo <= p <= hi      # blue blinking RANGE badge, no sound
```
- **Touch tolerance** = half-width (% of level price) of the band in which price counts as touching. **Re-arm distance** = how far from the level price must move before the alarm can fire again. Alarms are **re-usable** (`n` = hit counter). Disarmed state is persisted.
- Beeps use `ensureAudio()` (owner-supplied AudioContext resume) — keep.
- **Drag & drop** of a level (`lv`, trend anchors `ta1/ta2`): on drop `armed` is recomputed exactly like at creation (`|LP-last|/LP·100 > lt(l)`) and `t=kindOf`; trigger/re-arm rules untouched.

### 5.4 Badges (watchlist, next to the asset; in-memory `BD`, click to dismiss)
Yellow **ALERT**, green **S/R**, blue blinking **RANGE**. Rows need a Binance symbol (`r.sym`); LCW/Top10 rows map `CODE→CODEUSDT` if present in `SM`; dominance rows have `IDX:` symbols (no badges).

### 5.5 Visualization (pure drawing)
Line dashed `[6,4]`, colour by dynamic kind, label `"Resistance|Support (trend) · 🔔 armed | 🔕 disarmed | alarm off"`; **tolerance band** (alpha .32 armed / .14 disarmed, 1.5-px edges, under candles, polygon for trend lines); **re-arm** = two dotted orange lines (`--wr`, `[2,5]`, bolder when disarmed) + label `re-arm ±x%`; range = translucent blue rectangle/polygon (alpha .12 / .3 inside). Draggable handles: horizontal lines (whole line), range borders (`zh/zl`), trend anchors (circles), trend-range anchors + parallel handle, oscillator levels (`pa/pb`).
Known visual issues: labels overlap for nearby levels; never checked in a real browser [UNVERIFIED].

## 6. Chart interaction (v7)
- **Tool cursors:** every armed tool has its own SVG cursor (`CUR`: sr, zn, rl, al, long, short, tsr, tzn) + a coloured hint banner (`updHint`, Esc cancels). Hover cursors: `ns-resize` (price axis, position lines, levels), `row-resize` (pane separators), `move` (anchors).
- **Vertical scale:** drag the price axis (up = zoom in, down = zoom out) → `view.man={hi,lo}`; while manual, dragging the chart also pans vertically; an "A" button on the axis or a double-click on the axis returns to auto.
- **Candle-close countdown:** under the last-price tag (`closeOf`, `fmtCd`; refreshed by a 1 s repaint timer; demo uses the virtual clock).
- **Oscillator levels/ranges:** with S/R or Range armed, click **inside an oscillator pane** (`paneAt`/`paneClick`); listed in the sidebar "Oscillator levels".
- **Trend tools:** Trend S/R = 2 clicks; Trend Range = 2 clicks (baseline) + 1 click (parallel border). Times are candle-snapped (`ptAt`).
- Split panes: pane heights (fractions per indicator id in `S.lay.h`) and DOM gutters `#g1/#g2` (widths in `cl_w`).
- Other tools/indicators/sessions: unchanged from revision 1 (Ruler, SMA/EMA/BB/RSI/DMI manager, sessions list `SES` with DST via `Intl`).

## 7. Watchlist details
- Lists in `cl_wl`; 1-hour rolling history `H[key]`. Poll: Binance ticker 8 s; `EVERY={dom:20, top:60, lcw:20, feed:30}`.
- **Crypto Dominances** ← `/api/market/dominance` only (TradingView). Rows: TOTAL, TOTAL2, TOTAL3, OTHERS (USD, `$` format, 24 h = %) and BTC.D, ETH.D, USDT.D (%, changes in **percentage points**). Click → `IDX:NAME` chart with real OHLC. If the endpoint is empty/offline the list shows a clear error (see `/api/market/status`); **no fallback**.
- **Top 10:** CoinGecko `/coins/markets` (20 requested, filtered `price>0 && market_cap>0`, first 10); fallback = LCW top by cap restricted to coins with a Binance `…USDT` pair.
- **LCW tab:** `/api/lcw/coins`; names cleaned with `clean()` (leading underscores stripped: `_SUI→SUI`); BTC-denominated (`₿`).
- Feed lists: generic JSON poll (needs CORS on the remote).

## 8. Positions, demo and journal
### 8.1 Position lifecycle (unchanged rule — **do not regress**)
Order types Market / Limit / Stop(-buy/-sell) with step banner + ghost line; form with account, **risk % of that account's equity** (presets 0.25/0.33/0.5/1/2) → size/notional/leverage/R:R. Entry time = placement (market) or fill time, **never the click time**. `scanPos` scans 1-minute candles only after the order was placed/filled (fill candle skipped; stop wins a same-candle tie); live `posTick` uses the live price. Exit = exact stop/target level. `finalize` records candles entry→exit (interval auto-chosen), MFE/MAE, R (uses `stop_initial`), `pnl_abs`.
**v7 changes:** positions are **never removed from the chart** after closing — they stay with an entry marker (▲/▼ + `BUY/SELL @price`), a box entry→exit, an exit dot and the label **TARGETED / STOPPED / CLOSED + % + R** (sidebar toggle "Show closed positions", `S.vw.closed`). Closed rows are loaded with `loadClosed()` (by symbol, or by `mode=demo&session=` for DEMO).
### 8.2 Demo mode
`DEMO` symbol: random-walk market with a **virtual clock** `VT` (`nowT()` = `VT` in demo, `Date.now()` otherwise; speed `DS` ×1/×10/×60). Positions on DEMO are real journal rows with `mode='demo'`, the virtual **Demo account** (`type='demo'`, default 1000$) and `session=DSESS`; scanning/finalizing use the in-memory demo candles (`kl1m`, `klRange`). Because the demo market lives only in the browser, **open/pending demo positions of an older page load/session are cancelled** (`POST /api/journal/demo/reset?keep=<session>`, called on page load and on every demo start; `note_exit='demo session ended'`). Journal page has a Real/Demo filter.
### 8.3 Journal server (`journal_api.py`)
- Tables: `positions` (cols incl. `mode, account_id, session, order_type, placed_time, stop_initial, risk_pct, risk_amount, equity_at_entry`), `accounts(id,name,email,exchange,type real|demo,currency)`, `transactions(account_id,ts,type deposit|withdrawal|adjustment,amount signed,note)`, `journal_candles`. `init_db()` upgrades an old DB in place and creates **Main (binance, real)** with the old `start_equity` as initial deposit and **Demo**.
- **Balance of an account = Σ transactions + Σ pnl_abs of its closed positions** (`total_assets`; `total_assets_display` like `"200$"`). Reconcile = adjustment so the balance equals the figure shown by the exchange. `GET /api/journal/accounts?format=simple` → `[{"email","exchange","total_assets":"200$"}]` (real accounts).
- Ledger = transactions + closed trades with running balance per account (`GET /api/journal/ledger?account_id&type&from&to`, CSV too). Positions list filters: `status` (comma list), `symbol`, `mode`, `account_id`, `session`, `from`, `to`.
- `journal.html`: **Positions** tab (filters: status, real/demo, account, symbol, emotion, side, dates, text; cards, $ equity curve, R curve, tables, detail with candle chart + notes), **Ledger** tab (filters, add deposit/withdrawal, statement with balance, CSV), **Accounts** tab (add/edit/delete, reconcile, per-exchange totals, JSON link).

## 9. Development Rules
**Explicit owner rules**
1. UI language English everywhere (labels, alarms, toasts, notifications, API error messages - **rev 19 re-confirmed**); chat replies Persian.
2. Alarm logic (trigger, armed/disarmed, re-arm) untouched unless explicitly requested; display-only requests stay display-only.
3. One requested change must not alter unrelated areas (WebSocket/data fetching, Watchlist, Range, Price Alert, RSI …); never remove existing features.
4. Patch the file the owner provides (an assistant/extension once failed to apply changes); do not rewrite owner files from memory.
5. S/R type is dynamic; badge colours fixed (yellow alert, green S/R, blue blinking range, next to the asset); levels/alerts/ranges per symbol; alerts unlimited; S/R alarms re-usable.
6. HTML files live in `templates/`.
7. **One program, one port (5000), one source of truth** per data type (dominance/TOTAL = TradingView CRYPTOCAP only; CoinGecko dominance fallback removed).
8. Chart file has **no version suffix** (`chart.html`).
9. Candle-shape JSON for the strategy program must **not contain the `candles` list**.
10. Documentation steps: no functional changes.
11. **SINGLE-FILE RULE.** `AI_CONTEXT.md` is the only file where project knowledge, decisions, revision history and handoff notes may be written - no `AI_CONTEXT_*.md`, `*_section*.md`, `*.bak`, `NOTES.md` or any other side file, by anyone (owner or Claude). A Claude that cannot touch the repository delivers its new text as ONE section draft whose first line is `## N. Title (revision R, YYYY-MM-DD)` (N = last section + 1, R = last revision + 1, sub-headings with `###`), plus optional file-map rows. The owner adds it with `python add_section.py <draft>` (`--summary`, `--file-row`, `--dry-run`), which also writes the revision-log row and the header date. The draft is a throw-away and is never committed (`--delete-source`). Fixing an older section = edit it in place in `AI_CONTEXT.md`. `python add_section.py check` (also run by the git pre-commit hook, `python add_section.py hook`) fails when a stray `AI_CONTEXT*` file is tracked or the numbering is broken.

**Practices followed**
Small reversible patches (`str.replace` with `assert count==1`) → `node --check` on the extracted script → `vm` harness (stubbed DOM/canvas/fetch, simulated pointer events) → Flask test client; no JS libs; `esc()` for external text in `innerHTML`; honest "tested / not tested" reports.
**Do not re-design or re-investigate:** re-arm model; dynamic S/R; per-line overrides; position timing rule; journal = SQLite + auto CSV with separate template; TradingView tick→1m OHLC pipeline; accounts/ledger model; single combined Binance WS per symbol with `*.binance.vision` fallback.

## 10. Known Issues
| # | Problem | Status / next step |
|---|---|---|
| 1 | Positions closed instantly (past click time + entry≠price) | Fixed in v6 (timing rule) [UNVERIFIED live] |
| 2 | Dominance list empty / irregular / not natural OHLC | Root causes: CoinGecko-only dependency; LCW universe approximation (jumps when coins enter/leave the ≥1000 BTC filter) and 20-s sampling. **Replaced by TradingView CRYPTOCAP 1m OHLC (`market_feed.py`)** [UNVERIFIED live]. If still wrong: check `/api/market/status` (connected, `age_seconds`, `restarts`, `last_error`) |
| 3 | TradingView feed relies on an **unofficial** WebSocket protocol | Heartbeat echo + reconnect added; the old `dominance.py` did not echo `~h~` (likely cause of periodic drops — **unconfirmed**; check old logs for "Restarting in 5 seconds"). Could break if TradingView changes it |
| 4 | Index history only starts when `market_feed` first runs (+ old `market_snapshots` backfill); 1D/1W/1M short at first | By design. Optional next step: TradingView chart-session history (`create_series`) — **unverified idea, needs a probe run on the owner's machine** |
| 5 | Dominance rows reduced to the 7 CRYPTOCAP symbols the owner already used (USDC.D, BNB.D, SOL.D, XRP.D, OTHERS.D (derived) were dropped) | More CRYPTOCAP symbols may exist [NEEDS CHECK] |
| 6 | Candles are built from ticks with 2-s DB flush; they can differ slightly from TradingView's official bars | By design |
| 7 | FIGR_HELOC-like rows in Top 10 | Filtered (price>0, mcap>0) [UNVERIFIED live] |
| 8 | LCW codes with leading underscores | `clean()`; a cleaned code could collide with another coin [NEEDS CHECK] |
| 9 | **No real-browser test of v7.** Cursors (SVG data-URI), drag & drop, trend tools, axis scale, split panes, countdown were exercised only by stubbed harnesses | Manual QA checklist §11 |
| 10 | Trend-line alarms use the line price *now* for both samples when testing a crossing (approximation) | Accepted |
| 11 | Demo: positions of an older page load are cancelled; demo state is not persisted; demo candles seeded per TF independently | By design |
| 12 | Positions: no fees/slippage/funding/partial exits; equity = deposits − withdrawals + realized P&L only (no open P&L) | Only if asked |
| 13 | Oscillator levels have no alarms, no drag across panes | By design (owner default) |
| 14 | `lcw_signals` UI exists only at `/lcw` (not embedded in the chart) | Offered, not requested |
| 15 | `setTool` is wrapped (`const _setTool=setTool; setTool=function…`) | Fragile; merge carefully if refactoring |
| 16 | Label overlap of nearby S/R lines | Open |

## 11. Manual QA checklist (none executed in a real browser)
1. `python main.py`; open `/`, `/market`, `/lcw`, `/journal`, `/candle-shape`; `/api/market/status` shows `connected:true` and growing `age_seconds` resets.
2. Watchlist → Crypto Dominances shows TOTAL/TOTAL2/TOTAL3/OTHERS/BTC.D/ETH.D/USDT.D; click a row → candle chart with TF buttons.
3. S/R: create, change defaults and per-line tol/re-arm (live), drag a line (armed recomputed), create Trend S/R and Trend Range, drag anchors.
4. Click inside the RSI pane with S/R / Range tool; verify list "Oscillator levels".
5. Drag the price axis; double-click it; check the "A" button; check the countdown under the price tag.
6. Demo (×60): open Long/Short, let it hit target/stop; position stays with TARGETED/STOPPED label; journal shows it as DEMO.
7. Journal: add account, deposit/withdraw, reconcile, filters in all three tabs.
8. `/candle-shape` → "Export rules (JSON)" has no `candles` key.

## 12. Change History (this consolidation session)
1. Audit of the whole upload → deletion list (§2.1) and decision to merge into one program; owner approved with "defaults".
2. `market_feed.py` + `main.py` (single port); journal API rewritten (accounts, ledger, demo reset, filters); `journal.html` rewritten (3 tabs); `lcw_collector.py` prints removed; `candel_shape_viewer.html` JSON export without `candles`.
3. `chart.html` (from v6, renamed): dominance from the TradingView source only; MAX/visible-bars settings; countdown; price-axis scale; tool cursors; oscillator levels; drag&drop; trend S/R & range; demo positions + journal (virtual clock, speed); accounts in the position form; closed positions + entry markers.
Before/Change/Reason/Result for earlier sessions (v1–v6) are in revision 1 of this document (git history); key results are folded into §5–§8.

## 13. Current State
Everything above is implemented and syntax/harness/Flask-tested; **nothing was run against real Binance / TradingView / LCW or in a browser**. Next step: owner deletes the files in §2.1, runs `python main.py`, works through §11 and reports problems; only then new features.

## 14. Strategies (revision 5 - AASC rebuilt from the author's specification `کندل_AACS.txt`)
Hierarchy (owner spec): **strategies > strategy > setups > offline test | edit | backtest | diagnose**. Page `/strategies` (`templates/strategies.html`); engine `strategy_engine.py` (pure, no I/O, spec in its docstring); storage + bot + API `strategy_api.py` (blueprint `st_bp`, DB `strategy.db`); tests `test_strategy_engine.py` (22) and `test_strategy_api.py` (7) - run `python test_strategy_engine.py`.
**Rule hierarchy (from the spec):** latest explicit instructions > current formulas > older documents > marked assumptions. The second-wave requirement is NOT part of AASC any more. Unresolved thresholds stay parameters (None = off). Phase 1 (detection) + Phase 2 (trade levels) + Phase 3 (backtest) are implemented; SJSC / Azrael Scythe Breakout are NOT (separate modules later).
- **Registry:** `strategy_engine.STRATEGIES` -> `aasc` > `aasc_setup1`; planned (empty) `zones` = consolidation / accumulation zones. Edited params live in `setup_params` (validated by `validate_params`).
- **Geometry (real prices, no 0-100 scaling any more):** B=|O-C|, U=H-max(O,C), D=min(O,C)-L, R=H-L. Bullish: `D >= 1.5 B` and `D > U`. Bearish: `U >= 1.5 B` and `U > D`. Body colour irrelevant. Zero body allowed (needs a strictly dominant wick). Optional, OFF by default: max minor/dominant wick ratio, min range % of price, min body/range, tick tolerance. (The old 0-100 "own-range" interpretation was WRONG and was removed; the candle-shape viewer is not used by AASC.)
- **SMA7 (separate checks, reported separately):** slope: bullish `sma7 > prev`, bearish `sma7 < prev`, flat rejects (NOT 4 consecutive bars). Position: bullish `L - R/10 < sma7 <= min(O,C)`, bearish `max(O,C) <= sma7 < H + R/10` (strict/inclusive exactly as written; the 10% is `sma.band_range_frac`).
- **States:** POTENTIAL (forming candle, provisional OHLC + SMA7; may lapse and return) -> CONFIRMED (closed candle, never changes afterwards) or INVALIDATED. Every transition is stored in `details.history`; notifications are transition-based (no repeat per tick). Backtests contain confirmed signals only (OHLC cannot rebuild intrabar states); the offline test reports the potential->confirmed funnel.
- **Variants:** SINGLE = qualifying candle; TWIN = this candle AND the previous one qualify in the same direction (newer candle = reference for trigger and stop). Both candles stay separate rows. Stats show `single_only` vs `twin` (+ per direction / timeframe / asset).
- **Trade levels (separate fields: trigger, fill, stop):** trigger bullish H / bearish L (+ optional buffer %), stop-order expiry N candles [ASSUMPTION, default 3]; initial stop **`CANDLE_EXTREME` (owner's current rule since revision 7): bullish stop = L of the setup candle, bearish = H** - the older spec model `AASC_RANGE_STOP` (L-R / H+R) is still selectable but is NOT the default (swing/orderbook/shadow stops are later); at +1R the stop moves to the entry, initial R kept; exit profiles `R_LADDER` (40% @2R, 30% @4R, 20% @7R, rest at the horizon because the HWC trend change is not available) and `SMA7_TOUCH` (partial 50% when a candle touches the SMA7 known at its start, after an advance of >= 1R; the "loses momentum" condition is NOT implemented). Profiles are independent and compared on the same signals. Horizon default 100 candles [ASSUMPTION].
- **Conservative OHLC conventions:** entry candle: stop inside its range -> stopped; inside a candle stop -> targets -> break-even move (applies from the next candle); stop-market fills at the worse of stop/open + slippage; gap through the trigger fills at the open.
- **Costs:** fee in/out 0.06% each (spec example) and slippage 0.02% [PLACEHOLDER] are parameters; results are net (`r`), with `gross_r` and `fee_r` kept. The auditable fee-break-even module of spec 11.2 is NOT built yet.
- **Metrics:** trades, win rate (+ Wilson 95% CI, small-sample flag < 30), expectancy (net R), total R, payoff, profit factor, `success_score = win_rate x payoff` (author's formula, kept), max drawdown R, longest losing streak, avg candles held, avg MFE/MAE in R, avg fees.
- **Bot (offline test):** thread `StrategyBot` scans every asset of the chart's manual watchlists x every setup timeframe (default 15m,30m,1h,2h,4h,1d; **[SUPERSEDED by §28] AASC is switched to 15m only**), re-checks forming candles every 45 s when potential tracking is on, stores detections (`mode='offline'`), simulates trades of confirmed signals each scan. Logs `in <asset> in timeframe <tf> bullish|bearish <setup> POTENTIAL|CONFIRMED|INVALIDATED`.
- **Diagnose:** `GET /api/strategy/diagnose` + page view: every candle with B/U/D, ratios, SMA7, slope, band and the exact failed rules per direction.
- **DB migration:** results of the old (wrong) rules are kept as `setup_id='aasc_setup1@v1'` and hidden (`ver` column; `SPEC_VERSION=2`); old cursors / params dropped.
- **Chart:** markers = triangle under the low (bullish) / above the high (bearish); filled = confirmed, outline + "?" = potential, "T" = twin, dim = backtest; toggle "Show strategy signals".
- **Not built / open:** optional context features (volume/OI/RSI/DMI/order book/dominance), other stop models, position sizing, funding, HWC/MWC/LWC, intrabar data for historical potential tests, `strategy_sample.py` is obsolete.
- **Not verified:** never run against real Binance or in a real browser (mock klines, Flask test client, node syntax + a stub-DOM render test only).

## 15. Swings / waves indicator (revision 5)
Goal (owner): express waves (swing highs/lows) as quantitative units usable in scenarios and strategies. The owner rejects percent-based pivots as a universal basis (a % move means different things on different assets/timeframes), so the default method is the owner's SMA7 indicator (`sma7_based_waves_indicator.txt`).
- **Method "SMA7 trend" (default):** SMA(len=7) rising (falling) for `streak`=4 consecutive bars confirms an up (down) trend at that bar; Floor = lowest BODY low (min(O,C)), Ceiling = highest BODY high of the window [i0 - lookback, i0] (i0 = first bar of the streak, lookback=6). Body-based, NOT candle Low/High. One signal per streak (option: repeat every bar). Ties -> most recent bar [ASSUMPTION about Pine `lowestbars`; verify on TradingView]. Pivots are known `streak-1` bars after the streak start (signal bar `ci`). Optional range lines (rolling body high/low while no trend). Soft warning outside 15m-1D (the original script errors there).
- **Method "Fractal / %":** the earlier left/right-bars + min-% algorithm, kept as an alternative (instances saved before this revision without a method behave as Fractal).
- **Both:** source timeframe = Chart or a higher TF (pivots mapped to the chart bar: fractal -> bar holding the extreme; SMA7 -> first/last chart bar inside the source candle depending on whether the body extreme is its open or close); legs only between consecutive OPPOSITE pivots (two floors in a row = structure HL/LL, no leg); units per leg: pct, abs, bars (source-TF candles), ratio vs previous leg, structure HH/LH/EH/HL/LL/EL, trend from the last two highs/lows; SMA streak status (e.g. rising 2/4) in the sidebar "Waves" panel; "Copy JSON".
- **Parity:** `swingFinish/smaWaves/swingCalc` (chart.html) == `strategy_engine._swing_finish/sma7_waves/swing_points`, tested on random series for both methods. Server: `GET /api/strategy/swings?method=sma7|fractal&symbol&tf&...`.
- **Not verified:** never run in a browser / against real Binance.

## 16. Strategies <-> chart, notes, AI logs, live preview (revision 6)
- **Jump to a candle:** every row of Offline test / Backtest has a chart link: `/?sym=BTCUSDT&tf=15&t=<candle open ms>`. `chart.html` reads these URL parameters at start (`JUMP`, `HL`). If the candle is older than half of the loaded window, all timeframes are downloaded with `endTime` just after it and the chart enters **history mode** (no websocket, status "History view", button **Live** returns). The candle is centred and highlighted (yellow band). `goSig()` does the same from the sidebar list without reloading when the candle is already loaded.
- **Chart sidebar "Strategy signals":** lists the signals (offline + backtest, potential included) of the current symbol/timeframe, click = jump; the selected candle has an editor: verdict (`valid / invalid / unsure / missed`) + free note; **Note a candle** = pick mode (click any candle, e.g. one that SHOULD have been AASC -> verdict `missed`). Markers show the verdict (check / cross / ? / !), candles with notes but no signal get a diamond. Markers: filled = confirmed, outline "?" = potential, "T" = twin, dim = backtest.
- **Notes:** table `notes(setup_id, symbol, tf, t)` - keyed by CANDLE, not by test run, so they survive re-running a backtest and clearing results; `GET/POST /api/strategy/notes`; signals endpoints return `note` and `verdict`.
- **AI analysis log:** `build_log()` writes Markdown (parameters as JSON, rules in plain words, statistics + breakdowns, potential funnel, verdict-vs-result table, one row per signal with O/H/L/C, B/U/D, wick ratios, SMA7 prev>now, trigger/stop/fill, result, net R, MFE/MAE, verdict, note, plus notes on non-signal candles). The bot writes one automatically every `log.every_signals` (default 100) NEW confirmed offline signals into `strategy_logs/` (counter in `meta` key `log_count:<setup>`, reset when offline results are cleared); on demand: `POST /api/strategy/logs/make`, list `GET /api/strategy/logs`, download `GET /api/strategy/logs/<name>`. Buttons on the Offline and Backtest pages.
- **Edit page live preview** (nothing is saved until Save): (1) weakest qualifying candle drawn from the current geometry + SMA band parameters (warns when `min_body_to_range` and the wick rule cannot both be satisfied); (2) trade ruler: trigger/fill, stop, break-even, ladder levels and fee + slippage cost in R for a sample candle; (3) real-data strip: `POST /api/strategy/preview` runs the UNSAVED parameters on the latest candles of any asset and marks qualifying candles, new ones (blue ring) and dropped ones (amber box) versus the saved parameters.
- **Tests:** `test_strategy_api.py` now has 10 tests (notes survive re-runs, log every N, preview diff). Stub-DOM tests of the strategies page, the chart's jump / history-mode loading and the signals panel were run during development (not shipped).
- **Not verified:** real browser, real Binance.

## 17. Audit of the backtest numbers, trade ledger, trade drawing, paper positions (revision 7)
**Audit (owner's BTCUSDT 15m sample, 2026-10-13 06:30 UTC, signal time 1791873000000 ms):** the logged numbers are reproduced EXACTLY by the code of revision 6 (`test_owner_log_is_reproduced_by_the_legacy_range_stop`): trigger 83758.42, fill 83775.2 (= trigger x 1.0002 slippage), stop 83551.68 = **L - R** (R = 103.37), R0 = 223.5, MFE 1.76R, MAE 0.532R, result breakeven_stop, net R -0.525 (gross -0.075, fees 0.45R). So the engine computed correctly from a stop rule that differed from the owner's: the older spec `AASC_RANGE_STOP`. The value 83541.34 seen in another display equals **L - 1.1 R**, i.e. a run with `stop.range_mult = 1.1`; signals did not record which parameters produced them, so that could not be attributed -> fixed below. Verify on the owner's machine: `SELECT id, mode, t, entry, stop, detected_ts FROM signals WHERE symbol='BTCUSDT' AND tf=15 AND t=1791873000000;` and `SELECT params FROM setup_params;`.
- **Rule (revision 7):** `stop.model` default **CANDLE_EXTREME** (long L / short H). `SPEC_VERSION = 3`: results of older rules are kept under `setup@v<ver>` and hidden; saved parameter sets are switched to CANDLE_EXTREME on migration (ladder, costs, etc. are kept); notes survive.
- **Definitions made explicit in `simulate()`:** R0 = |fill - initial stop| (fill includes slippage; never the trigger); MFE, MAE, targets and every per-part R use R0; every percentage is a percentage of the INITIAL position; each exit part has gross R, fee R and net R (entry fee shared pro rata; parts sum to the net R); slippage applies once (entry fill and stop-market exits, not limit targets), fees once per side. Ordering inside one candle: stop first, then targets, then the break-even move (effective from the NEXT candle); candles where that choice matters are flagged `ambiguous` in the ledger. The owner's scenario B (10% @ +1R, 40% @ +3R) is a separate run, never mixed with the logged ladder (2.5R/4R/7R).
- **Insight to keep in mind:** with stop = Low, 1R is only ~0.14% of price on that sample, so round-trip fees (0.12%) + slippage cost ~0.84R per trade; many setups will not survive costs.
- **Ledger per trade** (stored in `signals.details`): `events` (signal, trigger, fill with slippage/gap, breakeven_armed with effective candle, target / sma7_touch / stop / breakeven_stop / timeout / expired with price, fraction, r_part, fee_r_part, net_r_part), `stop_history` (initial, breakeven), `targets` (price, R, fraction, hit_t), `policy`, `mfe_price/mae_price`, `risk`, `risk_pct`. Lists omit it (`has_ledger`); `GET /api/strategy/trades?ids=` and `signals?full=1` serve it.
- **Parameter snapshots:** every signal stores `params_id` (table `param_sets`); an open trade is re-simulated with ITS snapshot, so editing Edit never changes trades already opened. AI logs list the parameter sets used and warn when several are mixed.
- **Audit endpoint:** `POST /api/strategy/audit {setup_id,symbol,tf,t,params?,profile?}` rebuilds one trade step by step on real candles with optional parameter overrides (e.g. `{"stop":{"model":"AASC_RANGE_STOP"}}`), writes nothing.
- **Chart: trades.** Open from the strategies page (link carries `sid` and `te`) or click a row in the chart list or a marker: lines for trigger (dotted), fill, initial stop (becomes a faint dotted history once the break-even stop is active), the active break-even stop (starts at the effective candle), every target (solid after it was hit, dashed otherwise), markers for entry, each partial exit with volume % and R, BE armed, stop / BE stop (X on the exit candle), timeout, final status. Modes "selected only / all visible / off". Ledger table in the sidebar. `Fit` zooms to the trade; history mode downloads candles up to the exit. Selection is synced with the strategies page through `BroadcastChannel('aasc')` (row click -> chart; marker click -> row highlight).
- **Chart: paper positions** (toolbar "Sketch Long / Sketch Short", independent of the journal Long/Short tools, of accounts and of backtests): click the entry, click the stop (target placed at the configured R:R), then drag handles: entry / stop / target (vertical, independent, must stay on the correct side), left / right edge (width), body (moves everything keeping distances). Live risk, reward, %, R:R and optional size from equity and risk %; numeric fields in the sidebar; Delete key / x button remove; Esc cancels. Stored in the chart state (`S.sp`) per symbol and shown on every timeframe of that symbol.
- **Tests:** `test_strategy_engine.py` 31, `test_strategy_api.py` 14; stub-DOM tests of the strategies page, the trade overlay, the paper-position logic and a smoke run of the real `draw()` were executed (not shipped).
- **Not verified:** real browser (mouse dragging, visual quality), real Binance, and the real candles of the owner's sample (no data/log/DB was available; the reproduction uses the numbers in the message with a path built from them).

## 18. Forward tests + G strategies (revision 8, phase 1 of the owner's roadmap)
Owner roadmap (phases, each tested before the next): **1** forward tests + G strategies (DONE here) · **2** arrow (extended) + free-hand pen tools on the chart · **3** "Analyse chart" + "Signal" (signals saved as forward tests of G-Me) · **4** Analyses page (highlights green/red strong/weak + notes, timestamps, 24 h strong -> 24 h faint -> gone after 48 h, 6-hourly blinking reminder in the right sidebar) · **5** "Explain to AI" text export (lines, zones, 15m OHLC of the 24 h; NO free-hand pen inside analyses).
- **Strategies:** `strategy_engine.STRATEGIES` now also holds `g_tcp, g_aligator, g_arzineh, g_me, g_saman, g_mra` (names G-TCP, G-Aligator, G-Arzineh, G-Me, G-Saman, G-MRA; status `forward`, NO setups, no detection engine). `FORWARD_IDS = [aasc, g_*]` = strategies selectable for forward tests. `/api/strategy/tree` returns `forward: true/false`.
- **Journal / wallets (owner decision):** every forward-test strategy has its OWN virtual wallet = an account with `type='forward'`, `accounts.fwd_strategy=<id>`, name `FWD <name>`, `FORWARD_START = 5000` USD (deposit transaction). Wallets are created automatically by `ensure_forward_wallets()` in `init_db/_migrate` (one per id in `strategy_engine.FORWARD_IDS`; `journal_api` imports `strategy_engine`). They are separate from each other and from the real (Main) / demo accounts. New column `positions.fwd_strategy`; forward test = `mode='forward'`, `fwd_strategy=<id>`, `account_id` = that wallet (forced server-side; unknown strategy -> 400). `GET /api/journal/positions` accepts `fwd_strategy=` and `mode=forward`. `accounts?format=simple` still lists only real accounts. Old forward rows with NULL account are moved into their wallet on start.
- **Chart:** order/position form has "Forward test of" (not on DEMO): none = real trade. Same lifecycle (scan, TP/SL, finalize, closed markers) as real positions. Sidebar rows show `[FWD name]`, entry labels on the chart start with `FWD name`. Names come from `/api/strategy/tree` (fallback list `FWDL`). Risk % / size use the strategy wallet equity; the hint line shows the wallet balance.
- **Strategies page:** tree node "Forward tests (all)" (summary per strategy + list) and a "Forward test" node under AASC and every G strategy: wallet balance + stats (closed, open, win rate, total R, avg R), table with chart link (`/?sym&tf&t&te`) and delete button.
- **Not verified:** real browser; `journal.html` (not uploaded) may list forward positions under "All" - check its Real/Demo filter. Tested: ast/`node --check`, Flask test client (forward create/list/patch, balances unchanged, tree).

## 19. Arrow / extended arrow / pen tools (revision 9, phase 2 of the roadmap) - chart.html only
- **Data:** `S.dx` (persisted in localStorage `chartlite` via `save()`), `S.dxCfg={col,w}`. Items: arrow `{id,s,k:'arrow',ext,col,w,t1,p1,t2,p2}` (head at point 2; `ext:true` = faint continuation to the chart edge) and pen `{id,s,k:'pen',col,w,pts:[[t,p],...]}` (free time `ptFree()`, not snapped; points >= 3 px apart, max 800/stroke, prices `toPrecision(9)` to keep localStorage small). Everything is stored as (time, price) so it follows any timeframe.
- **Code (same pattern as the sketch positions):** pure `drawDxOn(c,o,sel,draft)` (pushes hit records into `G.dx`: parts `B` body, `a`/`b` handles, `P` pen polyline), `hitDxIn`, `dxApply`, `dxEnd`, `segD`; globals `DXSEL` (selected), `DXN` (arrow being drawn), `DXP` (pen stroke in progress), `DXPK` (render-cache key of the sidebar list `#dxp`, `renderDXP()` called next to `renderSPP()` in `draw()`). Drawing happens inside `clip()` right before the overlays (`const OV=[]`).
- **Interaction:** tools `ar` (Arrow), `ax` (Ext. arrow), `pn` (Pen). `setTool` is now wrapped a THIRD time (before `toolClick`, resets `DXN/DXP`, toggles `tAR/tAX/tPN`). Arrow = click start, click end (`dxClick`). Pen = pointerdown starts `DXP`, `penMove`, `penEnd` on pointerup (tool stays active; Esc stops). Select by click (hit test runs after `hitSp`, before `hitDr`), drag endpoints/body (`moveDx`), Delete/Backspace removes, Esc deselects, `clickPlain` deselects. Colour picker `#dxC` and width `#dxW` also change the selected drawing. Sidebar "Drawings" lists them (select, remove, clear all for the symbol).
- **Tested:** `node --check`, pure functions with a mock canvas context (arrow/pen draw, hit test incl. extension, move/resize). **Not tested in a real browser** (pointer events, touch).
- **For phase 3 (analyses):** reuse `drawDxOn/hitDxIn/dxApply` with a different store (analysis.db); the pen must NOT be offered inside analyses (owner decision).

## 20. Shift-chained arrows + Analyse chart + Signal (revision 10, phase 3 of the roadmap)
- **Chained arrows (owner request, e.g. Elliott waves):** arrow tool, hold **Shift** while clicking the END point -> the arrow is created and the next one starts at that end point; release Shift and click to place the last one (Esc drops the pending segment). Arrows of one chain share `g` (group id); dragging a shared vertex (`a`/`b` handle) moves the neighbours' matching endpoints too (`nb` in `drag.dx`). Globals: `SHIFT` (keydown/keyup/blur), `DXN.ch` (chain continuation).
- **Drawing kinds** (one pure `drawDxOn/hitDxIn/dxApply` set): `arrow`, `line`, `box` (hit parts `R` edge, `a`/`b` corner handles), `text` (hit part `T`, double-click edits), `pen` (not allowed in analyses). `drawDxOn(c,...)` honours `c.alpha` (fading); `c.dx=null` = no hit records (ended analyses are not editable). `dxFind(id)` searches `S.dx` and the open analysis, `dxIsAn(id)`; tools `nar/nln/nbx/ntx` (bar above the chart, `#anbar`) draw into `AN.items` **[SUPERSEDED by §29: the bar only holds the strategy list; the normal Drawing tools draw into the analysis]**, `ar/ax/pn` into `S.dx` (`DXK` maps tool -> kind; `tool[0]==='n'` = analysis tool).
- **Backend `analysis_api.py` (`analysis.db`, blueprint `an_bp`, registered in `main.py`):** table `analyses(id, symbol, tf, created_ts, ended_ts, status open|ended, title, text, items JSON, last_edit_ts)`. `POST /api/analysis` (one open analysis per symbol: returns the open one), `PATCH` (title/text/items/status; `ended` sets `ended_ts`; reopening -> 409 if another is open), `GET ?symbol=&status=&since=&limit=`, `GET /<id>`, `DELETE`. Only symbols matching `^[A-Z0-9]{4,20}$` except DEMO/CUSTOM (owner: Binance symbols only); items limited to arrow/line/box/text, max 400 items.
- **Chart:** toolbar buttons `Analyse chart` (`anStart`) and `Signal` (`sigMenu`). Client state `AN` (open analysis of this symbol), `ANL` (ended ones loaded by `loadAn()` from `loadSym`). Items autosave 500 ms after a change (`anSave/anFlush`). `End analysis` (`anEnd`) sets `ended_ts`; visibility `anAlpha(a)`: open or < 24 h after ending = 1, 24-48 h = 0.3, later = hidden (the 1 s `sched` timer redraws). Each analysis draws a very faint time card from `created_ts` to `ended_ts||now` + a dashed vertical line at the publication time with the label `Analysis #id time - title` (`drawAnCard`). Sidebar section "Analysis" (`#anp`): title, text area, list of ended analyses with the time left.
- **Signal:** `Signal` -> Long/Short -> normal Long/Short order flow (market / limit / stop, 3 clicks) with `SIGMODE=true`: `posForm` locks "Forward test of" to **G-Me**, heading `SIGNAL`, tags `signal` (+ `an:<id>` when an analysis is open on that chart). The position uses the G-Me wallet (section 18). Not on DEMO.
- **journal.html (now handled):** forward tests are excluded from the default "Real + Demo" view and from the equity/ledger of "All accounts"; new filter option "Forward tests only"; rows/accounts show an `FWD` pill.
- **Not yet (phase 5):** "Explain to AI" text export (lines, boxes, texts + 15m OHLC of 24 h, one text file; no pen drawings).
- **Tested:** `node --check`, mock-canvas tests of draw/hit/apply for all kinds, stubbed simulation of `dxClick` (chain, group ids, analysis store), Flask test client for `analysis_api`. **Not tested in a real browser.**

## 21. Analyses page, review reminder, position lock, tools menu (revision 11, phase 4 + owner extras)
- **`/analyses` (templates/analyses.html, route in main.py `PAGES`):** list (filters: symbol, open/ended, verdict, search) + detail. Highlights only on ENDED analyses: select text, press Good strong / Good light / Bad strong / Bad light (`g2,g1,r2,r1`); each highlight has a short **tag** (datalist of earlier tags) and a note, colour can be changed, delete with X, click a highlighted word to jump to its row. Verdict (`right|partly|wrong`), free review text, `Reviewed ✓`, `Show analysis in chart` (`/?sym&tf&t&te&an=<id>`), delete. Tab "Frequent good / bad points" = `GET /api/analysis/stats` (highlight tags counted separately for green / red + verdict percentages). Open page of one analysis: `/analyses?id=<id>`.
- **`analysis_api.py` additions:** columns `highlights` (JSON `[{id,s,e,c,tag,note}]`, character offsets, validated: in range, no overlaps, colour in `HL_COLORS`), `review`, `verdict`, `reviewed_ts` (auto-migrated). Editing `text` clears the highlights unless new ones are sent. `GET /api/analysis/due`: analyses whose age <= `REVIEW_UNTIL_H` (48) and `now - (reviewed_ts or created_ts) >= REVIEW_EVERY_H` (6). `PATCH {reviewed:true}` restarts the 6 h timer.
- **chart.html reminder:** `pollDue()` (2 s after load, then every 60 s) fills the blinking banner `#anDue` at the top of the right sidebar with links to `/analyses?id=`. `?an=<id>` (`PINAN`) loads that analysis even if older than 48 h and draws it strong (`a.pin`); `loadAn()` now loads open and ended (last 72 h) analyses with two requests.
- **Position lock (journal positions, not sketch positions):** locked by default. `PUNL` (Set of unlocked ids, not persisted) - while locked the lines are NOT pushed to `G.pl`, so `hitPos()` can't drag them; `G.pz` = zone of every pending/open position (x from entry time, y min..max of entry/stop/target). Double-click inside a zone toggles lock: unlocked = white translucent shadow + glow around the whole position and lines draggable; Esc locks all. Chart label shows 🔒 / 🔓. The sidebar edit (`editPos`) is unchanged.
- **Toolbar:** `Long` bold green (`#tLG`), `Short` bold red (`#tSH`), `Sketch Long/Short` light green/red. S/R, Range, Trend S/R, Trend Range, Ruler, Arrow, Ext. arrow, Pen, colour and width are inside the `Drawing tools ▾` menu (`#dmenu`, same button ids, so all old handlers work; the menu button shows the active tool). Timeframe (`NAME[cur]`) is shown in the Long/Short chooser, the step hint and the confirm form.
- **Open questions to the owner:** (1) "Target 1 ... Target 4": the journal has a single `target` per position (multi-target only exists in strategy signals `d.targets`) - semantics not decided (partial exits? extra levels only drawn?). (2) Watchlist of DJI, DXY, NDQ, SPX, US100, US10, US500, USOIL, VIX, US10Y, XAG, XAUUSD + top-20 US stocks: needs `market_feed.py` (TradingView feed) which was not uploaded yet.
- **Tested:** `node --check` of chart/analyses scripts, Flask test client for the new endpoints (highlight validation, stats, due timing), page routes of `main.py` with stubbed collectors, pure `renderText`. **Not tested in a real browser** (selection offsets, double-click lock, dropdown, blinking).

## 22. Scaled exits, markets/forex/US-stock watchlists, log scale, order book, free navigation (revision 12)
- **Scaled exits (partial take-profits).** `positions.targets` = JSON `[{price, pct, r?, hit_t?, hit_price?}]` (pct = % of the ORIGINAL size, sum <= 100, 1-6 targets; a remainder with no target stays open until the stop / a manual close), `positions.exits` = JSON fills `[{t, price, pct, kind: target|stop|manual, n?, part, pnl_abs}]` (`part:true` = partial exit while the position stays open), `positions.part_pnl` derived server-side from the partial fills. `positions.target` = the furthest target (legacy field; a position without `targets` behaves as one target = 100%). journal_api: `clean_targets/clean_exits/prep_scaled` validate, `pos_out` returns arrays. **Balance:** closed trades count `pnl_abs` (TOTAL result), open positions count `part_pnl` -> a partial exit credits the account at once; the ledger shows each partial at its own time and the closing entry = total - partials ("(rest)").
- **chart.html:** helpers `tgList/tgDone/tgLeft/Rof/tgSum/tgMsg/tgBounds/tgEd` (price <-> R <-> % rows, used in the order form `#pTs` and in Edit `#eTs`), `lvlCheck(q,h,l)` (stop first, otherwise every unhit target reached), `lvlAct` (partial fill -> PATCH targets+exits; last fill -> `finalize(q,'target',...,{T,ex})`), `finalize` computes weighted pnl / R / average exit from all fills. Stop hit = status `stopped` even after partials; manual Close closes the rest as `closed`. Chart: every target has a line/label (`TP1 2.0R 50%`, hit ones grey with a dot), draggable when the position is unlocked (keys `t0..t5` in `G.pl`, `movePosLine/commitPosLine`). Edit has "Stop -> entry". Sidebar row: `tgSum(p)`.
- **Watchlists / forex:** `market_feed.py` has `GROUPS` (`dom`, `mkt` DJI DXY NDQ SPX US100 US10 US500 USOIL VIX US10Y XAG XAUUSD, `fx` EURUSD GBPUSD USDJPY USDCHF, `stk` top-20 US stocks) and `CANDIDATES` (name -> list of TradingView symbols; the first one TradingView accepts is used, a rejected one switches to the next candidate and the live socket reconnects; names nobody accepts go to `INVALID`, shown by `/api/market/status` -> `invalid_symbols`, `tv_symbols`). History is downloaded 8 symbols per socket. `/api/market/watch?group=`, `/api/market/groups` in main.py. Chart: watchlist tabs Markets / Forex / US Stocks (added to an already saved watchlist too), `fWatch`, symbol search finds them (`IDX:<name>` charts through `/api/market/index`), forex decimals `FXDEC`/`FXD` (5, USDJPY 3). The US stock list is the mid-2026 ranking - edit `_STK`. Stocks only have data while their market is open.
- **Log scale:** button `Log` (`S.vw.log`). All price <-> pixel conversions go through `Y()` and `priceAtY()` (`G.lg`); never write the linear formula again.
- **Order book indicator:** indicator type `ob` (`IT.ob`, add it from the indicator list): Binance spot depth snapshot (`/api/v3/depth`, 100-5000 levels, refresh 3-120 s) drawn as horizontal bars at the right edge (`drawOb`), style Bars / Cumulative, range = visible price range or +-% of price, buckets 10-200, shows the biggest walls and bids/asks totals.
- **Free navigation:** the price-axis drag (scale) and the pane separators now work while a drawing/analysis tool is active; middle mouse button or Space + drag pans anywhere; `Esc` or the analysis bar button "Move chart" **[SUPERSEDED by §29: the button was removed]** returns to free movement.
- **Tested:** `node --check`, a stubbed-DOM smoke test of the whole chart script (load + one draw with candles, scaled-exit positions, an unlocked order, analysis items, log scale, order book), `lvlCheck/lvlAct/finalize` numerics, Flask test client for journal targets/balance/ledger, market_feed group/candidate logic with a fake network. **Not tested:** a real browser, real TradingView symbol names (the candidate lists are educated guesses), real Binance depth.
- **Still open:** phase 5 "Explain to AI" (text file with all lines/boxes/texts + 15m OHLC of the 24 h of an analysis).

## 23. Chart look, watchlist keys, journal "All data" (revision 13)
- **Chart look (chart.html):** `S.look = {bg, grid, h, v}` (defaults `#000000`, `#4b5563`, both grids on; `bg/grid = null` = follow the theme). `C()` (the colour helper inside `draw()`) returns `S.look.bg` for `--bg`, `S.look.grid` for `--gr`, and light text colours when the background is dark (`lumOf`). New time grid: vertical lines at every time label (`H - th` high). Settings: the gear button `#lkB` on the chart (top-left) opens `#lkP` (background / grid colour pickers + presets, horizontal / vertical grid switches, reset). All price grid lines also use `--gr`.
- **Keyboard (global, ignored in inputs and with Ctrl/Alt/Meta):** `S` or `Space` (tap) = next symbol of the active watchlist, `W` = previous symbol, `D` = next watchlist tab, `A` = previous tab (`e.code`, so any keyboard layout). Space held + drag still pans: `SPACEUSED` tells a tap from a pan. `wlSyms()/wlStep(d)/wlTab(d)`; the current symbol's row has class `cur` in the watchlist.
- **journal.html:** button "All data" in the position panel (every stored field, value, state: recorded / NOT recorded / filled later / optional / n/a, plus the candle count) and "Data coverage" in the filter bar (per field: how many positions of the current filter have it). The dictionary is `FIELDS` (key, label, group, when it applies, description); add new journal columns there. `NEVER` lists what the system does not collect at all (fees, leverage, real fill price / slippage, exchange order id, strategy of REAL trades, market session at entry, link to the analysis, screenshot, reason for a manual close). Known gap found with it: `session` is only stored for DEMO positions.
- **Tested:** `node --check`, stubbed-DOM smoke load of chart.html / journal.html / analyses.html, a key simulation against the real chart script (S/W/D/A, Space tap vs pan, Ctrl+S, typing in an input), pure renderers of the journal panels with closed/open/broken/demo positions. **Not tested in a real browser.**

## 24. Very dark black theme with thin white card lines (revision 14)
- All four pages (chart, journal, analyses, strategies) force a black theme regardless of the OS theme: `html:root:root{--bg:#000;--pn:#050505;--tx:#e6e8ec;--mu:#8b93a3;--gr:rgba(255,255,255,.22);--ln:rgba(255,255,255,.6);color-scheme:dark}` at the end of each `<style>` (the doubled `:root` beats the `prefers-color-scheme` rule). `--gr` = subtle outlines of buttons / inputs / table rows, `--ln` = the thin WHITE lines that separate cards and panels (toolbar, sidebar sections `#side h4`, watchlist `#wl`, `.gut` gutters, popovers `#pm #lkP #dmenu #sg`, `.box/.card/header` on the other pages; strategies.html uses `--line`). To change the line brightness edit `--ln`.
- chart.html canvas: `C('--gr')` now returns `S.look.grid` or `#2a2e39` (never the white UI line colour); background / grid are still set with the gear button on the chart.
- **Tested:** CSS brace balance, `node --check`, chart smoke tests. **Not seen in a real browser** - check contrast of any element that hard-codes a colour.

## 25. Manual backtest / bar replay (revision 15) - BACKEND ONLY, frontend not built yet
Owner goal: a trader replays a hidden random period of a reputable asset (BTC, ETH, stocks, gold ...) on a 15m chart, steps forward with the arrow key, opens a position at a pause, presses Play, sees each candle form, pauses to take profit, or lets the target / stop hit; every position goes into a **manual backtest journal**. The owner knows past charts, so the **date must never be visible** (honest test).
- **Files:** `bt_engine.py` (pure: bucket/aggregation, `Aggregator`, position lifecycle `new_position/fill/process_candle/manual_close/force_close/cancel`, `stats`), `bt_data.py` (providers `binance` / `yahoo` / `csv`, chunked disk cache `bt_cache.db`, `Feed`), `backtest_api.py` (blueprint `bt_bp`, `Session`, DB `backtest.db`, journal, CSV `manual_backtest.csv`, route `/backtest-journal`), `bt_assets.json` (asset list, edit freely), `test_backtest.py` (175 checks, fake provider, no network), `BACKTEST_API.md` (contract for the frontend). Register: `import backtest_api; app.register_blueprint(backtest_api.bt_bp)` in `main.py`. No new pip dependency.
- **Design decisions (do not re-open):** the market is played in BASE candles (1m Binance, 5m Yahoo/CSV); chart TFs are aggregated from them so a 15m candle forms live. **No look-ahead:** the server only sends candles up to the cursor; no rewind. **Hidden date:** fake time = real + hidden multiple of 7 days (hour and weekday real); optional `mask_price` (hidden price/volume scale, qty scaled inversely so $ P&L stays consistent) and `hide_asset`; real asset/dates/prices appear only after `POST /sessions/<id>/end`. Active sessions are excluded from the default journal and the CSV. All trading logic is server-side (the chart must not scan these positions itself). Step key = `advance{unit:"candle"}`; Play = repeated `advance{unit:"base", frames:true}`; playback stops on `filled/target/stop/closed` events.
- **Layered history:** completed TF candles come from native klines (or are derived from base); the forming candle at the start is built from a mid layer (Binance 1h, Yahoo D) + base candles, so W/M need few requests. Verified against raw-minute ground truth for 1/5/15/60/240/D/W/M.
- **Fills (conservative):** stop first inside a candle, gap -> open, targets limit at max(target, open), fill candle of a pending order only checks the stop, `ambiguous` flag when stop and target share a candle, fee 0.05 % per side default, R0 = |fill - initial stop|. Scaled exits (up to 6 targets), manual partial close, `be_r` break-even (effective next candle).
- **Assets:** crypto + gold (PAXGUSDT) via Binance (full history); stocks via Yahoo (only ~60 days of 5m) or the owner's CSV files for deep history.
- **Not built:** frontend (chart backtest mode, `backtest_journal.html`), rewind, funding/margin/liquidation, order expiry. **Not verified:** real Binance / Yahoo requests (parsers only tested with mocked responses), real browser, CORS for `file://` POST/PATCH (depends on how `main.py` sets CORS - check preflight).

## 26. Manual backtest FRONTEND (revision 16) - chart backtest mode + `/backtest-journal`
Update to §25: the frontend listed there as "Not built" is built now (chart.html + backtest_journal.html + main.py). It follows `BACKTEST_API.md` (Appendix A) exactly; the Python backend files of §25 were NOT in the session that wrote this (only the two .md files arrived), so it was tested against a mock server that implements the documented contract, not against the real engine.
- **main.py:** `/backtest-journal` is in `PAGES`; `backtest_api` is imported in `try/except ImportError` AFTER the PAGES loop (so the page route of main.py wins and the app still starts without the backend files; the Backtest dialog then says what is missing).
- **chart.html - globals:** `var BT` (null or the running session: `id, asset, hide, mask, decimals, tf, balance, unrealized, price, cursor_t, end, playing, busy, speed, prev (symbol to return to), log, risk, strat`), `var BTP` (the session's positions as VIEW objects built by `btView()`: `bt:1, pid, id:'bt<pid>', symbol, entry, stop, stop_initial, target, targets[{price,pct,hit_t}], exits, entry_time, placed_time, size, _s = raw server position`). The chart symbol is `'BT:<sessionId>'` (so drawings/levels are per session; `anOk()` is false, `loadSG/loadClosed/hbars` are skipped, `fmtSym` shows the asset name or `BT`). `nowT()` returns `BT.cursor_t` (bar countdown runs on the fake clock). `stop()` ends backtest mode on the client only (`btOff()`; the session stays active on the server and can be resumed with the dialog or `/?bt=<id>`).
- **Flow:** toolbar `Backtest` -> `btDialog()` (asset / random / random group, TF, equity, fee, slippage, history bars, hide asset, mask prices, resume list) -> `POST /api/bt/sessions` -> `btStart()`. Bar `#btbar`: Step (`advance{unit:candle}`; keys Right / Shift+Right = 5), Play / Pause (Space; repeated `advance{unit:base, n:speed, frames:true}`, the frames are animated, playback stops by itself on `stopped:"event"` / end of data), speed 1x/3x/10x/30x, Leave, End session (`btEnd` -> result dialog with the revealed asset, real dates, stats, price scale -> back to the previous symbol). TF buttons -> `btSetTF()` (`GET /chart?tf=`). Long / Short use the normal 3-click flow, then `btPosForm()` (risk %, TP rows via `tgEd`, break-even after R, strategy / emotion / tags / entry reason) -> `POST /positions`. Sidebar section "Backtest" (`#btp`): open / pending positions with Close 25 % / 50 % / Close, BE, Cancel order, last closed, last events. Positions are drawn by the NORMAL position drawing code (`POS.concat(BTP)` inside `draw()`: lock / double-click to unlock, drag stop and targets -> `btCommitLine()` -> `PATCH /positions/<pid>`; the entry of a pending order cannot be dragged); closed ones are markers with the net R (`drawBTClosed`). The chart never scans these positions (`scanPos/posTick/checkAll` only see `POS`).
- **Honesty rules implemented:** `btFmtT` shows only `HH:MM` (UTC), the weekday for D, `-N` for W / M; no date anywhere; prices / P&L / R only from the server; no live feed, no pre-fetch, no rewind.
- **backtest_journal.html:** tabs Journal (filters session / asset / side / result / strategy / emotion / cancelled / running sessions; stats cards rendered GENERICALLY from `stats` (nested objects flattened, arrays = ranges) because the real key names were not known; table; detail with numbers, exits, position log, candle snapshot canvas with entry / stop / targets, editable notes -> `PATCH /positions/<pid>`) and Sessions (resume link `/?bt=<id>`, show trades, delete). Times: `*_real` strings when revealed, otherwise weekday + HH:MM UTC.
- **Tested:** `node --check`, stubbed-DOM load, a full client run against a mock server (start, step, market order through the real form, client validation, draw with locked / unlocked BT position, stop drag -> PATCH, Play until an event pauses it, TF switch, End -> result dialog -> back to the previous symbol), the journal page against mock data, main.py without the backend files. **Not tested:** the real backend, a real browser, CORS preflight for POST/PATCH from `file://`.
- **To verify when the real backend is available (response shapes inferred from the document):** `PATCH /positions/<pid>` returns `{position}` or the position (handled both), `close` / `cancel` return `events` (handled, then `GET /sessions/<id>` refreshes everything), `GET /sessions/<id>/chart` returns `{candles}` or an array (both handled), `GET /sessions` returns an array or `{sessions}` (both handled), keys of `stats`, `log` entry fields, candle format in `/journal/<pid>` (`candles.c` as arrays or objects, both handled). A good integration test: run the chart + `test_backtest.py`'s fake provider.

## Appendix A - BACKTEST_API.md (contract of `/api/bt/*`, copied as delivered)
#### Manual backtest (bar replay) — API for the frontend

Server files: `bt_engine.py` (pure engine) · `bt_data.py` (data sources + cache) · `backtest_api.py` (blueprint `bt_bp`) · `bt_assets.json` (asset list) · `test_backtest.py`.
Base URL = the same server (`LCWB` on `file://`). All bodies / responses are JSON. Errors: `{"error": "message"}` with 400 / 404 / 502 — show the message to the user.

##### 0. Rules the frontend must respect (honesty)
1. **Never show a date.** Times are fake (`t` = real + a hidden multiple of 7 days): the **hour and weekday are real**, the date is not. Show time-of-day (and maybe weekday) only. Hide month/year in the time axis, crosshair, tooltips, position labels.
2. The server sends **no candle beyond the cursor**. There is no rewind (by design). Do not cache or pre-fetch anything.
3. All prices coming from the server are already in the "chart universe" (masked when `mask_price` is on). Send prices back exactly as displayed. **Never compute P&L from prices in JS** — use `pnl_net`, `r_net`, `unrealized` from the server (they are in real $/R and consistent).
4. All trading logic (fills, stop, targets, break-even) runs **on the server**. For positions of a backtest session the chart must NOT run `scanPos` / `posTick` / `checkAll`; it only draws what the server returns.
5. Do not show the asset name if `session.asset === null` (hidden mode).

##### 1. Concepts
* The market is played in **base candles** (1m for Binance assets, 5m for Yahoo/CSV stocks). A 15m chart therefore *forms candle by candle*.
* `t` of a candle = open time (fake UTC ms). Candle = `[t, o, h, l, c, v]`.
* **Step** (right-arrow key) = `advance {unit:"candle", n:1, tf:<chart tf>}` → the current forming candle is completed (or one full candle when sitting on a boundary).
* **Play** = repeated `advance {unit:"base", n:k, frames:true}` calls (e.g. every 250 ms); animate `frames`. It stops by itself when a position is filled / hits a target / hits the stop (`stopped:"event"`) → the UI shows a toast and switches the Play button to Pause.
* **Pause** = stop calling. The market price is `session.price` / the close of the last forming 1m candle; "market" orders fill there.

##### 2. Endpoints
###### `GET /api/bt/assets`
`{"assets":[{id,name,group,source,base,decimals}], "tfs":["1","5","15","60","240","D","W","M"]}` — for the asset picker (group = crypto / stock / commodity).

###### `POST /api/bt/sessions`  → create
Body (all optional):
```json
{"asset":"random" | "BTCUSDT", "group":"crypto", "assets":["BTCUSDT","ETHUSDT"],
 "tf":"15", "warmup":300, "equity":10000, "fee_pct":0.05, "slip_pct":0,
 "hide_asset":false, "mask_price":false,
 "min_history_days":60, "min_forward_days":3, "date_from":"2021-01-01", "date_to":"2025-06-30", "seed":123}
```
`random` picks an asset (filtered by `group` / `assets`) and a random start inside its history. `hide_asset` hides the symbol, `mask_price` multiplies every price (and volume) by a hidden random factor — recommended for honest tests because a trader recognises "BTC at 28k". `warmup` = completed bars of history per TF. Response: `{"session": <state>, "candles": [[t,o,h,l,c,v],...]}` for `tf` (last forming candle included).

###### `GET /api/bt/sessions/<sid>` → state
```json
{"id","status":"active|ended","tf","base","tfs":[...],"asset":{id,name,group}|null,"hide_asset","mask_price",
 "cursor_t","price","decimals","equity0","balance","unrealized","fee_pct","slip_pct","end_of_data",
 "positions":[<position>,...]}
```
`decimals` = price decimals to display. Positions include pending / open / closed / cancelled (draw closed ones as markers like today).

###### `GET /api/bt/sessions/<sid>/chart?tf=60&limit=500`
Full series for a timeframe (use it when the user switches TF). Last element = the forming candle. Also stores `tf` as the session's current TF.

###### `POST /api/bt/sessions/<sid>/advance`
Body: `{"n":1, "unit":"candle"|"base", "tf":"15", "stop_on_event":true, "frames":false}`
```json
{"stopped":"done|event|end_of_data|max_steps","steps":4,"completed":1,"cursor_t","price",
 "events":[{"kind","pos_id","t","price","qty","pct","pnl","r","n","step"}],
 "updates":[[t,o,h,l,c,v],...],          // candles of `tf` that changed: replace by t, or append
 "frames":[[t,o,h,l,c,v,isNew],...],     // only if frames:true, forming candle after EACH base step
 "balance","unrealized","positions":[<changed positions>],"end_of_data"}
```
* Merge `updates` into your array: same `t` → replace, newer `t` → push.
* `frames` (≤ 2000) are for smooth animation: `isNew=1` means that step opened a new candle.
* Event kinds: `filled` (order filled), `target` (a TP hit, `n` = target number), `stop`, `partial` (manual partial close), `closed` (position finished, has `result`), `cancelled`, `be_armed` (info only, does not stop playback).
* `n` is capped by 5000 base candles per call. `end_of_data:true` = no more history (stop playing).

###### `POST /api/bt/sessions/<sid>/positions` → open an order
```json
{"side":"long|short","order_type":"market|limit|stop","price":null,
 "stop":123.4,"targets":[{"price":130,"pct":50},{"price":140,"pct":50}],
 "risk_pct":1 | "risk_amount":100 | "qty":0.5,
 "be_r":1, "tf":"15",
 "strategy":"","tags":[],"note":"","emotion":"","mistake":"","rating":3,"entry_reason":""}
```
`price` is required for limit/stop. Validation: long stop below entry, targets above; buy limit below price, buy stop above price (mirrored for short); target `pct` sums ≤ 100 (one target may omit `pct` = 100). Size = risk / |entry − stop| (default risk 1 % of the session balance). Returns `{"position","events","balance"}`; a market order is filled immediately (`events:[filled]`).

###### Manage positions
* `POST /api/bt/positions/<pid>/close` body `{"pct":100}` — "save profit": market-close `pct` % of the original size (partial allowed).
* `POST /api/bt/positions/<pid>/cancel` — cancel a pending order.
* `PATCH /api/bt/positions/<pid>` — `{"stop":..}` (open/pending; must stay on the safe side of the current price), `{"targets":[...]}` (replaces only the **not yet hit** targets), `{"be_r":1}`, and the journal note fields (`strategy,tags,note,emotion,mistake,rating,entry_reason`) — notes can be edited any time, also after the session ended.

###### `POST /api/bt/sessions/<sid>/end` → finish and reveal
Open positions are closed at the last price (`result:"closed"`, kind `session_end`), pending ones cancelled. Response: `{"asset":{...},"start_real":"2022-03-14 09:15","end_real":...,"stats":{...},"price_scale":..}`. Show it in a "Session result" dialog. Only now are real asset / dates / prices visible in the journal.

###### Sessions
`GET /api/bt/sessions` (list: id, status, asset (null while hidden & active), positions, trades, total_r, pnl) · `GET /api/bt/sessions/<sid>` also **resumes** a session after a server restart (candles are re-built from the cache) · `DELETE /api/bt/sessions/<sid>`.

###### Journal
* `GET /api/bt/journal?session_id=&asset=&side=&result=&strategy=&emotion=&cancelled=1&include_active=1` → `{"positions":[...],"stats":{...}}`. By default only **ended** sessions are listed; `include_active=1` adds running sessions (masked prices, fake dates, no `*_real`). `asset` filter works for ended sessions only.
* `GET /api/bt/journal/<pid>` → position + `candles:{tf,c:[...]}` (snapshot around the trade) + `log` (placed, filled, stop_moved, targets_changed, be_armed, exits…).
* `GET /api/bt/journal.csv` → `manual_backtest.csv` (also mirrored on disk after every session end / note edit; finished sessions only).
* Page route `/backtest-journal` serves `templates/backtest_journal.html` (to be written by the frontend).

##### 3. Position object (fields the UI needs)
`id, n, session_id, side, order_type, status (pending|open|closed|cancelled), result (targeted|stopped|closed|cancelled|null), tf, order_price, entry_price, stop, stop_initial, targets[{price,pct,hit,hit_t,hit_price}], qty0, qty, notional, leverage, risk_amount, risk_pct, balance_at_entry, fee_pct, slip_pct, placed_t, entry_t, exit_t, exits[{t,price,pct,kind(target|stop|manual|session_end),n,pnl,r,fee}], fees, pnl_gross, pnl_net, r_gross, r_net, mfe_r, mae_r, bars_held, be_r, be_armed, ambiguous, unrealized, strategy, tags, note, emotion, mistake, rating, entry_reason`; journal rows add `asset, asset_name, group, revealed, placed_real, entry_real, exit_real`.
`t` fields are open times of the **base candle** in which the thing happened → map to the chart candle with `bucketOpen(tf, t)`.
`ambiguous:true` = in one candle both the stop and a target were touched; the engine assumed the stop (conservative).

##### 4. Fill model (so the UI can explain results)
Market: last close ± slippage · Limit: min(limit, open) (long) / max (short) · Stop entry: max(stop, open) + slippage · Stop loss: checked first in a candle, gap → fills at the open (worse than −1R is possible) + slippage · Targets: limit fills at max(target, open) (long) · On the fill candle of a pending order only the stop can fire · Fees `fee_pct` on both sides (default 0.05 %) · `be_r`: stop → entry once price moved `be_r`·R0, effective from the NEXT candle · R0 = |fill − initial stop| · `r_net` = net P&L / (qty × R0).

##### 5. Suggested UI flow
1. "Backtest" button in the chart → dialog: asset (list / Random / Random in group), TF, equity, risk %, fee, checkboxes *Hide asset*, *Mask prices* → `POST /sessions`; chart enters backtest mode (symbol label `BT`, no live WS, no date in the axis).
2. `→` key = step 1 candle, `Shift+→` = 5, hold = repeat. **Play/Pause** button + speed (`n` = 1, 3, 10, 30 base candles per 250 ms call).
3. Long/Short tools as today → `POST /positions`; lines/boxes drawn from the returned position; dragging the stop/targets of an open position → `PATCH`.
4. Toolbar: **Close 25 / 50 / 100 %** (= `close`), **Cancel order**, **End session**.
5. Panel: balance, unrealized, open positions, last events. On `stopped:"event"` → pause + toast ("TP1 hit +1.2R" / "Stopped −1R").
6. Journal page: filters, stats cards (win rate + CI, expectancy R, profit factor, max DD R), table, detail with the snapshot candles and the position log, editable notes.

##### 6. Not built / limits
No rewind · stocks/forex only through Yahoo (≈ 60 days of 5m intraday) or your own CSV files (`"source":"csv","file":"bt_data/AAPL_5m.csv","base":5`, columns `time,open,high,low,close,volume`) · gold = PAXG (Binance, 24/7) · no funding, no margin/liquidation model · no order expiry · no multi-position netting · Binance / Yahoo network code is **[UNVERIFIED]** (no network in the build sandbox).


## 27. Risk & leverage calculator, exchange profiles, fee-aware journal, Trade log (revision 17)
Owner needs: every trade is leveraged, so fees, leverage, margin and the liquidation price must be in the journal and the P&L / R must be NET of fees; the old Excel "Trade log" (58 columns) must be covered. The Excel file was password-encrypted and could not be read - the owner typed the column list instead (§ columns below).
- **Calculator = the owner's Pine indicator "Position Leverage & Risk Calculator", moved into the Long / Short order form** (chart.html `riskCalc`, `rcMount`, `rcOut`; same block in the backtest order form). Size is chosen so that the NET loss at the stop (price move + opening fee + closing fee) equals the risk exactly: `notional = risk / (|E-S|/E + feeOpen + (S/E)*feeClose)`; the highest integer leverage whose liquidation is still beyond the stop by the safety buffer (% of entry) is proposed (Auto) or a manual leverage / manual MMR is used; isolated-margin closed-form liquidation `rcLiq`. Verified against an independent Python port of the Pine script (6 cases incl. long/short/too-large). A stop-out is exactly -1R (-risk $). Outputs: status (SAFE / WARNING / DANGER), quantity, position value, leverage, margin, opening fee, liquidation price, stop-liquidation gap, MMR, net loss at the stop, margin left, per-target R:R + net $ + R of the risk, planned total R. DANGER (liquidation before the stop) / NO SAFE LEVERAGE / NOTIONAL TOO LARGE block the order. The chart draws an orange dotted LIQ line + tag; the sidebar row shows the leverage. Settings are remembered in `S.rc` (on / exchange / leverage mode / MMR mode / buffer).
- **Exchange profiles** (journal.db table `exchanges`, API `/api/journal/exchanges` GET/POST(copy_from)/PATCH/DELETE, `/<id>/reset`): `fee_open`, `fee_close` (fractions), `safety_pct`, `tiers [{upto, max_lev, mmr}]` (the first tier whose `upto` is above the position value; the last one is inclusive). Seeded with **Bitunix** (the Pine numbers: 0.05 % / 0.05 %, buffer 0.5 %, 11 tiers up to $200 M). Edit / add / duplicate / delete / reset / make default in the gear editor `#xpm` (`xpEditor`) next to the calculator. A position copies the numbers it was opened with (`exchange`, `fee_open_rate`, `fee_close_rate`), so later profile edits never change old trades. The profile of an account is preselected by matching `accounts.exchange` with the profile name.
- **Fee-aware positions (new columns in `positions`):** `exchange, leverage, margin, liq_price, fee_open_rate, fee_close_rate, fees, pnl_gross, strategy, entry_type, exit_type, tracking, mistake, ps_tag, rating, shot_entry, shot_exit` (auto-migrated). For a position that has fee rates `pnl_abs` is NET and `r_multiple = net / risk_amount` (`risk_amount` = planned net loss at the stop); each exit fill pays its share of the opening fee plus its own closing fee (`fillNet / fillFees`, used by `lvlAct` partial exits and `finalize`); `pnl_gross`, `fees`, `exit_type` (TP / SL / BE when the stop was moved to the entry / Manual) are written when it closes; the account balance and ledger therefore include fees. Positions without fee rates (old ones, or calculator switched off) keep the old gross numbers.
- **Screenshots:** the chart saves a JPEG of the main canvas when a position is opened / a pending order fills (`shot('entry')`) and when it closes (`shot('exit')`); files in `journal_shots/`, `POST /api/journal/positions/<id>/shot`, `POST /api/journal/transactions/<id>/shot` (transfer proof, uploaded from the ledger form, shrunk in the browser), `GET /api/journal/shots/<file>`; max 900 KB, only jpeg / png / webp data URLs, path-safe names; the ledger rows carry `shot`.
- **journal.html "Trade log" tab:** the owner's 58 columns in his order, with TP1-TP5 inserted after "Take Profit Price" (63 columns, `LOGCOLS`); one row per position (scaled exits are shown as TP1..TP5 cells `30%>R:R3`, `100%>R:R2`, `-` = unused; max 5), plus deposit / withdrawal rows (Amount, New Balance, Transfer ScreenShot); filters (account, real / demo / forward, strategy, needs review, transfers); CSV `trade_log.csv` (UTF-8 BOM, same order) built in the browser. Agreed formulas: Position to ACC % = order value / equity before x100; Planned SL % = |entry-stop|/entry x100; % of ACC Risked = risk $ / equity before; Planned Return (R) = planned net profit of the targets (fees included) / risk $; Actual Return = net / risk $ (fee-aware) or the stored R; Trade Gain % = net / margin x100; Account Change % = net / equity before x100; New Balance = ledger balance after the closing entry; times use the browser time zone; Strategy = fixed list AASC, G-TCP, G-Aligator, G-Arzineh, G-Me, G-Saman, G-MRA (forward tests map their id to the label); Entry Type = Market / Limit / Stop (default from the order type); Order Type = the order type; Tag = the order form's tags. W/L = net > 0 (PROVISIONAL, the owner will decide about break-even later).
- **Manual review fields + red warnings:** the position panel has a Review box (Strategy, Exit type, Tracking, Mistake, PS Tag, Rating). Tracking and Mistake are filled by hand after the trade (the owner used to type defaults); closed real / forward trades with an empty Tracking or Mistake get a red warning in the Trade log (red cells), a red banner on the Positions tab ("N closed trades still need Tracking / Mistake" -> opens the Trade log filtered), and a red review box. Demo positions are not nagged. The "All data" panel / coverage know all new fields; the "never collected" list no longer lists fees / leverage / strategy / screenshots.
- **Backtest:** the same calculator is in the backtest order form and sends `qty` (not `risk_pct`); the backtest engine itself still uses the session's `fee_pct` and has no leverage / liquidation model.
- **Tested (rebuilt after an environment reset):** Flask test client for exchanges CRUD / validation, new position fields, screenshots (+ path trick, size, non-image), ledger shot, CSV header; calculator vs the Python Pine port; the real order form with a fake journal server (size, leverage, margin, liquidation, POST fields, entry / exit screenshots, stop-out = exactly -1.000000R, short scaled exit net of fees = hand calculation); backtest form sends qty; exchange editor renders; Trade log test with fee-aware / open (5 targets) / forward / demo / cancelled / old positions and transfers (formulas, filters, CSV, warnings); draw with a leveraged position; every page loads in the stubbed DOM. **Not tested:** a real browser (layout of the new blocks, canvas toDataURL size), a real Bitunix liquidation (the closed-form formula is the owner's; the exchange may differ slightly), the file upload dialog.
- **Open / later:** W/L rule with a break-even class; PS Tag meaning (kept as a free text); adding new strategies to the fixed list (STRATS in journal.html, FWDL in chart.html comes from the strategy registry); fee / leverage in the backtest engine (needs backend changes).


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

## 30. AASC candle tags a / b / c / d + export for AI review (revision 20, 2026-12-07)
**Date: 2026-12-07 - newer than section 29.** Goal (owner): hand-label chart candles so that the AASC detector can be tuned with an AI chat ("make the strategies more precise").
- **Tags:** `a` = AASC candle and its trade reached the target · `b` = AASC setup candle, target NOT reached · `c` = NOT an AASC candle (reasons in a text box) · `d` = a VALID AASC candle that the program did NOT detect (picked by hand).
- **Backend `strategy_tags.py`** (own blueprint `tg_bp`, like `aasc_alerts.py`; `strategy_api.py` and `strategy_engine.py` are NOT modified). Register in `main.py`: `from strategy_tags import tg_bp` + `app.register_blueprint(tg_bp)`. Table `tags` in `strategy.db` (PK setup + symbol + tf + candle time) and a mirror file `strategy_tags/<setup>_tags.jsonl` rewritten after every change. Each tag stores the candle, the program's own explanation re-evaluated at tagging time (`eng.evaluate`: B / U / D / R, SMA7 now / previous / slope, `failed` rules per direction, whether the previous candle qualifies for TWIN), whether the program detects it (`program.detects`: true / false / null when Binance could not be reached - then the candle comes from the chart), the stored signal / trade summary (status, result, net R, MFE / MAE, targets hit) and `params_id`. A signal is judged with the parameter set that produced it (`details.params_id`), a candle without a signal with the current parameters (`snap_params`).
- **Notes kept in sync** (chart markers and the AI logs of section 16 keep working): a, b -> verdict `valid`, c -> `invalid`, d -> `missed`, note text `"[x] reason"`. Removing a tag removes the note only if it still starts with `[a]`..`[d]` (a note the owner edited by hand is kept).
- **API:** `GET /api/strategy/tags?setup_id&symbol&tf` (letters drawn on the chart) · `POST /api/strategy/tags {setup_id,symbol,tf,t,tag:a|b|c|d|'' (= remove),reason,candle?}` · `GET /api/strategy/tags/status` (counts, `since_export`, `threshold`, `due`) · `POST /api/strategy/tags/config {threshold}` (5-100000, default 200) · `GET /api/strategy/tags/export[?mark=0]` (Markdown download, also copied into `strategy_logs/`; marks the tags as exported unless `mark=0`).
- **Export file:** starts with instructions for the AI: (1) open the repository, read `AI_CONTEXT.md` (revision log, section 9, the AASC sections 14 / 16 / 17 / 28 / 29) and `strategy_engine.py`; (2) study the labelled candles; (3) find what is programmed wrong (bugs, thresholds, missing conditions) and keep choices as parameters (`None` = off); (4) do not fit blindly to few samples; (5) return the corrected files rewritten completely, bump `SPEC_VERSION` if the rules change, keep all tests green and add regression tests from the labelled candles; (6) report the error rate before / after; (7) change nothing unrelated. Then: tag legend, a baseline table (correct detections, false negatives = a / b / d not detected, false positives = c detected, **error rate = (FP + FN) / judged**), every parameter set used (plain words + JSON), and one JSON object per tagged candle (floats rounded to 10 significant digits).
- **Chart (`templates/chart.html`):** toolbar icon `#tTG` (tag icon, red `!` badge when the export is due) opens the floating window **Tag log** (strategy select - only AASC has a detector; counts; progress to the threshold; **Mark a missed candle (d)** = click a candle, Esc cancels; **Export results**; threshold field). **Double-click a signal triangle** opens the floating tag form (radio a / b / c / d, reasons text box, Save / Remove / Cancel; a or b is pre-selected from the stored trade result). Tagged triangles show `[a]`..`[d]` before the label, tagged candles without a signal show the letter above their diamond. When `since_export >= threshold` a purple toast + sound + Notifications > Signals > Recent entry is raised once per threshold step (`localStorage cl_tgdue`). Globals: `TGL` (candle time -> tag), `TGS` (status), `TGPICK`, `TGCUR`; `G.sgm` = hit boxes of the triangles (rebuilt in `draw()`); both windows use `makeWin()`.
- **Tested:** `test_strategy_tags.py` (10 tests: false positive / false negative / signal result attached / no market data / re-tag and remove / validation / threshold + export + counter reset / confusion numbers / empty export) - **run only against a sandbox copy of the engine and API surface** (names and signatures taken from the repo files); run `python test_strategy_tags.py` in the repo to confirm with the real modules. Browser-level test with a mocked server: double-click on a triangle, save, hub, pick mode d, threshold toast + badge, download. **Not tested:** real Binance data in `_diagnose`, the real `strategy_api` module, a real browser on the owner's machine, tags on timeframes other than 15m.
- **Limits / ideas:** tags are per setup (`aasc_setup1`); other strategies have no detector yet. `Content-Disposition` is not exposed through CORS when the chart is opened from `file://` (the downloaded file then gets the name `aasc_setup1_tags.md`). The export does not contain the neighbouring candles; the SMA7 values are stored per tag so the rules can be recomputed.

## 31. Alarm sound files (mp3), analysis-bar Done / Cancel, middle-button pan guard (revision 21, 2026-12-08)

**Owner requests (3):** (1) choose / test an alarm sound from mp3 files kept in a folder, (2) the analysis bar at the top must have a Done and a Cancel button, (3) middle mouse button must pan while a drawing tool is active.

**1. Alarm sounds.**
- Put `*.mp3` files in the folder `alarm_sounds/` next to `main.py` (`main.py` creates it at start-up).
- `main.py`: `GET /api/alarm_sounds` lists the mp3 files, `GET /alarm_sounds/<file>` serves them (only `.mp3`; the Flask `send_from_directory` blocks path traversal).
- Chart, **Options > Alarms > Defaults**: list "Alarm sound" (first entry = built-in beep) + buttons **Test** (plays the highlighted file, nothing is changed), **Stop**, **Use** (makes it the alarm sound), reload (after new files were copied).
  The choice is saved in `S.cfg.snd` (localStorage `chartlite`; empty = built-in beep).
- `beep(fr)` (called by every alarm: S&R touch, price alert, range, AASC, positions, backtest, tag reminder) now plays the chosen mp3 (`sndPlay`); the old oscillator beep is `beepOsc(fr)`.
  If the file is missing / not a valid mp3 / the server is down, the alarm falls back to `beepOsc`, so an alarm is never silent.
- One sound is used for ALL alarm kinds (the built-in beep still has a different pitch per kind, an mp3 does not). The mp3 plays to its end (use short files); a new alarm restarts it. No volume control (edit the file's loudness).
- Alarm logic (tolerance, re-arm, strategy names) was NOT touched.

**2. Analysis bar (`#anbar`, top of the chart).** Right side: **Done** (= `anEnd()`, a strategy must be chosen first, asks for confirmation), **Cancel** (= `anDiscard()`, deletes the analysis completely, asks for confirmation), **Close mode** (= leave analysis mode, new `anExitMode()`; an open analysis stays open). Done / Cancel exist only while an analysis is open on this asset. The same buttons stay in the side panel (Notifications > Analysis).
The bar content is rebuilt when the key `kb` changes; it is now `'' | '1' (mode on, nothing open here) | '2' (analysis open here)`.

**3. Middle-button pan.** The pointer code already pans with the middle button (or Space) BEFORE the tool logic, so it works in every drawing tool (checked in headless Chromium: Line, Arrow, Box, Pen, S/R, Range, Ruler, also with a line half-drawn; no drawing is created by the pan). Added a guard in case the browser's own middle-button action (auto-scroll) swallows the drag: `mousedown` and `auxclick` with `button===1` are `preventDefault()`-ed on the chart canvas.
If the pan still fails on the owner's PC, note: browser, which tool, whether Space + drag works - the cause is then outside this code.

**Files changed:** `main.py` (alarm routes), `templates/chart.html` (sound UI + helpers, bar buttons, middle-button guard), new folder `alarm_sounds/` (owner's mp3 files, commit them or add to `.gitignore` as preferred).

**Tested** with the real `chart.html` + a small Flask server running the same routes + Playwright (Chromium): list/Test/Stop/Use/persist after reload, broken mp3 -> fallback beep, missing file, server down, Done / Cancel / Close mode with confirmation dialogs.
Not tested: playback in the owner's real browser/speakers, the real `/api/analysis` backend (a stub was used).

---

## Git Handoff (برای صاحب پروژه — فارسی)
**ریپوی شما را ندیدم؛ دستورات با «بررسی اول» شروع می‌شوند.** قبل از حذف فایل‌ها، وضعیت فعلی را commit کنید تا برگشت‌پذیر باشد.

```powershell
cd "C:\مسیر\پروژه"
git rev-parse --show-toplevel
git status --short
git log --oneline -3

# 1) snapshot قبل از تغییرات (فقط اگر چیزی commit نشده)
git add -A   # فقط اگر مطمئنی همه‌ی تغییرات فعلی مال خودت است؛ وگرنه فایل‌ها را جدا add کن
git commit -m "chore: snapshot before consolidation"

# 2) حذف فایل‌های منسوخ (ابتدا ببین چه چیزی هست)
git rm app.py lcw2.py livecoinwatch.py probe_lcw.py crypto_meter.py __init__.py dominance.py collector.py database.py analytics.py lcw_server.py templates/index.html
# نسخه‌های قدیمی چارت (اگر وجود دارند):
git rm templates/chart-live-v*.html
git commit -m "chore: remove obsolete/duplicated modules"

# 3) فایل‌های جدید پروژه را از پوشهٔ project جایگزین کن (main.py, market_feed.py, journal_api.py, lcw_collector.py, templates\*, requirements.txt, AI_CONTEXT.md)
pip install -r requirements.txt
python main.py        # تست دستی طبق بخش 11

# 4) commit نسخهٔ جدید
git add main.py market_feed.py journal_api.py lcw_collector.py lcw_signals.py requirements.txt AI_CONTEXT.md templates
git status --short
git commit -m "feat: single server on :5000, TradingView CRYPTOCAP 1m OHLC, demo positions, accounts/ledger journal, trend tools, drag&drop"
```
- `.gitignore` پیشنهادی (اختیاری): `*.db`, `journal.csv`, `ledger.csv`, `__pycache__/`.
- تأیید: `git status` (clean) و `git log -3 --stat`.
- برای Claude بعدی: `AI_CONTEXT.md` + نسخهٔ فعلی `chart.html`، `main.py`، `market_feed.py`، `journal_api.py`، `templates/journal.html` + خروجی `git log -1 --oneline`.


### Revision 18 + 19 (2026-12-03) - commit (PowerShell)
```powershell
cd "C:\path\to\project"
git status --short
git rm AI_CONTEXT_section25.md          # old copy of section 25 (already inside AI_CONTEXT.md)
git add main.py aasc_alerts.py analysis_api.py AI_CONTEXT.md templates/chart.html templates/analyses.html
git commit -m "feat: AASC 15m notifications, analysis strategy tags with normal drawing tools, strategy-aware alarms, overlap detector, English texts, nested-position lock"
```
