# Manual backtest (bar replay) — API for the frontend

Server files: `bt_engine.py` (pure engine) · `bt_data.py` (data sources + cache) · `backtest_api.py` (blueprint `bt_bp`) · `bt_assets.json` (asset list) · `test_backtest.py`.
Base URL = the same server (`LCWB` on `file://`). All bodies / responses are JSON. Errors: `{"error": "message"}` with 400 / 404 / 502 — show the message to the user.

## 0. Rules the frontend must respect (honesty)
1. **Never show a date.** Times are fake (`t` = real + a hidden multiple of 7 days): the **hour and weekday are real**, the date is not. Show time-of-day (and maybe weekday) only. Hide month/year in the time axis, crosshair, tooltips, position labels.
2. The server sends **no candle beyond the cursor**. There is no rewind (by design). Do not cache or pre-fetch anything.
3. All prices coming from the server are already in the "chart universe" (masked when `mask_price` is on). Send prices back exactly as displayed. **Never compute P&L from prices in JS** — use `pnl_net`, `r_net`, `unrealized` from the server (they are in real $/R and consistent).
4. All trading logic (fills, stop, targets, break-even) runs **on the server**. For positions of a backtest session the chart must NOT run `scanPos` / `posTick` / `checkAll`; it only draws what the server returns.
5. Do not show the asset name if `session.asset === null` (hidden mode).

## 1. Concepts
* The market is played in **base candles** (1m for Binance assets, 5m for Yahoo/CSV stocks). A 15m chart therefore *forms candle by candle*.
* `t` of a candle = open time (fake UTC ms). Candle = `[t, o, h, l, c, v]`.
* **Step** (right-arrow key) = `advance {unit:"candle", n:1, tf:<chart tf>}` → the current forming candle is completed (or one full candle when sitting on a boundary).
* **Play** = repeated `advance {unit:"base", n:k, frames:true}` calls (e.g. every 250 ms); animate `frames`. It stops by itself when a position is filled / hits a target / hits the stop (`stopped:"event"`) → the UI shows a toast and switches the Play button to Pause.
* **Pause** = stop calling. The market price is `session.price` / the close of the last forming 1m candle; "market" orders fill there.

## 2. Endpoints
### `GET /api/bt/assets`
`{"assets":[{id,name,group,source,base,decimals}], "tfs":["1","5","15","60","240","D","W","M"]}` — for the asset picker (group = crypto / stock / commodity).

### `POST /api/bt/sessions`  → create
Body (all optional):
```json
{"asset":"random" | "BTCUSDT", "group":"crypto", "assets":["BTCUSDT","ETHUSDT"],
 "tf":"15", "warmup":300, "equity":10000, "fee_pct":0.05, "slip_pct":0,
 "hide_asset":false, "mask_price":false,
 "min_history_days":60, "min_forward_days":3, "date_from":"2021-01-01", "date_to":"2025-06-30", "seed":123}
```
`random` picks an asset (filtered by `group` / `assets`) and a random start inside its history. `hide_asset` hides the symbol, `mask_price` multiplies every price (and volume) by a hidden random factor — recommended for honest tests because a trader recognises "BTC at 28k". `warmup` = completed bars of history per TF. Response: `{"session": <state>, "candles": [[t,o,h,l,c,v],...]}` for `tf` (last forming candle included).

### `GET /api/bt/sessions/<sid>` → state
```json
{"id","status":"active|ended","tf","base","tfs":[...],"asset":{id,name,group}|null,"hide_asset","mask_price",
 "cursor_t","price","decimals","equity0","balance","unrealized","fee_pct","slip_pct","end_of_data",
 "positions":[<position>,...]}
```
`decimals` = price decimals to display. Positions include pending / open / closed / cancelled (draw closed ones as markers like today).

### `GET /api/bt/sessions/<sid>/chart?tf=60&limit=500`
Full series for a timeframe (use it when the user switches TF). Last element = the forming candle. Also stores `tf` as the session's current TF.

### `POST /api/bt/sessions/<sid>/advance`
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

### `POST /api/bt/sessions/<sid>/positions` → open an order
```json
{"side":"long|short","order_type":"market|limit|stop","price":null,
 "stop":123.4,"targets":[{"price":130,"pct":50},{"price":140,"pct":50}],
 "risk_pct":1 | "risk_amount":100 | "qty":0.5,
 "be_r":1, "tf":"15",
 "strategy":"","tags":[],"note":"","emotion":"","mistake":"","rating":3,"entry_reason":""}
```
`price` is required for limit/stop. Validation: long stop below entry, targets above; buy limit below price, buy stop above price (mirrored for short); target `pct` sums ≤ 100 (one target may omit `pct` = 100). Size = risk / |entry − stop| (default risk 1 % of the session balance). Returns `{"position","events","balance"}`; a market order is filled immediately (`events:[filled]`).

### Manage positions
* `POST /api/bt/positions/<pid>/close` body `{"pct":100}` — "save profit": market-close `pct` % of the original size (partial allowed).
* `POST /api/bt/positions/<pid>/cancel` — cancel a pending order.
* `PATCH /api/bt/positions/<pid>` — `{"stop":..}` (open/pending; must stay on the safe side of the current price), `{"targets":[...]}` (replaces only the **not yet hit** targets), `{"be_r":1}`, and the journal note fields (`strategy,tags,note,emotion,mistake,rating,entry_reason`) — notes can be edited any time, also after the session ended.

### `POST /api/bt/sessions/<sid>/end` → finish and reveal
Open positions are closed at the last price (`result:"closed"`, kind `session_end`), pending ones cancelled. Response: `{"asset":{...},"start_real":"2022-03-14 09:15","end_real":...,"stats":{...},"price_scale":..}`. Show it in a "Session result" dialog. Only now are real asset / dates / prices visible in the journal.

### Sessions
`GET /api/bt/sessions` (list: id, status, asset (null while hidden & active), positions, trades, total_r, pnl) · `GET /api/bt/sessions/<sid>` also **resumes** a session after a server restart (candles are re-built from the cache) · `DELETE /api/bt/sessions/<sid>`.

### Journal
* `GET /api/bt/journal?session_id=&asset=&side=&result=&strategy=&emotion=&cancelled=1&include_active=1` → `{"positions":[...],"stats":{...}}`. By default only **ended** sessions are listed; `include_active=1` adds running sessions (masked prices, fake dates, no `*_real`). `asset` filter works for ended sessions only.
* `GET /api/bt/journal/<pid>` → position + `candles:{tf,c:[...]}` (snapshot around the trade) + `log` (placed, filled, stop_moved, targets_changed, be_armed, exits…).
* `GET /api/bt/journal.csv` → `manual_backtest.csv` (also mirrored on disk after every session end / note edit; finished sessions only).
* Page route `/backtest-journal` serves `templates/backtest_journal.html` (to be written by the frontend).

## 3. Position object (fields the UI needs)
`id, n, session_id, side, order_type, status (pending|open|closed|cancelled), result (targeted|stopped|closed|cancelled|null), tf, order_price, entry_price, stop, stop_initial, targets[{price,pct,hit,hit_t,hit_price}], qty0, qty, notional, leverage, risk_amount, risk_pct, balance_at_entry, fee_pct, slip_pct, placed_t, entry_t, exit_t, exits[{t,price,pct,kind(target|stop|manual|session_end),n,pnl,r,fee}], fees, pnl_gross, pnl_net, r_gross, r_net, mfe_r, mae_r, bars_held, be_r, be_armed, ambiguous, unrealized, strategy, tags, note, emotion, mistake, rating, entry_reason`; journal rows add `asset, asset_name, group, revealed, placed_real, entry_real, exit_real`.
`t` fields are open times of the **base candle** in which the thing happened → map to the chart candle with `bucketOpen(tf, t)`.
`ambiguous:true` = in one candle both the stop and a target were touched; the engine assumed the stop (conservative).

## 4. Fill model (so the UI can explain results)
Market: last close ± slippage · Limit: min(limit, open) (long) / max (short) · Stop entry: max(stop, open) + slippage · Stop loss: checked first in a candle, gap → fills at the open (worse than −1R is possible) + slippage · Targets: limit fills at max(target, open) (long) · On the fill candle of a pending order only the stop can fire · Fees `fee_pct` on both sides (default 0.05 %) · `be_r`: stop → entry once price moved `be_r`·R0, effective from the NEXT candle · R0 = |fill − initial stop| · `r_net` = net P&L / (qty × R0).

## 5. Suggested UI flow
1. "Backtest" button in the chart → dialog: asset (list / Random / Random in group), TF, equity, risk %, fee, checkboxes *Hide asset*, *Mask prices* → `POST /sessions`; chart enters backtest mode (symbol label `BT`, no live WS, no date in the axis).
2. `→` key = step 1 candle, `Shift+→` = 5, hold = repeat. **Play/Pause** button + speed (`n` = 1, 3, 10, 30 base candles per 250 ms call).
3. Long/Short tools as today → `POST /positions`; lines/boxes drawn from the returned position; dragging the stop/targets of an open position → `PATCH`.
4. Toolbar: **Close 25 / 50 / 100 %** (= `close`), **Cancel order**, **End session**.
5. Panel: balance, unrealized, open positions, last events. On `stopped:"event"` → pause + toast ("TP1 hit +1.2R" / "Stopped −1R").
6. Journal page: filters, stats cards (win rate + CI, expectancy R, profit factor, max DD R), table, detail with the snapshot candles and the position log, editable notes.

## 6. Not built / limits
No rewind · stocks/forex only through Yahoo (≈ 60 days of 5m intraday) or your own CSV files (`"source":"csv","file":"bt_data/AAPL_5m.csv","base":5`, columns `time,open,high,low,close,volume`) · gold = PAXG (Binance, 24/7) · no funding, no margin/liquidation model · no order expiry · no multi-position netting · Binance / Yahoo network code is **[UNVERIFIED]** (no network in the build sandbox).
