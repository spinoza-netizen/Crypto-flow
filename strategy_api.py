"""
Strategies: storage, offline-test bot (forward test), backtest, diagnostics and the Flask blueprint.

  strategies > strategy > setups > offline test | edit | backtest | diagnose        (page: /strategies)

* Offline test = the bot (a background thread) scans every asset of the chart watchlists on every timeframe of every setup:
  it marks POTENTIAL setups on the forming candle (early warning), CONFIRMS or INVALIDATES them at the close, and simulates
  the trade of every confirmed signal (entry trigger, stop, +1R break-even, exit profile, fees, slippage).
* Backtest = the same detector + simulator over downloaded history of one asset / timeframe (confirmed signals only: OHLC
  history cannot reproduce the intrabar states of a potential signal).
* Diagnose = per-candle explanation of every condition (which rule passed, which failed) so thresholds can be tuned visually.
* Detections are stored in strategy.db and drawn on the chart (templates/chart.html). Candles come from Binance REST.
  The rules live in strategy_engine.py (AASC spec); results of the old rules (spec version 1) are kept but hidden.
"""
import hashlib
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from flask import Blueprint, jsonify, request

import strategy_engine as eng

DB_PATH = Path(__file__).with_name("strategy.db")
HOSTS = ("https://api.binance.com", "https://data-api.binance.vision", "https://api.binance.vision")
DEFAULT_ASSETS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
SYMBOL_RE = re.compile(r"^[A-Z0-9]{4,20}$")
CYCLE_SECONDS = 10
LOG_DIR = Path(__file__).with_name("strategy_logs")
VERDICTS = ("valid", "invalid", "unsure", "missed")      # missed = a candle that SHOULD have been a signal
POTENTIAL_POLL_SECONDS = 45          # how often a forming candle is re-evaluated (only when 'potential' is enabled)
ACTIVE = ("potential", "confirmed")

st_bp = Blueprint("strategy", __name__)


class FeedError(Exception):
    pass


def log(msg):
    print(f"[STRATEGY {datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ------------------------------------------------------------------ database

_ready = False
NEW_COLUMNS = (("ver", "INTEGER DEFAULT 1"), ("status", "TEXT DEFAULT 'confirmed'"), ("variant", "TEXT"), ("fill", "REAL"),
               ("entered_t", "INTEGER"), ("mfe_r", "REAL"), ("mae_r", "REAL"), ("fee_r", "REAL"), ("gross_r", "REAL"),
               ("details", "TEXT"))


def _connect():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def db():
    """Connection; tables are created / migrated on first use (the page may call the API before the bot has started)."""
    if not _ready:
        init_db()
    return _connect()


def init_db():
    global _ready
    _ready = True
    c = _connect()
    try:
        with c:
            c.execute("CREATE TABLE IF NOT EXISTS setup_params (setup_id TEXT PRIMARY KEY, params TEXT NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS assets (symbol TEXT PRIMARY KEY, added_ts INTEGER)")
            c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS param_sets (id TEXT PRIMARY KEY, params TEXT NOT NULL, created_ts INTEGER)")
            c.execute("""CREATE TABLE IF NOT EXISTS notes (setup_id TEXT NOT NULL, symbol TEXT NOT NULL, tf INTEGER NOT NULL, t INTEGER NOT NULL,
                verdict TEXT, note TEXT, candle TEXT, updated_ts INTEGER, PRIMARY KEY (setup_id, symbol, tf, t))""")
            c.execute("CREATE TABLE IF NOT EXISTS cursor (setup_id TEXT, symbol TEXT, tf INTEGER, last_t INTEGER, "
                      "PRIMARY KEY (setup_id, symbol, tf))")
            c.execute("""CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT, setup_id TEXT NOT NULL, mode TEXT NOT NULL,
                symbol TEXT NOT NULL, tf INTEGER NOT NULL, t INTEGER NOT NULL, direction TEXT NOT NULL,
                entry REAL, stop REAL, target REAL, sma REAL, norm TEXT, detected_ts INTEGER,
                result TEXT NOT NULL DEFAULT 'open', r REAL, mfe_pct REAL, mae_pct REAL, bars INTEGER,
                exit_t INTEGER, exit_price REAL,
                UNIQUE (setup_id, mode, symbol, tf, t))""")
            have = {r["name"] for r in c.execute("PRAGMA table_info(signals)")}
            for name, decl in NEW_COLUMNS:                       # migration of a database made by the first version
                if name not in have:
                    c.execute(f"ALTER TABLE signals ADD COLUMN {name} {decl}")
            row = c.execute("SELECT v FROM meta WHERE k='schema_ver'").fetchone()
            prev = int(row["v"]) if row else 0
            if prev < eng.SPEC_VERSION:
                # results of older rules are kept for reference under a different setup id (setup@v<ver>) and hidden
                c.execute("UPDATE signals SET setup_id = setup_id || '@v' || COALESCE(ver, 1) WHERE COALESCE(ver, 1) < ? AND setup_id NOT LIKE '%@v%'",
                          (eng.SPEC_VERSION,))
                c.execute("DELETE FROM cursor")
                if prev < 2:
                    c.execute("DELETE FROM setup_params")           # parameter format of the first version
                else:                                               # v3: the owner's rule is initial stop = candle Low / High
                    for r in c.execute("SELECT setup_id, params FROM setup_params").fetchall():
                        try:
                            p = json.loads(r["params"])
                            p.setdefault("stop", {})["model"] = "CANDLE_EXTREME"
                            c.execute("UPDATE setup_params SET params=? WHERE setup_id=?", (json.dumps(p), r["setup_id"]))
                        except ValueError:
                            c.execute("DELETE FROM setup_params WHERE setup_id=?", (r["setup_id"],))
                c.execute("INSERT OR REPLACE INTO meta VALUES ('schema_ver', ?)", (str(eng.SPEC_VERSION),))
    finally:
        c.close()


def get_meta(key, default=None):
    c = db()
    try:
        r = c.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return r["v"] if r else default
    finally:
        c.close()


def set_meta(key, value):
    c = db()
    try:
        with c:
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))
    finally:
        c.close()


def get_params(setup_id):
    c = db()
    try:
        r = c.execute("SELECT params FROM setup_params WHERE setup_id=?", (setup_id,)).fetchone()
    finally:
        c.close()
    if r:
        try:
            return eng.validate_params(json.loads(r["params"]))
        except Exception:                          # a damaged override must never stop the bot
            pass
    return eng.default_params(setup_id)


def params_id(params):
    return hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()[:10]


def snap_params(params):
    """Store the parameter set a signal was produced with; returns its id (so a later edit never changes an old trade)."""
    pid = params_id(params)
    c = db()
    try:
        with c:
            c.execute("INSERT OR IGNORE INTO param_sets VALUES (?,?,?)", (pid, json.dumps(params), int(time.time())))
    finally:
        c.close()
    return pid


def get_param_set(pid):
    if not pid:
        return None
    c = db()
    try:
        r = c.execute("SELECT params FROM param_sets WHERE id=?", (pid,)).fetchone()
    finally:
        c.close()
    try:
        return eng.validate_params(json.loads(r["params"])) if r else None
    except Exception:
        return None


def get_assets():
    c = db()
    try:
        rows = [r["symbol"] for r in c.execute("SELECT symbol FROM assets ORDER BY symbol")]
    finally:
        c.close()
    return rows or list(DEFAULT_ASSETS)


# ------------------------------------------------------------------- candles

_session = requests.Session()
_session.headers["User-Agent"] = "Mozilla/5.0 (CryptoMarketFlow strategies)"


def fetch_klines(symbol, tf, limit=100, end_ms=None):
    """[{t,o,h,l,c,v,closed}] ascending. t = open time (ms), same as chart.html."""
    params = {"symbol": symbol, "interval": eng.TIMEFRAMES[tf], "limit": limit}
    if end_ms:
        params["endTime"] = end_ms
    last = None
    for host in HOSTS:
        try:
            r = _session.get(host + "/api/v3/klines", params=params, timeout=10)
            if r.status_code == 400:
                raise FeedError(f"{symbol}: rejected by Binance (is the symbol correct?)")
            r.raise_for_status()
            now = int(time.time() * 1000)
            return [{"t": k[0], "o": float(k[1]), "h": float(k[2]), "l": float(k[3]), "c": float(k[4]),
                     "v": float(k[5]), "closed": k[6] < now} for k in r.json()]
        except FeedError:
            raise
        except Exception as error:
            last = error
    raise FeedError(f"{symbol}: cannot reach Binance ({last}). Check VPN/proxy; requests honours HTTPS_PROXY")


def fetch_history(symbol, tf, bars):
    """Up to `bars` CLOSED candles, oldest first."""
    out, end = {}, None
    while len(out) < bars:
        page = fetch_klines(symbol, tf, min(1000, bars - len(out) + 1), end)
        if not page:
            break
        for k in page:
            out[k["t"]] = k
        end = page[0]["t"] - 1
        if len(page) < 2:
            break
    rows = [out[t] for t in sorted(out)]
    return [k for k in rows if k["closed"]][-bars:]


# ------------------------------------------------------------ signal storage

TRADE_COLS = ("result", "r", "gross_r", "fee_r", "fill", "entered_t", "bars", "exit_t", "exit_price", "mfe_r", "mae_r")


LEDGER_KEYS = ("events", "stop_history", "targets", "exits")


def _details(sig, trade=None, history=None, extra=None):
    d = {"metrics": sig.get("metrics"), "sma_prev": sig.get("sma_prev"), "risk_nominal": sig.get("risk_nominal"), "candle": sig.get("candle"),
         "history": history or []}
    if trade:
        for k in LEDGER_KEYS + ("be_moved", "risk", "risk_pct", "policy", "trigger", "initial_stop", "profile", "mfe_price", "mae_price"):
            d[k] = trade.get(k)
    if extra:
        d.update({k: v for k, v in extra.items() if v is not None})
    return json.dumps(d)


def get_signal(c, setup_id, mode, symbol, tf, t):
    return c.execute("SELECT * FROM signals WHERE setup_id=? AND mode=? AND symbol=? AND tf=? AND t=?",
                     (setup_id, mode, symbol, tf, t)).fetchone()


def upsert_signal(c, setup_id, mode, symbol, tf, sig, status, trade=None, history=None, extra=None, params_id=None):
    """Insert a detection or update the one stored for the same candle."""
    tr = trade or {}
    vals = {"direction": sig["direction"], "entry": sig["trigger"], "stop": sig["stop"], "sma": sig["sma"],
            "status": status, "variant": sig["variant"], "ver": eng.SPEC_VERSION,
            "details": _details(sig, trade, history, {**(extra or {}), "params_id": params_id})}
    for col in TRADE_COLS:
        vals[col] = tr.get(col) if trade else (None if col != "result" else "pending")
    row = get_signal(c, setup_id, mode, symbol, tf, sig["t"])
    if row is None:
        keys = ["setup_id", "mode", "symbol", "tf", "t", "detected_ts"] + list(vals)
        c.execute(f"INSERT INTO signals ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                  [setup_id, mode, symbol, tf, sig["t"], int(time.time())] + list(vals.values()))
    else:
        c.execute(f"UPDATE signals SET {','.join(k + '=?' for k in vals)} WHERE id=?", list(vals.values()) + [row["id"]])


def row_to_signal(r, full=False):
    d = dict(r)
    try:
        d["details"] = json.loads(d["details"]) if d.get("details") else {}
    except ValueError:
        d["details"] = {}
    d["has_ledger"] = bool(d["details"].get("events"))
    if not full:                                           # lists stay small; the chart asks for the ledger of the trades it draws
        for k in LEDGER_KEYS:
            d["details"].pop(k, None)
    d["trigger"] = d.pop("entry")
    d["label"] = eng.all_setups().get(d["setup_id"], {}).get("short", d["setup_id"])
    for k in ("norm", "target", "mfe_pct", "mae_pct"):
        d.pop(k, None)
    return d


def query_signals(setup_id=None, mode="all", symbol=None, tf=None, limit=200, status="all", full=False):
    sql = ("SELECT s.*, n.note AS note, n.verdict AS verdict FROM signals s LEFT JOIN notes n ON n.setup_id=s.setup_id "
           "AND n.symbol=s.symbol AND n.tf=s.tf AND n.t=s.t WHERE s.ver=?")
    args = [eng.SPEC_VERSION]
    for col, val in (("setup_id", setup_id), ("symbol", symbol), ("tf", tf)):
        if val not in (None, ""):
            sql += f" AND s.{col}=?"
            args.append(val)
    if mode in ("offline", "backtest"):
        sql += " AND s.mode=?"
        args.append(mode)
    if status == "active":
        sql += " AND s.status IN ('potential','confirmed')"
    elif status in ("potential", "confirmed", "lapsed", "invalidated"):
        sql += " AND s.status=?"
        args.append(status)
    sql += " ORDER BY s.t DESC LIMIT ?"
    args.append(limit)
    c = db()
    try:
        return [row_to_signal(r, full) for r in c.execute(sql, args)]
    finally:
        c.close()


def signals_by_ids(ids):
    ids = [int(i) for i in ids][:80]
    if not ids:
        return []
    c = db()
    try:
        q = ("SELECT s.*, n.note AS note, n.verdict AS verdict FROM signals s LEFT JOIN notes n ON n.setup_id=s.setup_id AND n.symbol=s.symbol "
             "AND n.tf=s.tf AND n.t=s.t WHERE s.id IN (%s)" % ",".join("?" * len(ids)))
        return [row_to_signal(r, True) for r in c.execute(q, ids)]
    finally:
        c.close()


def get_notes(setup_id, symbol=None, tf=None, limit=500):
    sql, args = "SELECT * FROM notes WHERE setup_id=?", [setup_id]
    for col, val in (("symbol", symbol), ("tf", tf)):
        if val not in (None, ""):
            sql += f" AND {col}=?"
            args.append(val)
    sql += " ORDER BY t DESC LIMIT ?"
    args.append(limit)
    c = db()
    try:
        out = []
        for r in c.execute(sql, args):
            d = dict(r)
            d["candle"] = json.loads(d["candle"]) if d.get("candle") else None
            out.append(d)
        return out
    finally:
        c.close()


def save_note(setup_id, symbol, tf, t, verdict, note, candle=None):
    """Empty verdict and empty note delete the note. Notes are keyed by candle (not by test run) so they survive re-runs."""
    c = db()
    try:
        with c:
            if not verdict and not note:
                c.execute("DELETE FROM notes WHERE setup_id=? AND symbol=? AND tf=? AND t=?", (setup_id, symbol, tf, t))
            else:
                c.execute("INSERT OR REPLACE INTO notes VALUES (?,?,?,?,?,?,?,?)",
                          (setup_id, symbol, tf, t, verdict or None, note or None, json.dumps(candle) if candle else None, int(time.time())))
    finally:
        c.close()


# -------------------------------------------------------- offline test (bot)

def _hist(row, status):
    h = json.loads(row["details"]).get("history", []) if row is not None and row["details"] else []
    if not h or h[-1]["status"] != status:
        h.append({"ts": int(time.time()), "status": status})
    return h


def process_pair(symbol, tf, candles, setups, mode="offline"):
    """Evaluate one asset/timeframe for every setup that uses this timeframe:
    1. closed candles after the cursor -> CONFIRMED (or INVALIDATED when an earlier potential no longer qualifies),
    2. the forming candle -> POTENTIAL / lapsed (early warning),
    3. simulate the trade of every confirmed signal that is not finished yet.
    Returns the list of NEW or changed detections (for logging)."""
    closed = [k for k in candles if k["closed"]]
    forming = [k for k in candles if not k["closed"]]
    changed = []
    if not closed:
        return changed
    pos = {k["t"]: i for i, k in enumerate(closed)}
    c = db()
    try:
        for setup in setups:
            sid, params = setup["id"], get_params(setup["id"])
            if tf not in params["timeframes"]:
                continue
            pid_now = snap_params(params)
            cur = c.execute("SELECT last_t FROM cursor WHERE setup_id=? AND symbol=? AND tf=?", (sid, symbol, tf)).fetchone()
            todo = {closed[-1]["t"]} if cur is None else {k["t"] for k in closed if k["t"] > cur["last_t"]}
            stale = c.execute("SELECT t FROM signals WHERE setup_id=? AND mode=? AND symbol=? AND tf=? AND status IN ('potential','lapsed')",
                              (sid, mode, symbol, tf)).fetchall()
            todo |= {r["t"] for r in stale if r["t"] in pos}
            with c:
                for t in sorted(todo):                                               # 1) closed candles
                    sig, row = eng.detect(params, closed, pos[t]), get_signal(c, sid, mode, symbol, tf, t)
                    if sig:
                        if row is None or row["status"] != "confirmed":
                            upsert_signal(c, sid, mode, symbol, tf, sig, "confirmed", history=_hist(row, "confirmed"), params_id=pid_now)
                            changed.append((setup, symbol, tf, sig, "confirmed"))
                    elif row is not None and row["status"] in ("potential", "lapsed"):
                        c.execute("UPDATE signals SET status='invalidated', details=? WHERE id=?",
                                  (json.dumps({**json.loads(row["details"] or "{}"), "history": _hist(row, "invalidated")}), row["id"]))
                        changed.append((setup, symbol, tf, {"t": t, "direction": row["direction"]}, "invalidated"))
                c.execute("INSERT OR REPLACE INTO cursor VALUES (?,?,?,?)", (sid, symbol, tf, closed[-1]["t"]))
                if forming and params["potential"]["enabled"]:                      # 2) the forming candle
                    cand = closed + forming[-1:]
                    sig, row = eng.detect(params, cand, len(cand) - 1, "potential"), get_signal(c, sid, mode, symbol, tf, forming[-1]["t"])
                    if sig and (row is None or row["status"] in ("potential", "lapsed")):
                        was = None if row is None else row["status"]
                        upsert_signal(c, sid, mode, symbol, tf, sig, "potential", history=_hist(row, "potential"), params_id=pid_now)
                        if was != "potential" and params["potential"]["notify"]:
                            changed.append((setup, symbol, tf, sig, "potential"))
                    elif not sig and row is not None and row["status"] == "potential":
                        c.execute("UPDATE signals SET status='lapsed', details=? WHERE id=?",
                                  (json.dumps({**json.loads(row["details"] or "{}"), "history": _hist(row, "lapsed")}), row["id"]))
                open_rows = c.execute("SELECT * FROM signals WHERE setup_id=? AND mode=? AND symbol=? AND tf=? AND status='confirmed' "
                                      "AND result IN ('pending','open')", (sid, mode, symbol, tf)).fetchall()
                for r in open_rows:                                                  # 3) trades of confirmed signals
                    i = pos.get(r["t"])
                    if i is None:
                        continue
                    det = json.loads(r["details"] or "{}")
                    sig = {"t": r["t"], "direction": r["direction"], "trigger": r["entry"], "stop": r["stop"], "sma": r["sma"],
                           "variant": r["variant"], **{k: det.get(k) for k in ("metrics", "sma_prev", "risk_nominal", "candle")}}
                    own = get_param_set(det.get("params_id")) or params       # the trade keeps the rules it was opened with
                    trade = eng.simulate(own, sig, closed, i)
                    upsert_signal(c, sid, mode, symbol, tf, sig, "confirmed", trade, det.get("history"), params_id=det.get("params_id") or pid_now)
    finally:
        c.close()
    return changed


def _announce(changed):
    for setup, symbol, tf, sig, status in changed:
        word = "bullish" if sig["direction"] == "bullish" else "bearish"
        extra = f" ({sig['variant']})" if "variant" in sig else ""
        log(f"in {symbol} in timeframe {tf} {word} {setup['name']} {status.upper()}{extra} - marked on chart")


class StrategyBot:
    def __init__(self):
        self.running = False
        self.due = {}                                   # (symbol, tf) -> ms when the pair is evaluated next
        self.state = {"last_cycle_ts": None, "last_error": None, "last_error_ts": None, "pairs": 0,
                      "new_signals": 0, "started_ts": None}
        self.enabled = True

    def start(self):
        init_db()
        self.enabled = get_meta("bot_enabled", "1") == "1"
        self.running = True
        self.state["started_ts"] = int(time.time())
        threading.Thread(target=self._loop, daemon=True, name="strategy-bot").start()

    def set_enabled(self, on):
        self.enabled = bool(on)
        set_meta("bot_enabled", "1" if on else "0")

    def scan_now(self):
        self.due.clear()

    def status(self):
        return {**self.state, "enabled": self.enabled, "running": self.running, "assets": get_assets(),
                "interval_seconds": CYCLE_SECONDS, "potential_poll_seconds": POTENTIAL_POLL_SECONDS}

    def _loop(self):
        log("bot started (offline test)")
        while self.running:
            try:
                if self.enabled:
                    self.cycle()
            except Exception as error:
                self.state.update(last_error=f"unexpected: {error!r}", last_error_ts=int(time.time()))
            time.sleep(CYCLE_SECONDS)

    def cycle(self):
        wanted, params_of, poll = {}, {}, False
        for s in eng.all_setups().values():
            p = params_of[s["id"]] = get_params(s["id"])
            poll = poll or p["potential"]["enabled"]
            for tf in p["timeframes"]:
                wanted.setdefault(tf, []).append(s)
        pairs = [(sym, tf) for sym in get_assets() for tf in wanted]
        self.state["pairs"] = len(pairs)
        for sym, tf in pairs:
            if not (self.enabled and self.running):
                return
            now = int(time.time() * 1000)
            if self.due.get((sym, tf), 0) > now:
                continue
            try:
                need = max(params_of[s["id"]]["sma_period"] + params_of[s["id"]]["exit"]["horizon"] +
                           params_of[s["id"]]["entry"]["expiry_bars"] + 20 for s in wanted[tf])
                candles = fetch_klines(sym, tf, min(1000, need))
                changed = process_pair(sym, tf, candles, wanted[tf])
                _announce(changed)
                self.state["new_signals"] += sum(1 for x in changed if x[4] in ("confirmed", "potential"))
                self.state["last_error"] = None
                nxt = candles[-1]["t"] + tf * 60000 + 3000
                self.due[(sym, tf)] = min(nxt, now + POTENTIAL_POLL_SECONDS * 1000) if poll else nxt
            except FeedError as error:
                self.state.update(last_error=str(error), last_error_ts=int(time.time()))
                self.due[(sym, tf)] = now + 60000
            time.sleep(0.2)
        self.state["last_cycle_ts"] = int(time.time())
        try:
            maybe_write_logs()
        except Exception as error:
            self.state.update(last_error=f"log: {error!r}", last_error_ts=int(time.time()))


bot = StrategyBot()


# ------------------------------------------------------------------ backtest

def run_backtest(setup_id, symbol, tf, bars):
    params = get_params(setup_id)
    if tf not in params["timeframes"]:
        names = ", ".join(eng.TIMEFRAMES[t] for t in params["timeframes"])
        raise ValueError(f"this setup runs only on {names} (change the timeframe filter in Edit)")
    candles = fetch_history(symbol, tf, bars)
    pid = snap_params(params)
    tag = lambda rows: [{**s, "symbol": symbol, "tf": tf} for s in rows]
    main = tag(eng.scan(params, candles))
    profiles = {}
    for prof in eng.PROFILES:                                  # the same signals under both exit profiles
        rows = main if prof == params["exit"]["profile"] else tag(eng.scan(params, candles, prof))
        profiles[prof] = eng.stats(rows)
    c = db()
    try:
        with c:
            c.execute("DELETE FROM signals WHERE setup_id=? AND mode='backtest' AND symbol=? AND tf=?", (setup_id, symbol, tf))
            for s in main:
                upsert_signal(c, setup_id, "backtest", symbol, tf, s, "confirmed", s, params_id=pid)
        ids = {r["t"]: r["id"] for r in c.execute("SELECT id, t FROM signals WHERE setup_id=? AND mode='backtest' AND symbol=? AND tf=?", (setup_id, symbol, tf))}
    finally:
        c.close()
    for s in main:
        s["id"], s["params_id"] = ids.get(s["t"]), pid
    notes = {n["t"]: n for n in get_notes(setup_id, symbol, tf, 5000)}
    for s in main:
        s["note"], s["verdict"] = (notes.get(s["t"]) or {}).get("note"), (notes.get(s["t"]) or {}).get("verdict")
    return {"symbol": symbol, "tf": tf, "candles": len(candles), "profile": params["exit"]["profile"], "params_id": pid,
            "stop_model": params["stop"]["model"],
            "from_t": candles[0]["t"] if candles else None, "to_t": candles[-1]["t"] if candles else None,
            "stats": profiles[params["exit"]["profile"]], "profiles": profiles,
            "signals": [{k: v for k, v in s.items() if k not in LEDGER_KEYS} for s in reversed(main)],
            "note": "Confirmed signals only. Potential (intrabar) signals cannot be reconstructed from OHLC history; "
                    "they are measured by the offline test."}


# ----------------------------------------------------------------------- API

def _err(msg, code=400):
    return jsonify({"error": msg}), code


def _setup_or_404(setup_id):
    return eng.all_setups().get(setup_id)


@st_bp.route("/api/strategy/tree")
def api_tree():
    out = []
    for st in eng.STRATEGIES:
        out.append({"id": st["id"], "name": st["name"], "description": st["description"], "status": st["status"],
                    "forward": st["id"] in eng.FORWARD_IDS,
                    "setups": [{"id": s["id"], "name": s["name"], "short": s["short"],
                                "actions": ["offline_test", "edit", "backtest", "diagnose"]} for s in st["setups"]]})
    return jsonify({"strategies": out})


@st_bp.route("/api/strategy/setup/<setup_id>", methods=["GET", "PUT", "DELETE"])
def api_setup(setup_id):
    setup = _setup_or_404(setup_id)
    if not setup:
        return _err("unknown setup", 404)
    if request.method == "PUT":
        try:
            clean = eng.validate_params((request.get_json(silent=True) or {}).get("params"))
        except (ValueError, TypeError, KeyError) as error:
            return _err(str(error))
        c = db()
        try:
            with c:
                c.execute("INSERT OR REPLACE INTO setup_params VALUES (?,?)", (setup_id, json.dumps(clean)))
                c.execute("DELETE FROM cursor WHERE setup_id=?", (setup_id,))
        finally:
            c.close()
        bot.scan_now()
    elif request.method == "DELETE":
        c = db()
        try:
            with c:
                c.execute("DELETE FROM setup_params WHERE setup_id=?", (setup_id,))
                c.execute("DELETE FROM cursor WHERE setup_id=?", (setup_id,))
        finally:
            c.close()
        bot.scan_now()
    params = get_params(setup_id)
    return jsonify({"id": setup_id, "name": setup["name"], "short": setup["short"], "kind": setup["kind"],
                    "description": setup["description"], "params": params,
                    "defaults": eng.default_params(setup_id), "features": eng.describe(params),
                    "timeframe_options": {str(k): v for k, v in eng.TIMEFRAMES.items()},
                    "profiles": list(eng.PROFILES), "stop_models": list(eng.STOP_MODELS)})


@st_bp.route("/api/strategy/bot", methods=["GET", "POST"])
def api_bot():
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        if "enabled" in body:
            bot.set_enabled(bool(body["enabled"]))
        if body.get("scan_now"):
            bot.scan_now()
    return jsonify(bot.status())


@st_bp.route("/api/strategy/assets", methods=["GET", "POST"])
def api_assets():
    if request.method == "POST":
        syms = sorted({str(s).upper() for s in (request.get_json(silent=True) or {}).get("symbols", [])
                       if SYMBOL_RE.match(str(s).upper())})
        c = db()
        try:
            with c:
                if syms:                                 # an empty sync never wipes the list
                    c.execute("DELETE FROM assets")
                    c.executemany("INSERT INTO assets VALUES (?,?)", [(s, int(time.time())) for s in syms])
        finally:
            c.close()
        bot.scan_now()
    return jsonify({"symbols": get_assets()})


@st_bp.route("/api/strategy/signals", methods=["GET", "DELETE"])
def api_signals():
    mode = request.args.get("mode", "all")
    if request.method == "DELETE":
        setup_id = request.args.get("setup_id")
        if not setup_id or mode not in ("offline", "backtest"):
            return _err("setup_id and mode=offline|backtest are required")
        c = db()
        try:
            with c:
                c.execute("DELETE FROM signals WHERE setup_id=? AND mode=? AND ver=?", (setup_id, mode, eng.SPEC_VERSION))
                if mode == "offline":
                    c.execute("DELETE FROM cursor WHERE setup_id=?", (setup_id,))
                    c.execute("DELETE FROM meta WHERE k=?", (f"log_count:{setup_id}",))
        finally:
            c.close()
        return jsonify({"ok": True})
    limit = max(1, min(request.args.get("limit", 200, type=int), 1000))
    return jsonify({"signals": query_signals(request.args.get("setup_id"), mode, request.args.get("symbol"),
                                             request.args.get("tf", type=int), limit, request.args.get("status", "active"),
                                             request.args.get("full") in ("1", "true"))})


@st_bp.route("/api/strategy/stats")
def api_stats():
    setup_id, mode = request.args.get("setup_id"), request.args.get("mode", "offline")
    if not setup_id:
        return _err("setup_id is required")
    rows = query_signals(setup_id, mode, limit=1000, status="all")
    trades = [r for r in rows if r["status"] == "confirmed"]
    out = eng.stats(trades)
    seen = [r for r in rows if any(h["status"] == "potential" for h in r["details"].get("history", []))]
    out["potential_funnel"] = {"seen": len(seen), "confirmed": sum(1 for r in seen if r["status"] == "confirmed"),
                               "invalidated": sum(1 for r in seen if r["status"] == "invalidated"),
                               "still_open": sum(1 for r in seen if r["status"] in ("potential", "lapsed"))}
    return jsonify(out)


@st_bp.route("/api/strategy/backtest", methods=["POST"])
def api_backtest():
    b = request.get_json(silent=True) or {}
    setup_id, symbol = b.get("setup_id"), str(b.get("symbol", "")).upper().strip()
    if not _setup_or_404(setup_id):
        return _err("unknown setup", 404)
    if not SYMBOL_RE.match(symbol):
        return _err("symbol must look like BTCUSDT")
    try:
        tf, bars = int(b.get("tf")), max(100, min(int(b.get("bars", 1000)), 5000))
        if tf not in eng.TIMEFRAMES:
            raise ValueError("unsupported timeframe")
        return jsonify(run_backtest(setup_id, symbol, tf, bars))
    except FeedError as error:
        return _err(str(error), 502)
    except (ValueError, TypeError) as error:
        return _err(str(error))


@st_bp.route("/api/strategy/diagnose")
def api_diagnose():
    """Per-candle explanation of every condition for one asset / timeframe (latest candle may be forming)."""
    setup_id, symbol, tf = request.args.get("setup_id"), str(request.args.get("symbol", "")).upper().strip(), request.args.get("tf", type=int)
    if not _setup_or_404(setup_id) or not SYMBOL_RE.match(symbol) or tf not in eng.TIMEFRAMES:
        return _err("setup_id, symbol (e.g. BTCUSDT) and tf (minutes) are required")
    bars = max(10, min(request.args.get("bars", 120, type=int), 500))
    params = get_params(setup_id)
    try:
        candles = fetch_klines(symbol, tf, min(1000, bars + params["sma_period"] + 2))
    except FeedError as error:
        return _err(str(error), 502)
    rows = eng.diagnose(params, candles, forming_last=not candles[-1]["closed"])
    return jsonify({"symbol": symbol, "tf": tf, "rows": rows[-bars:], "features": eng.describe(params)})


@st_bp.route("/api/strategy/swings")
def api_swings():
    """Waves (swing highs/lows) of one asset - the same algorithms as the chart's "Swings (waves)" indicator.
    method=sma7 (default): ?sma_len=7&streak=4&lookback=6&repeat=0     method=fractal: ?left=5&right=5&min_pct=1&min_bars=1&source=High/Low
    common: ?symbol=BTCUSDT&tf=60&bars=500"""
    symbol = str(request.args.get("symbol", "")).upper().strip()
    tf = request.args.get("tf", type=int)
    if not SYMBOL_RE.match(symbol) or tf not in eng.TIMEFRAMES:
        return _err("symbol (e.g. BTCUSDT) and tf (minutes: " + ", ".join(map(str, eng.TIMEFRAMES)) + ") are required")
    method = request.args.get("method", "sma7")
    try:
        bars = max(50, min(request.args.get("bars", 500, type=int), 5000))
        if method == "sma7":
            prm = {"sma_len": int(request.args.get("sma_len", 7)), "streak": int(request.args.get("streak", 4)),
                   "lookback": int(request.args.get("lookback", 6)), "repeat": request.args.get("repeat", "0") in ("1", "true")}
            if not (2 <= prm["sma_len"] <= 200 and 2 <= prm["streak"] <= 50 and 1 <= prm["lookback"] <= 100):
                raise ValueError("sma_len 2-200, streak 2-50, lookback 1-100")
        elif method == "fractal":
            source = request.args.get("source", "High/Low")
            if source not in ("High/Low", "Close"):
                raise ValueError("source must be High/Low or Close")
            prm = {"left": int(request.args.get("left", 5)), "right": int(request.args.get("right", 5)),
                   "min_pct": float(request.args.get("min_pct", 1)), "min_bars": int(request.args.get("min_bars", 1)), "source": source}
            if not (1 <= prm["left"] <= 100 and 1 <= prm["right"] <= 100 and 0 <= prm["min_pct"] <= 100 and 0 <= prm["min_bars"] <= 100):
                raise ValueError("left/right 1-100, min_pct 0-100, min_bars 0-100")
        else:
            raise ValueError("method must be sma7 or fractal")
        candles = fetch_history(symbol, tf, bars)
    except FeedError as error:
        return _err(str(error), 502)
    except ValueError as error:
        return _err(str(error))
    r = eng.sma7_waves(candles, prm["sma_len"], prm["streak"], prm["lookback"], prm["repeat"]) if method == "sma7" else \
        eng.swing_points(candles, prm["left"], prm["right"], prm["min_pct"], prm["min_bars"], prm["source"])
    pt = lambda q: {"t": q["t"], "price": q["p"], "type": q["type"], "structure": q.get("st") or None,
                    **({"kind": q["kind"], "confirmed_t": candles[q["ci"]]["t"]} if "ci" in q else {})}
    return jsonify({
        "method": method, "symbol": symbol, "tf": tf, "candles": len(candles), "params": prm,
        "trend": r["trend"], "stats": r["stats"], "streak": r.get("streak"),
        "pivots": [pt(q) for q in r["pts"]],
        "legs": [{"from": pt(g["from"]), "to": pt(g["to"]), "pct": round(g["pct"], 4), "abs": g["abs"],
                  "bars": g["bars"], "ratio": None if g["ratio"] is None else round(g["ratio"], 4)} for g in r["legs"]],
        "developing": None if not r["prov"] else {"t": r["prov"]["t"], "price": r["prov"]["p"], "type": r["prov"]["type"]},
    })


# ------------------------------------------------------------ notes (API)

@st_bp.route("/api/strategy/notes", methods=["GET", "POST"])
def api_notes():
    """Notes / verdicts per candle (setup, symbol, tf, candle time). A verdict of 'missed' marks a candle that should
    have been a signal. Notes survive re-running a backtest or clearing results."""
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        setup_id, symbol = b.get("setup_id"), str(b.get("symbol", "")).upper().strip()
        try:
            tf, t = int(b.get("tf")), int(b.get("t"))
        except (TypeError, ValueError):
            return _err("tf and t are required")
        verdict = b.get("verdict") or None
        if not _setup_or_404(setup_id) or not SYMBOL_RE.match(symbol) or tf not in eng.TIMEFRAMES:
            return _err("setup_id, symbol and tf are required")
        if verdict not in (None,) + VERDICTS:
            return _err("verdict must be one of: " + ", ".join(VERDICTS))
        note = str(b.get("note") or "").strip()[:4000]
        candle = b.get("candle") if isinstance(b.get("candle"), dict) else None
        save_note(setup_id, symbol, tf, t, verdict, note, candle)
        return jsonify({"ok": True})
    setup_id = request.args.get("setup_id")
    if not _setup_or_404(setup_id):
        return _err("setup_id is required")
    return jsonify({"notes": get_notes(setup_id, request.args.get("symbol"), request.args.get("tf", type=int),
                                       max(1, min(request.args.get("limit", 500, type=int), 5000)))})


# --------------------------------------------------- analysis log for AI chat

def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M") if ms else "-"


def _g(v, d=6):
    return "-" if v is None else (f"{v:.{d}g}" if isinstance(v, (int, float)) else str(v))


def _stat_table(rows):
    head = "| group | signals | trades | win rate | expectancy R | total R | profit factor | max DD R |\n|---|---|---|---|---|---|---|---|\n"
    return head + "".join(f"| {k} | {v['signals']} | {v['trades']} | {_g(v['win_rate'])}% | {_g(v['avg_r'])} | {_g(v['total_r'])} | {_g(v['profit_factor'])} | {_g(v['max_drawdown_r'])} |\n"
                          for k, v in rows)


def build_log(setup_id, mode="offline", batch=None, label="", limit=100):
    """Markdown report meant to be pasted into an AI chat: parameters, rules, statistics, the signals with their
    measurements and outcome, and the author's verdicts / notes."""
    setup, params = eng.all_setups()[setup_id], get_params(setup_id)
    all_rows = query_signals(setup_id, mode, limit=5000, status="all")
    trades = [r for r in all_rows if r["status"] == "confirmed"]
    batch = trades[:limit] if batch is None else batch                        # newest first
    st = eng.stats(trades)
    out = [f"# {setup['name']} - {mode} log {label}".rstrip(), "",
           f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC · rule version {eng.SPEC_VERSION} · "
           f"{len(batch)} signals in this log · {len(trades)} confirmed signals in total · all R values are NET of fees and slippage", "",
           "## How to use this file", "",
           "Paste the whole file into an AI chat and ask, for example: *Which signals marked invalid / missed share a pattern? "
           "Which parameter (listed below) would remove them without removing the valid ones? Are the losing trades "
           "explained by the geometry, the SMA7 position or the market context?* "
           "Rows with a verdict are the author's own judgement of the chart; 'missed' means a candle that should have been a signal.", "",
           "## Parameters", "", "```json", json.dumps(params), "```", "", "## Rules in plain words", ""]
    out += [f"- **{k}**: {v}" for k, v in eng.describe(params)]
    sets = {}
    for r in batch:
        sets.setdefault(r["details"].get("params_id"), 0)
        sets[r["details"].get("params_id")] += 1
    out += ["", "## Parameter sets the signals of this log were produced with", ""]
    for pid, n_ in sorted(sets.items(), key=lambda kv: -kv[1]):
        ps = get_param_set(pid)
        out.append(f"- `{pid or 'unknown (older signal)'}`: {n_} signals" + (f" - stop {ps['stop']['model']}, exit {ps['exit']['profile']}, ladder {ps['exit']['ladder']}, break-even at {ps['management']['breakeven_at_r']}R, fees {ps['costs']['fee_in_pct']}/{ps['costs']['fee_out_pct']}%, slippage {ps['costs']['slippage_pct']}%" if ps else ""))
    if len(sets) > 1:
        out += ["", "**Warning: these signals were produced under different parameter sets - compare them separately.**"]
    out += ["", "## Results of all confirmed signals", "", _stat_table([("all", st)] + [(k.replace("_", " "), v) for k, v in st["by_variant"].items()]
                                                                                   + list(st["by_direction"].items())
                                                                                   + [(f"tf {eng.TIMEFRAMES.get(int(k), k)}", v) for k, v in st["by_tf"].items()]
                                                                                   + [(k, v) for k, v in st["by_symbol"].items()])]
    if st["small_sample"]:
        out += [f"*Only {st['trades']} closed trades: treat every number as anecdotal.* ", ""]
    if st["win_rate_ci95"]:
        out += [f"Win rate 95% interval: {st['win_rate_ci95'][0]}-{st['win_rate_ci95'][1]}%.", ""]
    if mode == "offline":
        seen = [r for r in all_rows if any(h["status"] == "potential" for h in r["details"].get("history", []))]
        out += ["## Early-warning (potential) funnel", "",
                f"seen {len(seen)} · confirmed {sum(1 for r in seen if r['status'] == 'confirmed')} · invalidated "
                f"{sum(1 for r in seen if r['status'] == 'invalidated')} · still open {sum(1 for r in seen if r['status'] in ('potential', 'lapsed'))}", ""]
    ver = {}
    for r in batch:
        if r.get("verdict"):
            res = "open" if r["result"] in ("pending", "open") else "win" if (r.get("r") or 0) > 0 else "loss"
            ver.setdefault(r["verdict"], {}).setdefault(res, 0)
            ver[r["verdict"]][res] += 1
    if ver:
        out += ["## Verdicts vs results (this log)", "", "| verdict | win | loss | open |", "|---|---|---|---|"]
        out += [f"| {v} | {c.get('win', 0)} | {c.get('loss', 0)} | {c.get('open', 0)} |" for v, c in sorted(ver.items())]
        out += [""]
    out += ["## Signals (newest first)", "",
            "| # | time UTC | asset | tf | dir | variant | O | H | L | C | B | U | D | dom/body | minor/dom | SMA7 prev>now | trigger | stop | fill | result | net R | MFE R | MAE R | candles | params | verdict | note |",
            "|" + "---|" * 27]
    for i, r in enumerate(batch, 1):
        d, m, c = r["details"], (r["details"].get("metrics") or {}), (r["details"].get("candle") or {})
        note = (r.get("note") or "").replace("|", "/").replace("\n", " ")
        out.append(f"| {i} | {_iso(r['t'])} | {r['symbol']} | {eng.TIMEFRAMES.get(r['tf'], r['tf'])} | {r['direction']} | {r['variant']} | "
                   f"{_g(c.get('o'))} | {_g(c.get('h'))} | {_g(c.get('l'))} | {_g(c.get('c'))} | {_g(m.get('B'))} | {_g(m.get('U'))} | {_g(m.get('D'))} | "
                   f"{_g(m.get('dominant_body_ratio'), 3)} | {_g(m.get('minor_dominant_ratio'), 3)} | {_g(d.get('sma_prev'))}>{_g(r.get('sma'))} | "
                   f"{_g(r['trigger'])} | {_g(r['stop'])} | {_g(r.get('fill'))} | {r['result']} | {_g(r.get('r'), 3)} | {_g(r.get('mfe_r'), 3)} | "
                   f"{_g(r.get('mae_r'), 3)} | {_g(r.get('bars'))} | {d.get('params_id') or ''} | {r.get('verdict') or ''} | {note} |")
    sig_keys = {(r["symbol"], r["tf"], r["t"]) for r in batch}
    extra = [n for n in get_notes(setup_id, limit=2000) if (n["symbol"], n["tf"], n["t"]) not in sig_keys]
    if extra:
        out += ["", "## Notes on candles that are not signals in this log", "", "| time UTC | asset | tf | verdict | O | H | L | C | note |", "|" + "---|" * 9]
        for n in extra[:200]:
            c = n.get("candle") or {}
            out.append(f"| {_iso(n['t'])} | {n['symbol']} | {eng.TIMEFRAMES.get(n['tf'], n['tf'])} | {n.get('verdict') or ''} | {_g(c.get('o'))} | {_g(c.get('h'))} | {_g(c.get('l'))} | {_g(c.get('c'))} | {(n.get('note') or '').replace('|', '/').replace(chr(10), ' ')} |")
    return "\n".join(out) + "\n"


def write_log(setup_id, mode, batch, label):
    LOG_DIR.mkdir(exist_ok=True)
    name = f"{setup_id}_{mode}_{label}_{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    (LOG_DIR / name).write_text(build_log(setup_id, mode, batch, f"({label})"), encoding="utf-8")
    return name


def maybe_write_logs():
    """Every `log.every_signals` new confirmed offline signals -> one Markdown log with that batch (called by the bot)."""
    written = []
    for sid in eng.all_setups():
        every = get_params(sid)["log"]["every_signals"]
        if not every:
            continue
        rows = sorted(query_signals(sid, "offline", limit=5000, status="confirmed"), key=lambda r: r["t"])
        n, last = len(rows), int(get_meta(f"log_count:{sid}", "0"))
        if n < last:
            last = 0                                                           # results were cleared
        if n >= last + every:
            k = n // every * every
            name = write_log(sid, "offline", rows[last:k][::-1], f"signals-{last + 1}-{k}")
            set_meta(f"log_count:{sid}", k)
            written.append(name)
            log(f"analysis log written: strategy_logs/{name} (offline signals {last + 1}-{k}) - paste it into an AI chat")
    return written


@st_bp.route("/api/strategy/logs")
def api_logs():
    LOG_DIR.mkdir(exist_ok=True)
    files = sorted(LOG_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]
    return jsonify({"dir": str(LOG_DIR), "logs": [{"name": p.name, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)} for p in files]})


@st_bp.route("/api/strategy/logs/<name>")
def api_log_file(name):
    from flask import Response
    path = LOG_DIR / name
    if not re.match(r"^[A-Za-z0-9_.-]+\.md$", name) or not path.is_file():
        return _err("no such log", 404)
    return Response(path.read_text(encoding="utf-8"), mimetype="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@st_bp.route("/api/strategy/logs/make", methods=["POST"])
def api_log_make():
    """Create a log right now: the newest `limit` confirmed signals of a mode."""
    b = request.get_json(silent=True) or {}
    setup_id, mode = b.get("setup_id"), b.get("mode", "offline")
    if not _setup_or_404(setup_id) or mode not in ("offline", "backtest"):
        return _err("setup_id and mode=offline|backtest are required")
    limit = max(10, min(int(b.get("limit", 100)), 1000))
    rows = query_signals(setup_id, mode, limit=limit, status="confirmed")
    if not rows:
        return _err("no confirmed signals to put in a log yet")
    return jsonify({"name": write_log(setup_id, mode, rows, f"latest-{len(rows)}")})


# ------------------------------------------------- live preview of unsaved parameters

@st_bp.route("/api/strategy/preview", methods=["POST"])
def api_preview():
    """Edit page: what would the UNSAVED parameters detect on the latest candles of a real asset?
    Returns the candles with the status under the edited and under the saved parameters."""
    b = request.get_json(silent=True) or {}
    setup_id, symbol = b.get("setup_id"), str(b.get("symbol", "")).upper().strip()
    try:
        tf, bars = int(b.get("tf")), max(20, min(int(b.get("bars", 120)), 300))
        new = eng.validate_params(b.get("params"))
    except (ValueError, TypeError, KeyError) as error:
        return _err(str(error))
    if not _setup_or_404(setup_id) or not SYMBOL_RE.match(symbol) or tf not in eng.TIMEFRAMES:
        return _err("setup_id, symbol and tf are required")
    old = get_params(setup_id)
    try:
        candles = fetch_klines(symbol, tf, min(1000, bars + max(new["sma_period"], old["sma_period"]) + 3))
    except FeedError as error:
        return _err(str(error), 502)
    out = []
    for i in range(max(new["sma_period"], old["sma_period"], len(candles) - bars), len(candles)):
        forming = not candles[i]["closed"]
        st = "potential" if forming else "confirmed"
        a, o = eng.detect(new, candles, i, st), eng.detect(old, candles, i, st)
        k = candles[i]
        out.append({"t": k["t"], "o": k["o"], "h": k["h"], "l": k["l"], "c": k["c"], "forming": forming,
                    "new": {"d": a["direction"], "v": a["variant"], "s": a["status"]} if a else None,
                    "old": {"d": o["direction"], "v": o["variant"], "s": o["status"]} if o else None})
    nn, no = sum(1 for x in out if x["new"]), sum(1 for x in out if x["old"])
    return jsonify({"symbol": symbol, "tf": tf, "candles": out, "qualified": nn, "saved_qualified": no,
                    "added": sum(1 for x in out if x["new"] and not x["old"]), "removed": sum(1 for x in out if x["old"] and not x["new"])})


# ------------------------------------------------------- trade ledger / audit

@st_bp.route("/api/strategy/trades")
def api_trades():
    """Full ledger (events, stop history, targets, exits) of stored signals, e.g. ?ids=12,13 - what the chart draws."""
    try:
        ids = [int(x) for x in request.args.get("ids", "").split(",") if x.strip()]
    except ValueError:
        return _err("ids must be a comma separated list of numbers")
    return jsonify({"trades": signals_by_ids(ids)})


def _merge(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(a.get(k, {}), v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return out


@st_bp.route("/api/strategy/audit", methods=["POST"])
def api_audit():
    """Rebuild ONE trade step by step on real candles: {setup_id, symbol, tf, t, params?: partial overrides, profile?}.
    Used to compare scenarios (e.g. the logged stop model vs the owner's current rule) without touching saved results."""
    b = request.get_json(silent=True) or {}
    setup_id, symbol = b.get("setup_id"), str(b.get("symbol", "")).upper().strip()
    try:
        tf, t = int(b.get("tf")), int(b.get("t"))
        if not _setup_or_404(setup_id) or not SYMBOL_RE.match(symbol) or tf not in eng.TIMEFRAMES:
            raise ValueError("setup_id, symbol, tf and t (candle open time, ms) are required")
        params = eng.validate_params(_merge(get_params(setup_id), b.get("params")))
        profile = b.get("profile")
        if profile not in (None,) + eng.PROFILES:
            raise ValueError("profile must be one of: " + ", ".join(eng.PROFILES))
    except (ValueError, TypeError, KeyError) as error:
        return _err(str(error))
    after = params["entry"]["expiry_bars"] + params["exit"]["horizon"] + 3
    try:
        candles = fetch_klines(symbol, tf, min(1000, after + params["sma_period"] + 40), t + after * tf * 60000)
    except FeedError as error:
        return _err(str(error), 502)
    closed = [k for k in candles if k["closed"]]
    i = next((n for n, k in enumerate(closed) if k["t"] == t), None)
    if i is None:
        return _err("that candle is not in the downloaded window", 404)
    ev = eng.evaluate(params, closed, i)
    sig = eng.detect(params, closed, i)
    out = {"params_id": params_id(params), "params": params, "candle": closed[i], "evaluation": {d: {k: ev[d][k] for k in ("geometry_ok", "sma_ok", "ok", "failed")} for d in eng.DIRECTIONS} if ev else None}
    if not sig:
        return jsonify({**out, "qualified": False})
    trade = eng.simulate(params, sig, closed, i, profile)
    end = next((n for n, k in enumerate(closed) if k["t"] == trade.get("exit_t")), min(len(closed) - 1, i + 12))
    return jsonify({**out, "qualified": True, "signal": sig, "trade": trade, "candles": closed[max(0, i - 8):min(len(closed), end + 4)]})
