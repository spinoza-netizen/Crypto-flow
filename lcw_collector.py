"""
LiveCoinWatch collector.

Every INTERVAL seconds:
  1. request the whole coin universe (currency=BTC, cap.min=1000) from the site's internal endpoint
  2. validate the structure of the response (loudly report if the site changed it)
  3. store one row per coin in lcw_data.db
  4. delete rows older than 2 days

Rankings (list positions) are NOT stored; they are computed from the raw
values when needed (see lcw_signals.py), so any ranking can be rebuilt later.
"""

import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

DB_PATH = Path(__file__).with_name("lcw_data.db")

URL = "https://http-api.livecoinwatch.com/coins"
CAP_MIN_BTC = 1000
INTERVAL = 20                      # seconds between requests
RETENTION_SECONDS = 2 * 24 * 3600  # keep 2 days
CLEANUP_EVERY = 600                # seconds
PAGE_LIMIT = 300                   # the universe was 154 coins when tested
MAX_PAGES = 5

# Read by the web layer (/api/lcw/status)
STATE = {
    "last_ok_ts": None,
    "coins_in_last": 0,
    "last_error": None,
    "last_error_ts": None,
    "consecutive_errors": 0,
}


class SchemaError(Exception):
    """The response does not look like what we expect."""


class RateLimited(Exception):
    def __init__(self, retry_after):
        super().__init__(f"HTTP 429, retry after {retry_after}s")
        self.retry_after = retry_after


def log(message):
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[LCW {stamp}] {message}", flush=True)


# ----------------------------------------------------------------- database

def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def create_database():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lcw_snapshots (
                ts           INTEGER NOT NULL,
                code         TEXT    NOT NULL,
                name         TEXT,
                mcap_rank    INTEGER,
                price        REAL,
                volume       REAL,
                cap          REAL,
                volmcap      REAL,
                delta_hour   REAL,
                delta_day    REAL,
                delta_week   REAL,
                deltav_hour  REAL,
                deltav_day   REAL,
                order_ratio  REAL,
                markets      INTEGER,
                PRIMARY KEY (ts, code)
            ) WITHOUT ROWID
        """)
    conn.close()


def save_rows(rows):
    conn = get_conn()
    try:
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO lcw_snapshots VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
    finally:
        conn.close()


def cleanup_old(now_ts=None):
    now_ts = now_ts or int(time.time())
    conn = get_conn()
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM lcw_snapshots WHERE ts < ?",
                (now_ts - RETENTION_SECONDS,),
            )
        return cur.rowcount
    finally:
        conn.close()


# ------------------------------------------------------- fetch and validate

def _num(coin, *path, required=True):
    """Read a numeric field. Missing key / wrong type -> SchemaError."""
    value = coin
    for key in path:
        if not isinstance(value, dict) or key not in value:
            if required:
                raise SchemaError(
                    f"field '{'.'.join(path)}' is missing "
                    f"(coin: {coin.get('code')})"
                )
            return None
        value = value[key]
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SchemaError(
            f"field '{'.'.join(path)}' is not a number: {value!r} "
            f"(coin: {coin.get('code')})"
        )
    return float(value)


def _int(value):
    return None if value is None else int(value)


def parse_coins(coins, ts):
    """Validate the list of coins and turn it into DB rows."""
    rows = []
    for coin in coins:
        if not isinstance(coin, dict) or not isinstance(coin.get("code"), str):
            raise SchemaError("a coin entry has no string 'code'")
        rows.append((
            ts,
            coin["code"],
            coin.get("name"),
            _int(_num(coin, "rank", required=False)),
            _num(coin, "price"),
            _num(coin, "volume"),
            _num(coin, "cap"),
            _num(coin, "volmcap", required=False),
            _num(coin, "delta", "hour"),
            _num(coin, "delta", "day"),
            _num(coin, "delta", "week", required=False),
            _num(coin, "deltav", "hour"),
            _num(coin, "deltav", "day"),
            _num(coin, "orderRatio", required=False),
            _int(_num(coin, "markets", required=False)),
        ))
    if not rows:
        raise SchemaError("the response contains zero coins")
    return rows


def fetch_coins(session):
    coins = []
    offset = 0
    for _ in range(MAX_PAGES):
        params = {
            "offset": offset,
            "limit": PAGE_LIMIT,
            "sort": "delta.hour",
            "order": "descending",
            "currency": "BTC",
            "platforms": "",
            "cap.min": CAP_MIN_BTC,
        }
        response = session.get(URL, params=params, timeout=20)

        if response.status_code == 429:
            retry = response.headers.get("Retry-After", "60")
            raise RateLimited(int(retry) if retry.isdigit() else 60)
        response.raise_for_status()

        try:
            payload = response.json()
        except ValueError:
            raise SchemaError("response is not valid JSON")

        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise SchemaError(
                "top-level structure changed (expected a dict with a 'data' list); "
                f"keys: {list(payload)[:10] if isinstance(payload, dict) else type(payload).__name__}"
            )
        if payload.get("success") is False:
            raise SchemaError("the API reported success=false")

        page = payload["data"]
        coins.extend(page)
        total = payload.get("total")
        if not page or not isinstance(total, int) or len(coins) >= total:
            break
        offset += len(page)
    return coins


# ---------------------------------------------------------------- collector

class LcwCollector:

    def __init__(self, interval=INTERVAL):
        self.interval = interval
        self.running = True

    def start(self):
        create_database()
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self.running = False

    def _fail(self, message):
        STATE["consecutive_errors"] += 1
        STATE["last_error"] = message
        STATE["last_error_ts"] = int(time.time())
        log(message)

    def _loop(self):
        session = requests.Session()
        session.headers["User-Agent"] = "Mozilla/5.0 (CryptoMarketFlow)"
        last_cleanup = 0
        log("collector started")

        while self.running:
            delay = self.interval
            try:
                ts = int(datetime.now(timezone.utc).timestamp())
                coins = fetch_coins(session)
                rows = parse_coins(coins, ts)
                save_rows(rows)

                STATE["last_ok_ts"] = ts
                STATE["coins_in_last"] = len(rows)
                STATE["consecutive_errors"] = 0
                STATE["last_error"] = None
                log(f"snapshot saved ({len(rows)} coins)")

            except SchemaError as error:
                self._fail(
                    "DATA FORMAT CHANGED - the site response is no longer "
                    f"understood: {error}. Snapshot NOT saved."
                )
                delay = 60
            except RateLimited as error:
                self._fail(f"rate limited: {error}")
                delay = max(error.retry_after, 60)
            except requests.RequestException as error:
                self._fail(f"network/HTTP error: {error}")
                delay = min(self.interval * 2 **
                            min(STATE["consecutive_errors"], 4), 300)
            except Exception as error:
                self._fail(f"unexpected error: {error!r}")
                delay = 60

            if time.time() - last_cleanup > CLEANUP_EVERY:
                try:
                    removed = cleanup_old()
                    last_cleanup = time.time()
                    if removed:
                        log(f"cleanup: removed {removed} rows older than 2 days")
                except Exception as error:
                    log(f"cleanup error: {error!r}")

            time.sleep(delay)


if __name__ == "__main__":
    # Standalone run (without the web app)
    collector = LcwCollector()
    collector.start()
    while True:
        time.sleep(3600)
