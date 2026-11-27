"""
TradingView CRYPTOCAP market feed  -  the ONE source for TOTAL / TOTAL2 / TOTAL3 / OTHERS / BTC.D / ETH.D / USDT.D.

Replaces the old dominance.py + collector.py + database.py + analytics.py:
  * in-process thread (no subprocess, no stdout parsing)
  * answers TradingView heartbeats (~h~N) and reconnects with back-off
  * every tick is merged into a REAL 1-minute OHLC candle (table tv_ohlc in market_data.db)
  * higher timeframes are aggregated from those 1m candles (true high/low, no sampling loss)
  * the old 10-second `market_snapshots` table (if present) is converted once into 1m candles
  * analytics (market change / history for dashboard.html) are computed from the same candles

Watchlist groups (GROUPS): "dom" crypto dominances (the original TradingView CRYPTOCAP series), "mkt" indices / macro,
"fx" forex pairs against USD, "stk" top US stocks.  Every new name has a list of CANDIDATES (TradingView symbols): the
first one TradingView accepts is used, a rejected one is skipped automatically (see status()["invalid_symbols"]).
Edit the lists below to change a symbol.  History (1m + 1h bars) and live ticks work the same for every group.

Public API used by main.py:
  feed = MarketFeed(); feed.start()
  get_market_change(minutes), get_market_history(minutes), watch_rows(), index_candles(name, tf_minutes, limit), feed.status()
"""
import json
import random
import sqlite3
import string
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import websocket                       # pip install websocket-client
except ImportError:                        # the rest of the app still runs; status() reports it
    websocket = None

# same file the old collector used
DB_PATH = Path(__file__).with_name("market_data.db")
RETENTION_SECONDS = 180 * 24 * 3600
TV_URL = "wss://data.tradingview.com/socket.io/websocket"

# chart/watchlist name -> TradingView symbol
SYMBOLS = {
    "TOTAL": "CRYPTOCAP:TOTAL",
    "TOTAL2": "CRYPTOCAP:TOTAL2",
    "TOTAL3": "CRYPTOCAP:TOTAL3",
    "OTHERS": "CRYPTOCAP:OTHERS",
    "BTC.D": "CRYPTOCAP:BTC.D",
    "ETH.D": "CRYPTOCAP:ETH.D",
    "USDT.D": "CRYPTOCAP:USDT.D",
    # stablecoins dominance (not part of the dashboard analytics, see LEGACY)
    "STABLE.C.D": "CRYPTOCAP:STABLE.C.D",
}
_DOM_NAMES = list(SYMBOLS)

# ---- extra groups for the chart watchlists: name -> candidate TradingView symbols (first accepted one wins) ----
_MKT = {
    "DJI": ["TVC:DJI", "DJ:DJI"],                              # Dow Jones Industrial Average
    "DXY": ["TVC:DXY", "CAPITALCOM:DXY"],                      # US Dollar Index
    "NDQ": ["TVC:NDQ", "NASDAQ:NDX"],                          # Nasdaq 100 index
    "SPX": ["TVC:SPX", "SP:SPX"],                              # S&P 500 index
    "US100": ["OANDA:NAS100USD", "CAPITALCOM:US100", "PEPPERSTONE:NAS100"],   # Nasdaq 100 CFD
    "US10": ["TVC:US10", "CAPITALCOM:US10"],                   # US 10-year government bond
    "US500": ["OANDA:SPX500USD", "CAPITALCOM:US500", "FOREXCOM:SPXUSD"],      # S&P 500 CFD
    "USOIL": ["TVC:USOIL", "OANDA:WTICOUSD"],                  # WTI crude oil
    "VIX": ["TVC:VIX", "CBOE:VIX"],                            # volatility index
    "US10Y": ["TVC:US10Y"],                                    # US 10-year yield
    "XAG": ["OANDA:XAGUSD", "TVC:SILVER"],                     # silver
    "XAUUSD": ["OANDA:XAUUSD", "TVC:GOLD"],                    # gold
}
_FX = {                                                        # forex pairs against the US dollar
    "EURUSD": ["FX:EURUSD", "OANDA:EURUSD", "FX_IDC:EURUSD"],
    "GBPUSD": ["FX:GBPUSD", "OANDA:GBPUSD", "FX_IDC:GBPUSD"],
    "USDJPY": ["FX:USDJPY", "OANDA:USDJPY", "FX_IDC:USDJPY"],
    "USDCHF": ["FX:USDCHF", "OANDA:USDCHF", "FX_IDC:USDCHF"],
}
# top US companies by market cap (ranking of mid 2026 - it changes, edit the list); (ticker, exchanges to try)
_STK = [("NVDA", "NASDAQ NYSE"), ("GOOGL", "NASDAQ NYSE"), ("AAPL", "NASDAQ NYSE"), ("MSFT", "NASDAQ NYSE"),
        ("AMZN", "NASDAQ NYSE"), ("AVGO", "NASDAQ NYSE"), ("TSLA", "NASDAQ NYSE"), ("META", "NASDAQ NYSE"),
        ("MU", "NASDAQ NYSE"), ("BRK.B", "NYSE NASDAQ"), ("LLY", "NYSE NASDAQ"), ("WMT", "NASDAQ NYSE"),
        ("JPM", "NYSE NASDAQ"), ("V", "NYSE NASDAQ"), ("ORCL", "NYSE NASDAQ"), ("XOM", "NYSE NASDAQ"),
        ("NFLX", "NASDAQ NYSE"), ("COST", "NASDAQ NYSE"), ("MA", "NYSE NASDAQ"), ("PLTR", "NASDAQ NYSE")]
CANDIDATES = {**_MKT, **_FX, **{t: [f"{e}:{t}" for e in ex.split()] for t, ex in _STK}}
GROUPS = {                                                     # id -> (label, names)
    "dom": ("Crypto Dominances", _DOM_NAMES),
    "mkt": ("Markets", list(_MKT)),
    "fx": ("Forex", list(_FX)),
    "stk": ("US Stocks", [t for t, _ in _STK]),
}
SYMBOLS.update({n: c[0] for n, c in CANDIDATES.items()})
INVALID = {}                                                   # name -> TradingView symbol that no candidate could replace
_RESUB = [False]                                               # a symbol was switched: the live socket must reconnect
BY_TV = {v: k for k, v in SYMBOLS.items()}


def _next_candidate(name):
    """TradingView rejected the current symbol of `name`: switch to its next candidate. False when none is left."""
    c = CANDIDATES.get(name) or []
    cur = SYMBOLS.get(name)
    i = c.index(cur) if cur in c else -1
    if i + 1 < len(c):
        SYMBOLS[name] = c[i + 1]
        BY_TV.clear()
        BY_TV.update({v: k for k, v in SYMBOLS.items()})
        _RESUB[0] = True
        return True
    return False


def groups_info():
    return {gid: {"label": lab, "names": list(names)} for gid, (lab, names) in GROUPS.items()}
LEGACY = {  # name -> column of the old market_snapshots table / key used by dashboard.html analytics
    "TOTAL": "total", "TOTAL2": "total2", "TOTAL3": "total3", "OTHERS": "others",
    "BTC.D": "btc_dominance", "ETH.D": "eth_dominance", "USDT.D": "usdt_dominance",
}


# ------------------------------------------------------------------ database

def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    return c


_ready = False


def _ensure():
    """Queries may run before MarketFeed.start() (e.g. in tests): make sure the tables exist."""
    global _ready
    if not _ready:
        init_db()


def init_db():
    global _ready
    _ready = True
    c = conn()
    try:
        with c:
            c.execute("""CREATE TABLE IF NOT EXISTS tv_ohlc (
                name TEXT NOT NULL, t INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL,
                PRIMARY KEY (name, t)) WITHOUT ROWID""")
            c.execute("""CREATE TABLE IF NOT EXISTS tv_hist (   -- official 1-hour bars downloaded from TradingView (history while main.py was off)
                name TEXT NOT NULL, t INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL,
                PRIMARY KEY (name, t)) WITHOUT ROWID""")
            c.execute(
                "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    finally:
        c.close()
    return backfill_snapshots()


def backfill_snapshots():
    """One-time: turn the legacy 10-second market_snapshots rows into 1-minute OHLC candles."""
    c = conn()
    try:
        if c.execute("SELECT v FROM meta WHERE k='backfilled'").fetchone():
            return 0
        has = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_snapshots'").fetchone()
        done, batch, cur_m, agg = 0, [], None, {}

        def flush_minute():
            for name, a in agg.items():
                batch.append((name, cur_m, a[0], a[1], a[2], a[3]))
            agg.clear()

        if has:
            cols = ",".join(LEGACY.values())
            for row in c.execute(f"SELECT timestamp,{cols} FROM market_snapshots ORDER BY timestamp"):
                m = row[0] // 60 * 60
                if cur_m is not None and m != cur_m:
                    flush_minute()
                    if len(batch) >= 20000:
                        with c:
                            c.executemany(
                                "INSERT OR IGNORE INTO tv_ohlc VALUES (?,?,?,?,?,?)", batch)
                        done += len(batch)
                        batch = []
                cur_m = m
                for name, v in zip(LEGACY, row[1:]):
                    if v is None:
                        continue
                    a = agg.get(name)
                    if a is None:
                        agg[name] = [v, v, v, v]
                    else:
                        a[1], a[2], a[3] = max(a[1], v), min(a[2], v), v
            if cur_m is not None:
                flush_minute()
        with c:
            if batch:
                c.executemany(
                    "INSERT OR IGNORE INTO tv_ohlc VALUES (?,?,?,?,?,?)", batch)
            done += len(batch)
            c.execute("INSERT OR REPLACE INTO meta VALUES ('backfilled','1')")
        return done
    finally:
        c.close()


def write_rows(rows):
    c = conn()
    try:
        with c:
            c.executemany(
                "INSERT INTO tv_ohlc (name,t,o,h,l,c) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(name,t) DO UPDATE SET h=MAX(h,excluded.h), l=MIN(l,excluded.l), c=excluded.c",
                rows)
    finally:
        c.close()


def cleanup_old():
    c = conn()
    try:
        with c:
            c.execute("DELETE FROM tv_ohlc WHERE t < ?",
                      (int(time.time()) - RETENTION_SECONDS,))
    finally:
        c.close()


# ------------------------------------------------------- history from TradingView

HIST_BARS = 5000          # most TradingView gives to an anonymous session


CHUNK = 8                  # symbols per websocket (TradingView answers slowly when too many series are requested at once)


def _fetch_series(interval, count, names=None, timeout=45):
    """Download `count` bars of `interval` ("1", "60") for `names` (default: every valid symbol), CHUNK per socket.
    Returns ({name: [(t,o,h,l,c), ...]}, [error strings], [names whose symbol TradingView rejected]).
    t = bar open time, unix seconds (UTC)."""
    names = [n for n in (names or list(SYMBOLS)) if n not in INVALID]
    bars, errors, rejected = {}, [], []
    for i in range(0, len(names), CHUNK):
        b, e, r = _fetch_chunk(interval, count, names[i:i + CHUNK], timeout)
        bars.update(b)
        errors += e
        rejected += r
    return bars, errors, rejected


def _fetch_chunk(interval, count, names, timeout):
    ws = websocket.create_connection(
        TV_URL, origin="https://data.tradingview.com", timeout=15)
    ws.settimeout(10)
    bars, errors, rejected, pending = {}, [], [], {}
    try:
        _send(ws, "set_auth_token", ["unauthorized_user_token"])
        for name in names:
            tv = SYMBOLS[name]
            cs = _rand("cs_")
            pending[cs] = name
            _send(ws, "chart_create_session", [cs, ""])
            _send(ws, "resolve_symbol", [
                  cs, "sds_sym_1", '={"symbol":"%s","adjustment":"splits"}' % tv])
            _send(ws, "create_series", [cs, "sds_1",
                  "s1", "sds_sym_1", interval, count, ""])
        deadline = time.time() + timeout
        while pending and time.time() < deadline:
            try:
                msg = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            if not msg:
                break
            for payload in iter_payloads(msg):
                if payload.startswith("~h~"):
                    ws.send(f"~m~{len(payload)}~m~{payload}")
                    continue
                try:
                    r = json.loads(payload)
                except ValueError:
                    continue
                m, p = r.get("m"), r.get("p") or []
                cs = p[0] if p else None
                if cs not in pending:
                    continue
                if m == "timescale_update":
                    for it in ((p[1] or {}).get("sds_1") or {}).get("s") or []:
                        v = it.get("v") or []
                        if len(v) >= 5 and all(isinstance(x, (int, float)) for x in v[:5]):
                            bars.setdefault(pending[cs], {})[int(v[0])] = (
                                int(v[0]), v[1], v[2], v[3], v[4])
                elif m == "series_completed":
                    pending.pop(cs)
                elif m in ("symbol_error", "series_error", "critical_error"):
                    name = pending.pop(cs)
                    if m == "symbol_error":
                        rejected.append(name)
                    errors.append(f"{name}: {m} {p[1:3]}")
        for name in pending.values():
            errors.append(f"{name}: no answer within {timeout}s")
    finally:
        try:
            ws.close()
        except Exception:
            pass
    return {n: [b[t] for t in sorted(b)] for n, b in bars.items()}, errors, rejected


def backfill_history():
    """Fill the holes left while main.py was not running. Existing live 1m candles are never overwritten.
    A symbol TradingView rejects is retried with its next candidate; when none is left it is listed in INVALID and
    skipped from then on (it does not make the backfill retry forever).  Returns (rows_added, errors)."""
    _ensure()
    errors, added = [], 0
    for interval, table, verb in (("1", "tv_ohlc", "INSERT OR IGNORE"), ("60", "tv_hist", "INSERT OR REPLACE")):
        data, names = {}, None
        for _round in range(4):
            got, errs, rejected = _fetch_series(interval, HIST_BARS, names)
            data.update(got)
            retry = []
            for n in rejected:
                if _next_candidate(n):
                    retry.append(n)
                else:
                    INVALID[n] = SYMBOLS[n]
            errors += [e for e in errs if e.split(":")[0] not in rejected]
            if not retry:
                break
            names = retry
        c = conn()
        try:
            before = c.total_changes
            with c:
                for name, rows in data.items():
                    # the newest bar is still forming
                    rows = rows[:-1]
                    c.executemany(f"{verb} INTO {table} (name,t,o,h,l,c) VALUES (?,?,?,?,?,?)",
                                  [(name,) + r for r in rows])
            added += c.total_changes - before
        finally:
            c.close()
    _CACHE.clear()
    return added, errors


def _close_at(c, name, ts, tol=None):
    """(time, close) of the newest known value at or before ts, from live 1m candles or official 1h bars.
    With `tol` (seconds) a value older than ts - tol is rejected (None) instead of silently used."""
    best = c.execute(
        "SELECT t,c FROM tv_ohlc WHERE name=? AND t<=? ORDER BY t DESC LIMIT 1", (name, ts)).fetchone()
    h = c.execute("SELECT t,c FROM tv_hist WHERE name=? AND t<=? ORDER BY t DESC LIMIT 1",
                  (name, ts - 3540)).fetchone()
    if h and (best is None or h[0] + 3540 > best[0]):
        # close of an hourly bar = its last minute
        best = (h[0] + 3540, h[1])
    if best is None or (tol is not None and ts - best[0] > tol):
        return None
    return best


# ------------------------------------------------------------ TradingView feed

def _rand(prefix):
    return prefix + "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(12))


def _send(ws, method, params):
    msg = json.dumps({"m": method, "p": params}, separators=(",", ":"))
    ws.send(f"~m~{len(msg)}~m~{msg}")


def iter_payloads(message):
    """Yield every length-prefixed payload (~m~N~m~...) of one WebSocket frame."""
    pos = 0
    while True:
        a = message.find("~m~", pos)
        if a == -1:
            return
        b = message.find("~m~", a + 3)
        if b == -1:
            return
        try:
            n = int(message[a + 3:b])
        except ValueError:
            pos = b + 3
            continue
        start, end = b + 3, b + 3 + n
        if end > len(message):
            return
        yield message[start:end]
        pos = end


class MarketFeed:

    def __init__(self):
        self.cur, self.last, self.dirty, self.pending = {}, {}, set(), []
        self.lock = threading.Lock()
        self.running = False
        self.backoff = 2
        self._status = {"connected": False, "last_tick_ts": None, "last_error": None, "restarts": 0,
                        "library": websocket is not None, "backfilled_minutes": 0,
                        "history": {"last_ok_ts": None, "rows_added": 0, "errors": []}}
        self.need_backfill = True

    # -- lifecycle
    def start(self):
        self._status["backfilled_minutes"] = init_db()
        self.running = True
        if websocket is None:
            self._status["last_error"] = "websocket-client is not installed (pip install websocket-client)"
            return
        threading.Thread(target=self._reader, daemon=True,
                         name="tv-reader").start()
        threading.Thread(target=self._flusher, daemon=True,
                         name="tv-flusher").start()
        threading.Thread(target=self._backfiller, daemon=True,
                         name="tv-history").start()

    def stop(self):
        self.running = False

    def status(self):
        s = dict(self._status)
        s["values"] = dict(self.last)
        s["invalid_symbols"] = dict(INVALID)                      # TradingView symbols nobody accepted (edit CANDIDATES)
        s["tv_symbols"] = {n: tv for n, tv in SYMBOLS.items() if n in CANDIDATES}
        s["age_seconds"] = None if not s["last_tick_ts"] else round(
            time.time() - s["last_tick_ts"], 1)
        return s

    # -- ticks -> 1m candles
    def tick(self, name, price, now=None):
        now = now or time.time()
        m = int(now // 60 * 60)
        with self.lock:
            c = self.cur.get(name)
            if c is None:
                c = {"t": m, "o": price, "h": price, "l": price, "c": price}
            # new minute: open = previous close (no gaps)
            elif c["t"] < m:
                self.pending.append(
                    (name, c["t"], c["o"], c["h"], c["l"], c["c"]))
                p = c["c"]
                c = {"t": m, "o": p, "h": max(
                    p, price), "l": min(p, price), "c": price}
            else:
                c["h"], c["l"], c["c"] = max(
                    c["h"], price), min(c["l"], price), price
            self.cur[name] = c
            self.dirty.add(name)
            self.last[name] = price
            self._status["last_tick_ts"] = now

    def _flusher(self):
        last_clean = 0
        while self.running:
            time.sleep(2)
            try:
                now = time.time()
                m = int(now // 60 * 60)
                with self.lock:
                    fresh = self._status["last_tick_ts"] and now - \
                        self._status["last_tick_ts"] < 120
                    for name, c in list(self.cur.items()):
                        if c["t"] < m and fresh:           # quiet minute while connected -> flat candle
                            self.pending.append(
                                (name, c["t"], c["o"], c["h"], c["l"], c["c"]))
                            self.cur[name] = {"t": m, "o": c["c"],
                                              "h": c["c"], "l": c["c"], "c": c["c"]}
                            self.dirty.add(name)
                    rows, self.pending = self.pending, []
                    for name in self.dirty:
                        c = self.cur[name]
                        rows.append(
                            (name, c["t"], c["o"], c["h"], c["l"], c["c"]))
                    self.dirty = set()
                if rows:
                    write_rows(rows)
                if now - last_clean > 3600:
                    cleanup_old()
                    last_clean = now
            except Exception as error:
                self._status["last_error"] = f"flush: {error!r}"

    # -- history download: at start, and again after a long outage (at most every 10 min)
    def _backfiller(self):
        # let the live feed connect first
        time.sleep(5)
        last = 0
        while self.running:
            if self.need_backfill and time.time() - last >= 600:
                self.need_backfill, last = False, time.time()
                try:
                    added, errors = backfill_history()
                    self._status["history"] = {"last_ok_ts": int(
                        time.time()), "rows_added": added, "errors": errors}
                    if errors:
                        self.need_backfill = True            # retry later
                except Exception as error:
                    self._status["history"]["errors"] = [
                        f"{type(error).__name__}: {error}"]
                    self.need_backfill = True
            time.sleep(15)

    # -- websocket reader
    def _reader(self):
        while self.running:
            try:
                self._session()
            except Exception as error:
                self._status["last_error"] = f"{type(error).__name__}: {error}"
            self._status["connected"] = False
            if not self.running:
                break
            self._status["restarts"] += 1
            time.sleep(self.backoff)
            self.backoff = min(self.backoff * 2, 60)

    def _session(self):
        ws = websocket.create_connection(
            TV_URL, origin="https://data.tradingview.com", timeout=15)
        # heartbeats keep arriving; 45 s of silence = dead link
        ws.settimeout(45)
        try:
            qs = _rand("qs_")
            _send(ws, "set_auth_token", ["unauthorized_user_token"])
            _send(ws, "quote_create_session", [qs])
            _send(ws, "quote_set_fields", [qs, "lp", "lp_time"])
            for name, tv in list(SYMBOLS.items()):
                if name not in INVALID:
                    _send(ws, "quote_add_symbols", [qs, tv])
            self._status["connected"] = True
            lt = self._status["last_tick_ts"]
            if lt and time.time() - lt > 120:
                # we were offline: fetch what was missed
                self.need_backfill = True
            while self.running:
                if _RESUB[0]:                                     # a symbol was replaced by its next candidate
                    _RESUB[0] = False
                    raise ConnectionError("symbol list changed - reconnecting")
                msg = ws.recv()
                if not msg:
                    raise ConnectionError("empty frame")
                for payload in iter_payloads(msg):
                    # heartbeat: must be echoed back
                    if payload.startswith("~h~"):
                        ws.send(f"~m~{len(payload)}~m~{payload}")
                        continue
                    try:
                        r = json.loads(payload)
                    except ValueError:
                        continue
                    if r.get("m") != "qsd":
                        continue
                    d = r["p"][1]
                    name = BY_TV.get(d.get("n"))
                    lp = (d.get("v") or {}).get("lp")
                    if name and isinstance(lp, (int, float)):
                        self.tick(name, float(lp))
                        self.backoff = 2
        finally:
            try:
                ws.close()
            except Exception:
                pass


# ------------------------------------------------------------------ queries

def bucket(ts, m):
    """Start (unix seconds) of the m-minute bucket containing ts. UTC; weeks start Monday; months on the 1st."""
    if m < 1440:
        return ts // (m * 60) * (m * 60)
    d = datetime.fromtimestamp(ts, timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0)
    if m == 10080:
        d -= timedelta(days=d.weekday())
    elif m >= 43200:
        d = d.replace(day=1)
    return int(d.timestamp())


_CACHE = {}


def index_candles(name, m, limit=300):
    """Real OHLC candles (t in ms) of one series, aggregated from the stored 1-minute candles."""
    _ensure()
    if name not in SYMBOLS:
        return []
    key = (name, m, limit)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 10:
        return hit[1]
    c = conn()
    try:
        last = c.execute(
            "SELECT MAX(t) FROM tv_ohlc WHERE name=?", (name,)).fetchone()[0]
        if last is None:
            return []
        span = limit * (m if m < 43200 else 31 * 1440) * 60
        rows = c.execute(
            "SELECT t,o,h,l,c FROM tv_ohlc WHERE name=? AND t>=? ORDER BY t", (name, last - span)).fetchall()
        if m >= 60:                                  # official hourly bars cover the time main.py was off
            hist = c.execute(
                "SELECT t,o,h,l,c FROM tv_hist WHERE name=? AND t>=? ORDER BY t", (name, last - span)).fetchall()
            if hist:
                rows = hist + [r for r in rows if r[0] >= hist[-1][0] + 3600]
    finally:
        c.close()
    out, cur = [], None
    for t, o, h, l, cl in rows:
        b = bucket(t, m) * 1000
        if cur is None or cur["t"] != b:
            cur = {"t": b, "o": o, "h": h, "l": l, "c": cl, "v": 0}
            out.append(cur)
        else:
            cur["h"], cur["l"], cur["c"] = max(
                cur["h"], h), min(cur["l"], l), cl
    out = out[-limit:]
    _CACHE[key] = (time.time(), out)
    return out


def snapshot_at(ts=None):
    """All 7 values as of `ts` (latest candle close <= ts). Keys follow the legacy column names. None if incomplete."""
    _ensure()
    c = conn()
    try:
        if ts is None:
            ts = c.execute("SELECT MAX(t) FROM tv_ohlc").fetchone()[0]
            if ts is None:
                return None
        snap, newest = {}, 0
        for name, key in LEGACY.items():
            r = _close_at(c, name, ts)
            if r is None:
                return None
            snap[key] = r[1]
            newest = max(newest, r[0])
        snap["timestamp"] = newest
        return snap
    finally:
        c.close()


def calculate_market_structure(s):
    """TOTAL/TOTAL2/TOTAL3/OTHERS -> BTC, ETH, top10 and the other alts (for rotation analysis)."""
    return {"btc": s["total"] - s["total2"], "eth": s["total2"] - s["total3"],
            "top10": s["total3"] - s["others"], "other_alts": s["others"]}


def _change(cur, prev):
    return None if not prev else (cur - prev) / prev * 100


def get_market_change(minutes):
    cur = snapshot_at()
    if cur is None:
        return None
    prev = snapshot_at(cur["timestamp"] - minutes * 60)
    if prev is None:
        return None
    cs, ps = calculate_market_structure(cur), calculate_market_structure(prev)
    return {
        "minutes": minutes,
        "current_timestamp": cur["timestamp"],
        "previous_timestamp": prev["timestamp"],
        "market": {"total": _change(cur["total"], prev["total"]), "btc": _change(cs["btc"], ps["btc"]),
                   "eth": _change(cs["eth"], ps["eth"]), "top10": _change(cs["top10"], ps["top10"]),
                   "other_alts": _change(cs["other_alts"], ps["other_alts"])},
        "dominance": {"btc": cur["btc_dominance"] - prev["btc_dominance"],
                      "eth": cur["eth_dominance"] - prev["eth_dominance"],
                      "usdt": cur["usdt_dominance"] - prev["usdt_dominance"]},
    }


def get_market_history(minutes=240):
    _ensure()
    c = conn()
    try:
        last = c.execute("SELECT MAX(t) FROM tv_ohlc").fetchone()[0]
        if last is None:
            return []
        series, times = {}, set()
        for name in LEGACY:
            rows = c.execute("SELECT t,c FROM tv_ohlc WHERE name=? AND t>=? ORDER BY t",
                             (name, last - minutes * 60)).fetchall()
            series[name] = dict(rows)
            times.update(series[name])
    finally:
        c.close()
    out, carry = [], {}
    # forward-fill so every minute has all 7 values
    for t in sorted(times):
        for name in LEGACY:
            if t in series[name]:
                carry[name] = series[name][t]
        if len(carry) < len(LEGACY):
            continue
        s = {LEGACY[n]: carry[n] for n in LEGACY}
        st = calculate_market_structure(s)
        out.append({"timestamp": t, "total": s["total"], "btc": st["btc"], "eth": st["eth"], "top10": st["top10"],
                    "other_alts": st["other_alts"], "btc_dominance": s["btc_dominance"],
                    "eth_dominance": s["eth_dominance"], "usdt_dominance": s["usdt_dominance"]})
    return out


def watch_rows(feed=None, group="dom"):
    """Rows for one watchlist group (default 'Crypto Dominances'; see GROUPS).
    v = latest value, v24 / v7 = value 24 h / 7 d before the latest candle (None if no data near that moment),
    hist = last hour of 1m closes, hist24 = last 24 h (5-minute closes; official hourly bars fill the gaps)."""
    _ensure()
    c = conn()
    try:
        rows, now = [], None
        for name in GROUPS.get(group, GROUPS["dom"])[1]:
            last = c.execute(
                "SELECT MAX(t) FROM tv_ohlc WHERE name=?", (name,)).fetchone()[0]
            if last is None:
                continue
            now = max(now or 0, last)
            hist = [[t, v] for t, v in c.execute(
                "SELECT t,c FROM tv_ohlc WHERE name=? AND t>=? ORDER BY t", (name, last - 3600))]
            r24 = _close_at(c, name, last - 86400, tol=7200)
            r7 = _close_at(c, name, last - 7 * 86400, tol=4 * 3600)
            minutes = c.execute(
                "SELECT t,c FROM tv_ohlc WHERE name=? AND t>=? ORDER BY t", (name, last - 86400)).fetchall()
            have = {t // 3600 * 3600 for t, _ in minutes}
            pts = [[t, v] for t, v in minutes if t % 300 == 0]
            for t, v in c.execute("SELECT t+3540,c FROM tv_hist WHERE name=? AND t>=? AND t<=? ORDER BY t",
                                  (name, last - 86400 - 3600, last)):
                if (t - 3540) not in have:                  # an hour with no live candles
                    pts.append([t, v])
            pts.sort()
            if not pts or pts[-1][0] != last:
                pts.append([last, minutes[-1][1] if minutes else hist[-1][1]])
            v = (feed.last.get(name) if feed else None) or (
                hist[-1][1] if hist else pts[-1][1])
            rows.append({"name": name, "v": v, "v24": r24[1] if r24 else None, "v7": r7[1] if r7 else None,
                         "hist": hist, "hist24": pts})
        return {"now_ts": now, "rows": rows}
    finally:
        c.close()


if __name__ == "__main__":                       # standalone test: python market_feed.py
    f = MarketFeed()
    f.start()
    while True:
        time.sleep(10)
        print(f.status())
