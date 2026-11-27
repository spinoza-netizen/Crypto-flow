"""
Rank-change signals on top of lcw_data.db + a Flask blueprint (API).

Ranking = position of a coin when ALL coins are sorted by a value, descending
(1 = strongest). It is computed only among coins present in BOTH snapshots,
so a coin entering/leaving the cap>=1000 BTC universe doesn't shift others.

Signal = coin climbed >= MIN_RISE positions in the 1h-change ranking within
WINDOW minutes, AND confirmed by the 24h-change ranking, AND basic filters.
All numbers are placeholders to be tuned later with real data.
"""

import time

from flask import Blueprint, jsonify, request

import lcw_collector as store

DEFAULTS = {
    "window": 10,             # minutes to look back
    "min_rise": 5,            # min positions climbed in the 1h-change ranking
    "day_top": 50,            # must be within the top N of the 24h-change ranking now
    "min_volume": 5,          # min 24h volume in BTC
    "min_deltav_hour": 1.0,   # 1h volume change ratio (1.0 = unchanged)
    "min_delta_hour": 1.0,    # 1h price ratio vs BTC (1.0 = unchanged)
}

COLUMNS = (
    "code, name, mcap_rank, price, volume, cap, volmcap, "
    "delta_hour, delta_day, deltav_hour, deltav_day, order_ratio"
)


def _load(conn, ts):
    cur = conn.execute(
        f"SELECT {COLUMNS} FROM lcw_snapshots WHERE ts = ?", (ts,)
    )
    names = [d[0] for d in cur.description]
    return {row[0]: dict(zip(names, row)) for row in cur.fetchall()}


def _positions(rows, key, codes):
    """1 = highest value. None values go last."""
    def sort_key(code):
        value = rows[code][key]
        return (value is None, -(value or 0.0))
    ordered = sorted(codes, key=sort_key)
    return {code: i for i, code in enumerate(ordered, 1)}


def _pct(ratio):
    return None if ratio is None else round((ratio - 1) * 100, 3)


def compute_signals(**overrides):
    p = {**DEFAULTS, **{k: v for k, v in overrides.items() if v is not None}}

    conn = store.get_conn()
    try:
        now_ts = conn.execute("SELECT MAX(ts) FROM lcw_snapshots").fetchone()[0]
        if now_ts is None:
            return {"available": False, "reason": "no data collected yet"}

        prev_ts = conn.execute(
            "SELECT MAX(ts) FROM lcw_snapshots WHERE ts <= ?",
            (now_ts - p["window"] * 60,),
        ).fetchone()[0]
        if prev_ts is None:
            have = (now_ts - conn.execute(
                "SELECT MIN(ts) FROM lcw_snapshots").fetchone()[0]) // 60
            return {
                "available": False,
                "reason": f"not enough history for a {p['window']} min window "
                          f"(have {have} min)",
            }

        now_rows = _load(conn, now_ts)
        prev_rows = _load(conn, prev_ts)
    finally:
        conn.close()

    common = set(now_rows) & set(prev_rows)

    price_now = _positions(now_rows, "delta_hour", common)
    price_prev = _positions(prev_rows, "delta_hour", common)
    day_now = _positions(now_rows, "delta_day", common)
    vol_now = _positions(now_rows, "deltav_hour", common)
    vol_prev = _positions(prev_rows, "deltav_hour", common)

    items = []
    for code in common:
        r = now_rows[code]
        rise = price_prev[code] - price_now[code]       # positive = climbed
        vol_rise = vol_prev[code] - vol_now[code]

        checks = {
            "rise": rise >= p["min_rise"],
            "day_confirm": day_now[code] <= p["day_top"],
            "price_up": (r["delta_hour"] or 0) >= p["min_delta_hour"],
            "volume": (r["volume"] or 0) >= p["min_volume"],
            "volume_growing": (r["deltav_hour"] or 0) >= p["min_deltav_hour"],
        }
        items.append({
            "code": code,
            "name": r["name"],
            "price_btc": r["price"],
            "volume_btc": r["volume"],
            "cap_btc": r["cap"],
            "volmcap": r["volmcap"],
            "change_1h_pct": _pct(r["delta_hour"]),
            "change_24h_pct": _pct(r["delta_day"]),
            "vol_change_1h_pct": _pct(r["deltav_hour"]),
            "vol_change_24h_pct": _pct(r["deltav_day"]),
            "pos_1h_now": price_now[code],
            "pos_1h_prev": price_prev[code],
            "rise_1h": rise,
            "pos_24h_now": day_now[code],
            "vol_pos_now": vol_now[code],
            "vol_rise": vol_rise,
            "checks": checks,
            "signal": all(checks.values()),
        })

    items.sort(key=lambda x: (-x["rise_1h"], x["pos_1h_now"]))

    return {
        "available": True,
        "window_minutes": round((now_ts - prev_ts) / 60, 1),
        "now_ts": now_ts,
        "prev_ts": prev_ts,
        "universe": len(common),
        "params": p,
        "signals": [i for i in items if i["signal"]],
        "movers": items[:20],   # biggest climbers, signal or not
    }


# ------------------------------------------------------------------- API

lcw_bp = Blueprint("lcw", __name__)


@lcw_bp.route("/api/lcw/signals")
def api_signals():
    window = request.args.get("window", type=int)
    if window is not None:
        window = max(1, min(window, 1440))
    return jsonify(compute_signals(
        window=window,
        min_rise=request.args.get("min_rise", type=int),
        day_top=request.args.get("day_top", type=int),
        min_volume=request.args.get("min_volume", type=float),
    ))


@lcw_bp.route("/api/lcw/status")
def api_status():
    conn = store.get_conn()
    try:
        count, oldest, newest = conn.execute(
            "SELECT COUNT(*), MIN(ts), MAX(ts) FROM lcw_snapshots"
        ).fetchone()
    finally:
        conn.close()
    return jsonify({
        **store.STATE,
        "rows": count,
        "oldest_ts": oldest,
        "newest_ts": newest,
        "age_seconds": None if newest is None else int(time.time()) - newest,
    })
