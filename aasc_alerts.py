"""
AASC notifications (15m only) - the missing link between the strategy bot and the chart.

WHY NO NOTIFICATION WAS SHOWN BEFORE
  The bot (strategy_api.StrategyBot) already detected POTENTIAL (= still forming) AASC candles, but it only printed a
  line in the server console. Nothing sent that information to the chart page, so no toast / sound / badge could appear.
  In addition (a) the bot watched six timeframes (15m ... 1d), AASC is only meant for 15m, and (b) only the assets of the
  "manual" watchlists were synchronised to the bot.

WHAT THIS MODULE DOES (nothing in the detection rules or the alarm logic is touched)
  * GET /api/strategy/alerts?since=<epoch s>  ->  alerts built from the `signals` table written by the bot:
        kind 'forming'   = a 15m candle that qualifies right now (status POTENTIAL, the candle is still open)
        kind 'confirmed' = the candle closed and still qualifies (status CONFIRMED)
    plus `forming` (candles that qualify now), `watching` (assets the bot scans) and `bot` (status, last scan, last error)
    so the chart can also say *why* it is silent (bot off, no assets, Binance not reachable ...).
  * init(): once, switches the stored AASC parameters to timeframe 15m only (meta key `aasc_tf15_only`). If you later change
    the timeframes on the Edit page your choice is kept (the migration never runs twice).
  Alerts are derived from the stored detections, so they survive a restart of main.py and a page reload: the chart keeps a
  list of the alerts it has already shown.
"""
import json
import time

from flask import Blueprint, jsonify, request

import strategy_api as sa
import strategy_engine as eng

SETUP_ID = "aasc_setup1"
WATCH_TF = 15                                               # minutes - AASC is a 15m setup, other timeframes are not watched
# Text of the notification (English only: UI rule 9.1). The chart has the same wording in AASC_TXT / AASC_OK.
FORMING_TEXT = "An AASC candle is forming in {symbol}"
CONFIRMED_TEXT = "The AASC candle in {symbol} closed and is confirmed"
LOOKBACK_CANDLES = 3                                        # only the last few candles can produce alerts

al_bp = Blueprint("aasc_alerts", __name__)


def init():
    """One-time migration: AASC watches 15m only. Call before the bot starts."""
    if sa.get_meta("aasc_tf15_only") == "1":
        return
    params = sa.get_params(SETUP_ID)
    params["timeframes"] = [WATCH_TF]
    params["potential"] = {"enabled": True, "notify": True}
    clean = eng.validate_params(params)
    c = sa.db()
    try:
        with c:
            c.execute("INSERT OR REPLACE INTO setup_params VALUES (?,?)", (SETUP_ID, json.dumps(clean)))
            c.execute("DELETE FROM cursor WHERE setup_id=?", (SETUP_ID,))
    finally:
        c.close()
    sa.set_meta("aasc_tf15_only", "1")
    sa.log("AASC now watches the 15m timeframe only (stored parameters updated)")


def _first_ts(history, status):
    for h in history or []:
        if h.get("status") == status:
            return h.get("ts")
    return None


@al_bp.route("/api/strategy/alerts")
def api_alerts():
    now = time.time()
    since = request.args.get("since", type=float)
    if since is None:
        since = now - 900
    min_t = int(now * 1000) - LOOKBACK_CANDLES * WATCH_TF * 60000
    forming_from = int(now * 1000) - WATCH_TF * 60000          # candles opened within the last 15 min are still forming
    c = sa.db()
    try:
        rows = c.execute(
            "SELECT id, symbol, tf, t, direction, variant, status, detected_ts, details FROM signals "
            "WHERE setup_id=? AND mode='offline' AND ver=? AND tf=? AND status IN ('potential','confirmed') AND t>=? "
            "ORDER BY t DESC LIMIT 300", (SETUP_ID, eng.SPEC_VERSION, WATCH_TF, min_t)).fetchall()
    finally:
        c.close()
    alerts, forming = [], []
    for r in rows:
        try:
            hist = json.loads(r["details"] or "{}").get("history", [])
        except ValueError:
            hist = []
        base = {"id": r["id"], "symbol": r["symbol"], "tf": r["tf"], "t": r["t"], "direction": r["direction"], "variant": r["variant"]}
        ts_pot = _first_ts(hist, "potential")
        if ts_pot is not None and ts_pot >= since:
            alerts.append({**base, "key": f"{r['id']}:forming", "kind": "forming", "ts": ts_pot,
                           "text": FORMING_TEXT.format(symbol=r["symbol"])})
        if r["status"] == "confirmed":
            ts_conf = _first_ts(hist, "confirmed") or r["detected_ts"]
            if ts_conf is not None and ts_conf >= since:
                alerts.append({**base, "key": f"{r['id']}:confirmed", "kind": "confirmed", "ts": ts_conf,
                               "text": CONFIRMED_TEXT.format(symbol=r["symbol"])})
        if r["status"] == "potential" and r["t"] >= forming_from:
            forming.append({k: base[k] for k in ("symbol", "direction", "variant", "t")})
    alerts.sort(key=lambda a: a["ts"])
    bot = sa.bot.status()
    return jsonify({"now": now, "tf": WATCH_TF, "alerts": alerts, "forming": forming,
                    "watching": sa.get_assets(),
                    "bot": {k: bot.get(k) for k in ("enabled", "running", "last_cycle_ts", "last_error", "pairs", "interval_seconds")}})
