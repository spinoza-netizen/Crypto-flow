"""
Single entry point for the whole project:   python main.py   ->   http://127.0.0.1:5000/

  /               chart            (templates/chart.html)
  /market         market monitor   (templates/dashboard.html)  - TOTAL/BTC/ETH/top10/alts rotation
  /lcw            LCW rank signals (templates/lcw_preview.html)
  /journal        trading journal  (templates/journal.html, routes in journal_api.py)
  /candle-shape   candle shape viewer (templates/candel_shape_viewer.html)
  /strategies     strategies > strategy > setups > offline test | edit | backtest (templates/strategies.html, strategy_api.py)
  /backtest-journal  manual backtest (bar replay) journal (templates/backtest_journal.html; API /api/bt/* in backtest_api.py, optional files bt_engine.py bt_data.py backtest_api.py bt_assets.json)
  /analyses       analyses written + drawn on the chart: highlights, notes, review, frequent good/bad points (templates/analyses.html, analysis_api.py, analysis.db)

Background threads:  LiveCoinWatch collector (lcw_collector.py)  +  TradingView CRYPTOCAP feed (market_feed.py)  +  strategy bot (strategy_api.py)
AASC notifications (forming 15m candles -> chart toast / badge): aasc_alerts.py  (API /api/strategy/alerts)
Install:  pip install -r requirements.txt
"""
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

import lcw_collector as store
import market_feed as market
from analysis_api import an_bp
from journal_api import jr_bp
from lcw_signals import lcw_bp
from strategy_api import st_bp, bot as strategy_bot
import aasc_alerts
from aasc_alerts import al_bp
from strategy_tags import tg_bp

HOST, PORT = "127.0.0.1", 5000
HERE = Path(__file__).parent
TEMPLATES = HERE / "templates"
SOUNDS = HERE / "alarm_sounds"                       # *.mp3 alarm sounds (chart > Options > Alarms)
# minutes, used by /api/market (dashboard.html)
TIMEFRAMES = [2, 15, 60, 240, 1440, 10080]

PAGES = {                                            # url -> file (looked up in templates/, then next to this script)
    "/": "chart.html",
    "/market": "dashboard.html",
    "/lcw": "lcw_preview.html",
    "/candle-shape": "candel_shape_viewer.html",
    "/strategies": "strategies.html",
    "/analyses": "analyses.html",
    "/backtest-journal": "backtest_journal.html",
}

app = Flask(__name__)
app.register_blueprint(lcw_bp)
app.register_blueprint(jr_bp)
app.register_blueprint(st_bp)
# AASC forming-candle notifications (aasc_alerts.py)
app.register_blueprint(al_bp)
# chart analyses (analysis_api.py, analysis.db)
app.register_blueprint(an_bp)
app.register_blueprint(tg_bp)

feed = market.MarketFeed()
lcw_collector = store.LcwCollector()


@app.after_request
# lets chart.html also work when opened as a plain file
def allow_cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "content-type"
    response.headers["Access-Control-Allow-Methods"] = "GET,POST,PATCH,DELETE,OPTIONS"
    return response


def _page(filename):
    def view():
        folder = TEMPLATES if (TEMPLATES / filename).exists() else HERE
        return send_from_directory(folder, filename)
    return view


for _url, _file in PAGES.items():
    app.add_url_rule(_url, endpoint="page_" + _file, view_func=_page(_file))

# manual backtest / bar replay (optional: the app runs without these files, the Backtest button then explains what is missing)
try:
    import backtest_api
    # /api/bt/*  (its own /backtest-journal route comes after the PAGES one above)
    app.register_blueprint(backtest_api.bt_bp)
except ImportError as _exc:
    print(
        f"[backtest] not loaded ({_exc}) - copy bt_engine.py, bt_data.py, backtest_api.py and bt_assets.json next to main.py")


# ------------------------------------------------------------ market (TradingView CRYPTOCAP)

@app.route("/api/market")
def api_market():
    result = {}
    for minutes in TIMEFRAMES:
        data = market.get_market_change(minutes)
        if data is not None:
            data["available"] = True
            result[str(minutes)] = data
        else:
            result[str(minutes)] = {"minutes": minutes, "available": False}
    return jsonify(result)


@app.route("/api/history")
def api_history():
    hours = 4
    return jsonify({"minutes": hours * 60, "data": market.get_market_history(minutes=hours * 60)})


@app.route("/api/health")
def api_health():
    return jsonify({"status": "ok"})


@app.route("/api/market/status")
def api_market_status():
    return jsonify(feed.status())


# watchlist "Crypto Dominances"
@app.route("/api/market/dominance")
def api_market_dominance():
    return jsonify(market.watch_rows(feed))


# watchlist groups: dom | mkt (indices, macro) | fx | stk (US stocks)
@app.route("/api/market/watch")
def api_market_watch():
    return jsonify(market.watch_rows(feed, request.args.get("group", "dom")))


# names of every group (chart symbol search)
@app.route("/api/market/groups")
def api_market_groups():
    return jsonify(market.groups_info())


# chart of TOTAL / TOTAL2 / BTC.D ... (real OHLC)
@app.route("/api/market/index")
def api_market_index():
    name = request.args.get("name", "TOTAL")
    tf = request.args.get("tf", 15, type=int)
    limit = max(10, min(request.args.get("limit", 300, type=int), 1000))
    return jsonify({"candles": market.index_candles(name, tf, limit)})


# ------------------------------------------------------------------ LiveCoinWatch

@app.route("/api/lcw/coins")
def api_lcw_coins():
    minutes = max(1, min(request.args.get("minutes", 60, type=int), 1440))
    points = max(10, min(request.args.get("points", 60, type=int), 500))
    conn = store.get_conn()
    try:
        now_ts = conn.execute(
            "SELECT MAX(ts) FROM lcw_snapshots").fetchone()[0]
        if now_ts is None:
            return jsonify({"now_ts": None, "coins": []})
        cur = conn.execute(
            "SELECT code, name, mcap_rank, price, volume, cap, delta_hour, delta_day, "
            "deltav_hour, order_ratio FROM lcw_snapshots WHERE ts = ?", (now_ts,))
        names = [d[0] for d in cur.description]
        coins = {row[0]: dict(zip(names, row)) for row in cur.fetchall()}
        history = {}
        for code, ts, price in conn.execute(
                "SELECT code, ts, price FROM lcw_snapshots WHERE ts >= ? ORDER BY ts", (now_ts - minutes * 60,)):
            history.setdefault(code, []).append([ts, price])
    finally:
        conn.close()
    for code, coin in coins.items():
        full = history.get(code, [])
        thin = full[::max(1, len(full) // points)]
        if full and thin[-1] != full[-1]:
            thin.append(full[-1])
        coin["hist"] = thin
    return jsonify({"now_ts": now_ts, "coins": sorted(coins.values(), key=lambda c: -(c["cap"] or 0))})


# ------------------------------------------------------------ alarm sounds (chart > Options > Alarms)

@app.route("/api/alarm_sounds")                      # the *.mp3 files found in the alarm_sounds folder (next to main.py)
def api_alarm_sounds():
    names = []
    if SOUNDS.is_dir():
        names = sorted((p.name for p in SOUNDS.iterdir() if p.is_file() and p.suffix.lower() == ".mp3"), key=str.lower)
    return jsonify({"folder": str(SOUNDS), "sounds": names})


@app.route("/alarm_sounds/<path:name>")
def alarm_sound_file(name):
    if not name.lower().endswith(".mp3"):
        abort(404)
    return send_from_directory(SOUNDS, name, mimetype="audio/mpeg")


if __name__ == "__main__":
    print("=" * 60)
    print("CRYPTO PROJECT  -  single server")
    print(f"Chart:        http://{HOST}:{PORT}/")
    print(f"Market:       http://{HOST}:{PORT}/market")
    print(f"LCW signals:  http://{HOST}:{PORT}/lcw")
    print(f"Journal:      http://{HOST}:{PORT}/journal")
    print(f"Candle shape: http://{HOST}:{PORT}/candle-shape")
    print(f"Strategies:   http://{HOST}:{PORT}/strategies")
    print(f"Analyses:     http://{HOST}:{PORT}/analyses")
    print(
        f"Backtest:     http://{HOST}:{PORT}/backtest-journal   (start a replay with the Backtest button on the chart)")
    print("=" * 60)
    SOUNDS.mkdir(exist_ok=True)                      # put your *.mp3 alarm files here
    lcw_collector.start()
    feed.start()
    # AASC watches 15m only (one-time migration of the stored parameters)
    aasc_alerts.init()
    strategy_bot.start()
    app.run(host=HOST, port=PORT, debug=False,
            use_reloader=False, threaded=True)
