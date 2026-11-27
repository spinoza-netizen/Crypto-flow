"""bt_data.py - historical candle sources for the manual backtest.

Providers
---------
* binance : spot klines (crypto, and gold via PAXGUSDT).  All timeframes native.
* yahoo   : stocks / ETFs / futures through the public Yahoo chart endpoint.
            Intraday history is limited by Yahoo (about 60 days of 5m); D/W/M go back years.
* csv     : any file you export yourself (TradingView, Dukascopy, ...) -> unlimited history.

Everything is cached on disk (bt_cache.db) in aligned chunks, so a replay that is
restored after a restart sees exactly the same candles.  The cache can be deleted at any time.

STATUS: the Binance / Yahoo network code could not be run by the author (no network
in the build sandbox) -> [UNVERIFIED].  The logic around it is tested with a fake provider.
"""
import os
import csv
import json
import time
import bisect
import sqlite3
import threading
import datetime as _dt
from collections import OrderedDict

import requests

from bt_engine import (MIN, HOUR, DAY, TF_MIN, TF_ORDER, tf_ms, bucket_open, bucket_back,
                       aggregate)

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DB = os.path.join(HERE, 'bt_cache.db')
ASSETS_FILE = os.path.join(HERE, 'bt_assets.json')
_lock = threading.RLock()
_BASE_TF = {1: '1', 5: '5', 15: '15', 60: '60'}


class DataError(Exception):
    pass


def now_ms():
    return int(time.time() * 1000)


# ------------------------------------------------------------------------- assets
def load_assets(path=None):
    path = path or ASSETS_FILE
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    out = []
    for a in raw.get('assets', []):
        a = dict(a)
        a.setdefault('base', 1 if a.get('source') == 'binance' else 5)
        a.setdefault('decimals', 2)
        a.setdefault('enabled', True)
        a.setdefault('group', 'other')
        a.setdefault('name', a['id'])
        out.append(a)
    return out


def find_asset(asset_id, path=None):
    for a in load_assets(path):
        if a['id'] == asset_id:
            return a
    raise KeyError(asset_id)


# -------------------------------------------------------------------------- cache
def _db():
    c = sqlite3.connect(CACHE_DB, timeout=20)
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('CREATE TABLE IF NOT EXISTS chunks(k TEXT PRIMARY KEY, d TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, d TEXT, ts INTEGER)')
    return c


def cache_get(k):
    with _lock:
        c = _db()
        try:
            r = c.execute('SELECT d FROM chunks WHERE k=?', (k,)).fetchone()
        finally:
            c.close()
    return json.loads(r[0]) if r else None


def cache_put(k, rows):
    with _lock:
        c = _db()
        try:
            c.execute('INSERT OR REPLACE INTO chunks(k,d) VALUES(?,?)', (k, json.dumps(rows)))
            c.commit()
        finally:
            c.close()


def meta_get(k, max_age_ms):
    with _lock:
        c = _db()
        try:
            r = c.execute('SELECT d,ts FROM meta WHERE k=?', (k,)).fetchone()
        finally:
            c.close()
    if r and now_ms() - r[1] < max_age_ms:
        return json.loads(r[0])
    return None


def meta_put(k, v):
    with _lock:
        c = _db()
        try:
            c.execute('INSERT OR REPLACE INTO meta(k,d,ts) VALUES(?,?,?)', (k, json.dumps(v), now_ms()))
            c.commit()
        finally:
            c.close()


# ---------------------------------------------------------------------- providers
class Provider:
    native = set()      # timeframes whose native candles are bucket-aligned like ours
    mid = None          # tf used for the pre-start part of coarse forming candles
    direct = False      # True: read() returns slices directly (no chunk cache)

    def bounds(self, asset):
        raise NotImplementedError

    def chunk_span(self, tf):
        return 1000 * tf_ms(tf)

    def fetch_chunk(self, asset, tf, start, end):
        raise NotImplementedError


class BinanceProvider(Provider):
    native = set(TF_ORDER)
    mid = '60'
    HOSTS = ['https://api.binance.com', 'https://data-api.binance.vision', 'https://api.binance.vision']
    IV = {'1': '1m', '5': '5m', '15': '15m', '60': '1h', '240': '4h', 'D': '1d', 'W': '1w', 'M': '1M'}

    def _get(self, params):
        err = None
        for h in self.HOSTS:
            try:
                r = requests.get(h + '/api/v3/klines', params=params, timeout=15)
                if r.status_code == 200:
                    return r.json()
                err = 'HTTP %s from %s' % (r.status_code, h)
            except requests.RequestException as e:
                err = str(e)
        raise DataError('Binance unreachable: %s' % err)

    def bounds(self, asset):
        k = 'bounds|binance|' + asset['symbol']
        v = meta_get(k, 12 * HOUR)
        if v:
            return v[0], now_ms() - 2 * HOUR
        rows = self._get({'symbol': asset['symbol'], 'interval': '1d', 'startTime': 0, 'limit': 1})
        if not rows:
            raise DataError('No history for ' + asset['symbol'])
        first = int(rows[0][0])
        meta_put(k, [first, 0])
        return first, now_ms() - 2 * HOUR

    def fetch_chunk(self, asset, tf, start, end):
        rows = self._get({'symbol': asset['symbol'], 'interval': self.IV[tf], 'startTime': start,
                          'endTime': end - 1, 'limit': 1000})
        return [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])) for r in rows]


class YahooProvider(Provider):
    native = {'D', 'W', 'M'}
    mid = 'D'
    IV = {'1': '1m', '5': '5m', '15': '15m', 'D': '1d', 'W': '1wk', 'M': '1mo'}
    URL = 'https://query1.finance.yahoo.com/v8/finance/chart/%s'
    UA = {'User-Agent': 'Mozilla/5.0 (compatible; manual-backtest)'}

    def chunk_span(self, tf):
        if tf in ('1', '5', '15'):
            return 7 * DAY
        return 730 * DAY if tf == 'D' else 3650 * DAY

    def bounds(self, asset):
        n = now_ms()
        return n - 58 * DAY, n - HOUR     # Yahoo serves ~60 days of intraday data

    def fetch_chunk(self, asset, tf, start, end):
        if tf in ('1', '5', '15') and start < now_ms() - 59 * DAY:
            return []
        p = {'interval': self.IV[tf], 'period1': start // 1000, 'period2': end // 1000,
             'includePrePost': 'false'}
        try:
            r = requests.get(self.URL % asset['symbol'], params=p, headers=self.UA, timeout=20)
        except requests.RequestException as e:
            raise DataError('Yahoo unreachable: %s' % e)
        if r.status_code != 200:
            raise DataError('Yahoo HTTP %s for %s' % (r.status_code, asset['symbol']))
        try:
            res = r.json()['chart']['result'][0]
            ts = res.get('timestamp') or []
            q = res['indicators']['quote'][0]
        except (KeyError, IndexError, TypeError, ValueError):
            return []
        out = []
        for i, t in enumerate(ts):
            o, h, l, c = q['open'][i], q['high'][i], q['low'][i], q['close'][i]
            if None in (o, h, l, c):
                continue
            out.append((int(t) * 1000, float(o), float(h), float(l), float(c), float(q['volume'][i] or 0)))
        return out


class CsvProvider(Provider):
    native = set()
    mid = None
    direct = True
    _mem = {}

    def _load(self, asset):
        path = asset['file']
        if not os.path.isabs(path):
            path = os.path.join(HERE, path)
        if not os.path.exists(path):
            raise DataError('CSV file not found: ' + path)
        key = (path, os.path.getmtime(path))
        if key in self._mem:
            return self._mem[key]
        rows = []
        with open(path, newline='', encoding='utf-8-sig') as f:
            rd = csv.reader(f)
            head = [h.strip().lower() for h in next(rd)]

            def col(*names):
                for n in names:
                    if n in head:
                        return head.index(n)
                raise DataError('CSV needs a column named one of %s' % (names,))
            it, io, ih, il, ic = col('time', 'timestamp', 'date', 'datetime'), col('open'), col('high'), col('low'), col('close')
            iv = head.index('volume') if 'volume' in head else None
            for r in rd:
                if not r or not r[it]:
                    continue
                s = r[it].strip()
                try:
                    x = float(s)
                    t = int(x if x > 1e11 else x * 1000)
                except ValueError:
                    d = _dt.datetime.fromisoformat(s.replace('Z', '+00:00'))
                    if d.tzinfo is None:
                        d = d.replace(tzinfo=_dt.timezone.utc)
                    t = int(d.timestamp() * 1000)
                rows.append((t, float(r[io]), float(r[ih]), float(r[il]), float(r[ic]),
                             float(r[iv]) if iv is not None and r[iv] else 0.0))
        rows.sort(key=lambda x: x[0])
        keys = [x[0] for x in rows]
        for k in [k for k in self._mem if k[0] == path]:
            del self._mem[k]
        self._mem[key] = (rows, keys)
        return rows, keys

    def bounds(self, asset):
        rows, _ = self._load(asset)
        if not rows:
            raise DataError('CSV is empty')
        return rows[0][0], rows[-1][0] + int(asset.get('base', 5)) * MIN

    def read(self, asset, tf, t0, t1):
        rows, keys = self._load(asset)
        return rows[bisect.bisect_left(keys, t0):bisect.bisect_left(keys, t1)]


PROVIDERS = {'binance': BinanceProvider(), 'yahoo': YahooProvider(), 'csv': CsvProvider()}


def get_provider(name):
    if name not in PROVIDERS:
        raise DataError('Unknown data source: ' + str(name))
    return PROVIDERS[name]


def register_provider(name, prov):
    PROVIDERS[name] = prov


# --------------------------------------------------------------------------- Feed
class Feed:
    """Candle access for one asset: chunked + cached, with derivation for non-native timeframes."""

    _lru = OrderedDict()

    def __init__(self, asset, provider=None):
        self.asset = asset
        self.provider = provider or get_provider(asset['source'])
        self.base = int(asset.get('base', 1))
        if self.base not in _BASE_TF:
            raise DataError('Unsupported base interval: %s' % self.base)
        self.base_tf = _BASE_TF[self.base]
        self.base_ms = self.base * MIN
        self.mid = self.provider.mid

    # -- raw access --------------------------------------------------------------
    def _chunk(self, tf, idx):
        span = self.provider.chunk_span(tf)
        key = '%s|%s|%s|%d' % (self.asset['source'], self.asset.get('symbol') or self.asset['id'], tf, idx)
        if key in self._lru:
            self._lru.move_to_end(key)
            return self._lru[key]
        rows = cache_get(key)
        if rows is None:
            start = idx * span
            rows = [list(r) for r in self.provider.fetch_chunk(self.asset, tf, start, start + span)]
            if start + span + 2 * tf_ms(tf) < now_ms():          # only closed windows are cached
                cache_put(key, rows)
        self._lru[key] = rows
        while len(self._lru) > 128:
            self._lru.popitem(last=False)
        return rows

    def raw(self, tf, t0, t1):
        if t1 <= t0:
            return []
        if self.provider.direct:
            return [tuple(r) for r in self.provider.read(self.asset, tf, t0, t1)]
        span = self.provider.chunk_span(tf)
        out = []
        for idx in range(t0 // span, (t1 - 1) // span + 1):
            for r in self._chunk(tf, idx):
                if t0 <= r[0] < t1:
                    out.append(tuple(r))
        out.sort(key=lambda r: r[0])
        return out

    def get(self, tf, t0, t1):
        """Candles of `tf` with open time in [t0, t1) (bucket-aligned, deduplicated)."""
        if tf == self.base_tf or tf in self.provider.native:
            rows = self.raw(tf, t0, t1)
            if tf != self.base_tf:
                rows = [(bucket_open(tf, r[0]),) + tuple(r[1:]) for r in rows]
            seen, out = set(), []
            for r in rows:
                if r[0] not in seen:
                    seen.add(r[0])
                    out.append(list(r))
            return out
        # derive from the base candles
        t0b = bucket_open(tf, t0)
        rows = self.raw(self.base_tf, t0b, t1)
        return [c for c in aggregate(tf, rows) if t0 <= c[0] < t1]

    def history(self, tf, before, n):
        """Last n COMPLETED candles of tf that open before `before` (a bucket boundary)."""
        first, _ = self.bounds()
        first_b = bucket_open(tf, first)
        look = n + 2
        res = []
        for _ in range(5):
            t0 = max(first_b, bucket_back(tf, before, look))
            res = self.get(tf, t0, before)
            if len(res) >= n or t0 <= first_b:
                break
            look *= 2
        return res[-n:]

    # -- bounds / forward --------------------------------------------------------
    def bounds(self):
        return self.provider.bounds(self.asset)

    def forward(self, t_from, max_days=21):
        """Base candles from t_from on (at least one candle, if any exist within max_days)."""
        _, last = self.bounds()
        span = max(self.provider.chunk_span(self.base_tf), 7 * DAY) if self.provider.direct else self.provider.chunk_span(self.base_tf)
        t = t_from
        limit = t_from + max_days * DAY
        while t < limit and t < last:
            rows = [list(r) for r in self.raw(self.base_tf, t, t + span)]
            if rows:
                return rows
            t += span
        return []

    def first_after(self, t, max_days=21):
        rows = self.forward(t, max_days)
        for r in rows:
            if r[0] >= t:
                return r[0]
        return rows[0][0] if rows else None
