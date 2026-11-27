"""backtest_api.py - manual backtest (bar replay) server part.

Register in main.py:
    import backtest_api
    app.register_blueprint(backtest_api.bt_bp)

Honesty rules enforced HERE (the browser can never cheat, even by reading network traffic):
  * the server only ever sends candles up to the replay cursor (no look-ahead);
  * times are shifted by a hidden multiple of 7 days -> the hour and the weekday are real,
    the date is not;  optional price/volume masking and a hidden asset name;
  * real dates / asset / prices are revealed only after the session is ended.

DB: backtest.db (sessions + positions).  CSV mirror of FINISHED sessions: manual_backtest.csv.
"""
import os
import io
import csv
import json
import math
import time
import uuid
import bisect
import random
import sqlite3
import threading
import datetime as _dt

from flask import Blueprint, jsonify, request, send_from_directory, Response

import bt_engine as E
from bt_data import Feed, DataError, load_assets, find_asset, now_ms

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, 'backtest.db')
CSV_PATH = os.path.join(HERE, 'manual_backtest.csv')
bt_bp = Blueprint('bt', __name__)

_d = _dt.datetime(2030, 1, 1, tzinfo=_dt.timezone.utc)
_d += _dt.timedelta(days=(7 - _d.weekday()) % 7)
FAKE_ORIGIN = int(_d.timestamp() * 1000)               # a Monday 00:00 UTC
NOTE_FIELDS = ('strategy', 'tags', 'note', 'emotion', 'mistake', 'rating', 'entry_reason')
STOP_KINDS = {'filled', 'target', 'stop', 'partial', 'closed', 'cancelled'}
MAX_STEPS = 5000
SESS = {}
_glock = threading.RLock()


# ----------------------------------------------------------------------- storage
def _conn():
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.execute('PRAGMA journal_mode=WAL')
    return c


def init_db():
    c = _conn()
    c.execute('''CREATE TABLE IF NOT EXISTS sessions(
        id TEXT PRIMARY KEY, created_ts INTEGER, ended_ts INTEGER, status TEXT,
        asset_id TEXT, grp TEXT, data TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS positions(
        id TEXT PRIMARY KEY, session_id TEXT, asset_id TEXT, side TEXT, status TEXT, result TEXT,
        placed_t INTEGER, entry_t INTEGER, exit_t INTEGER, r_net REAL, pnl_net REAL,
        strategy TEXT, emotion TEXT, data TEXT)''')
    c.execute('CREATE INDEX IF NOT EXISTS ix_pos_sess ON positions(session_id)')
    c.commit()
    c.close()


def _save_session(m, grp=''):
    c = _conn()
    c.execute('INSERT OR REPLACE INTO sessions(id,created_ts,ended_ts,status,asset_id,grp,data) VALUES(?,?,?,?,?,?,?)',
              (m['id'], m['created_ts'], m.get('ended_ts'), m['status'], m['asset_id'], grp, json.dumps(m)))
    c.commit()
    c.close()


def _save_pos(sid, asset_id, p):
    c = _conn()
    meta = p.get('meta', {})
    c.execute('INSERT OR REPLACE INTO positions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
              (p['id'], sid, asset_id, p['side'], p['status'], p.get('result'), p.get('placed_t'),
               p.get('entry_t'), p.get('exit_t'), p.get('r_net'), p.get('pnl_net'),
               meta.get('strategy'), meta.get('emotion'), json.dumps(p)))
    c.commit()
    c.close()


def _iso(t):
    return _dt.datetime.fromtimestamp(t / 1000, _dt.timezone.utc).strftime('%Y-%m-%d %H:%M')


def _decimals(price, fallback=2):
    if not price or price <= 0:
        return fallback
    return max(0, min(8, 4 - int(math.floor(math.log10(price)))))


# ------------------------------------------------------------------------- views
def _k(m, reveal):
    """(price factor, size factor) applied to REAL numbers on their way to the browser."""
    if reveal:
        return 1.0, 1.0
    return m['scale'], 1.0 / m['scale']


def view_candle(c, m, reveal=False):
    s, _ = _k(m, reveal)
    vs = 1.0 if reveal else m['vscale']
    return [c[0] + m['shift'], c[1] * s, c[2] * s, c[3] * s, c[4] * s, c[5] * vs]


def view_pos(p, m, reveal=False, last_price=None):
    s, q = _k(m, reveal)
    sh = m['shift']

    def ft(t):
        return None if t is None else t + sh

    def px(x):
        return None if x is None else x * s
    mfe, mae = E.excursion_r(p)
    out = {
        'id': p['id'], 'n': p.get('n'), 'session_id': m['id'], 'side': p['side'],
        'order_type': p['order_type'], 'status': p['status'], 'result': p.get('result'),
        'tf': p.get('tf'),
        'order_price': px(p['order_price']), 'entry_price': px(p['entry_price']),
        'stop': px(p['stop']), 'stop_initial': px(p['stop_initial']),
        'targets': [{'price': px(t['price']), 'pct': t['pct'], 'hit': t['hit_t'] is not None,
                     'hit_t': ft(t['hit_t']), 'hit_price': px(t['hit_price'])} for t in p['targets']],
        'qty0': p['qty0'] * q, 'qty': p['qty'] * q,
        'notional': (p['qty0'] * p['entry_price']) if p['entry_price'] else None,
        'leverage': ((p['qty0'] * p['entry_price']) / p['balance_at_entry']) if p['entry_price'] and p['balance_at_entry'] else None,
        'risk_amount': p['risk_amount'], 'risk_pct': ((p['risk_amount'] / p['balance_at_entry'] * 100) if p['risk_amount'] and p['balance_at_entry'] else p.get('risk_pct_plan')),
        'balance_at_entry': p['balance_at_entry'],
        'fee_pct': p['fee_pct'], 'slip_pct': p['slip_pct'],
        'placed_t': ft(p.get('placed_t')), 'entry_t': ft(p.get('entry_t')), 'exit_t': ft(p.get('exit_t')),
        'exits': [{'t': ft(e['t']), 'price': px(e['price']), 'pct': e['pct'], 'kind': e['kind'], 'n': e.get('n'),
                   'pnl': e['net'], 'r': e['r'], 'fee': e['fee']} for e in p['exits']],
        'fees': p['fees'], 'pnl_gross': p['pnl_gross'], 'pnl_net': p['pnl_net'],
        'r_gross': p['r_gross'], 'r_net': p['r_net'], 'mfe_r': mfe, 'mae_r': mae,
        'bars_held': p['bars_held'], 'be_r': p['be_r'], 'be_armed': p['be_armed'],
        'ambiguous': p['ambiguous'],
        'unrealized': (E.unrealized(p, last_price) if last_price is not None else None),
    }
    out.update({f: p.get('meta', {}).get(f) for f in NOTE_FIELDS})
    if reveal:
        out['placed_real'] = _iso(p['placed_t']) if p.get('placed_t') else None
        out['entry_real'] = _iso(p['entry_t']) if p.get('entry_t') else None
        out['exit_real'] = _iso(p['exit_t']) if p.get('exit_t') else None
    return out


# ----------------------------------------------------------------------- session
class Session:
    def __init__(self, meta, asset):
        self.m = meta
        self.asset = asset
        self.feed = Feed(asset)
        self.lock = threading.RLock()
        self.base_c = []
        self.idx = -1
        self.start_i = 0
        self.eod = False
        self.aggs = {}
        self.pos = {}
        self.l1_from = 0

    # -- creation / restore -------------------------------------------------------
    def _init_base(self):
        st = self.m['start_t']
        mid = self.feed.mid
        self.l1_from = E.bucket_open(mid, st) if mid else E.bucket_open('M', st)
        rows = self.feed.get(self.feed.base_tf, self.l1_from, st + self.feed.base_ms)
        if not rows or rows[-1][0] != st:
            raise DataError('Start candle is not available')
        self.base_c = [tuple(r) for r in rows]
        self.start_i = len(self.base_c) - 1
        self.idx = self.start_i
        self.ensure_ahead(1500)

    def restore_cursor(self):
        ct = self.m['cursor_t']
        while self.base_c[-1][0] < ct and not self.eod:
            self.ensure_ahead(len(self.base_c) - self.idx + 1500)
        ts = [c[0] for c in self.base_c]
        i = bisect.bisect_left(ts, ct)
        if i >= len(ts) or ts[i] != ct:
            raise DataError('Cannot restore the replay position')
        self.idx = i

    def ensure_ahead(self, n):
        while len(self.base_c) - 1 - self.idx < n and not self.eod:
            last = self.base_c[-1][0]
            rows = [tuple(r) for r in self.feed.forward(last + self.feed.base_ms) if r[0] > last]
            if not rows:
                self.eod = True
                break
            self.base_c.extend(rows)

    # -- aggregators ----------------------------------------------------------------
    def agg(self, tf):
        a = self.aggs.get(tf)
        if a:
            return a
        if not E.tf_valid(tf, self.feed.base):
            raise ValueError('Timeframe %s is not available for this asset (base candle %sm)' % (tf, self.feed.base))
        st = self.m['start_t']
        o = E.bucket_open(tf, st)
        done = self.feed.history(tf, o, self.m['warmup'])
        pre = [c for c in self.base_c[:self.start_i + 1] if c[0] >= o]
        if o < self.l1_from and self.feed.mid:
            pre = [tuple(r) for r in self.feed.get(self.feed.mid, o, self.l1_from)] + pre
        forming = E.aggregate(tf, pre)
        a = E.Aggregator(tf, done, forming[-1] if forming else None)
        for c in self.base_c[self.start_i + 1:self.idx + 1]:
            a.push(c)
        self.aggs[tf] = a
        return a

    # -- helpers ----------------------------------------------------------------------
    @property
    def cursor_t(self):
        return self.base_c[self.idx][0]

    @property
    def price(self):
        return self.base_c[self.idx][4]

    def balance(self):
        return self.m['equity0'] + sum(p['pnl_net'] for p in self.pos.values())

    def unreal(self):
        return sum(E.unrealized(p, self.price) for p in self.pos.values())

    def _evs_out(self, evs, step=None):
        s, q = _k(self.m, False)
        out = []
        for e in evs:
            d = dict(e)
            d['t'] = e['t'] + self.m['shift']
            d['price'] = None if e.get('price') is None else e['price'] * s
            d['qty'] = None if e.get('qty') is None else e['qty'] * q
            if step is not None:
                d['step'] = step
            out.append(d)
        return out

    def _snapshot(self, p):
        """Candles around a finished trade, stored REAL (journal chart).  Revealed candles only."""
        t0, t1 = p['entry_t'], p['exit_t']
        pick = p.get('tf') if p.get('tf') in E.TF_MIN else self.m['tf']
        tfs = [t for t in E.TF_ORDER if E.tf_valid(t, self.feed.base)]
        i = tfs.index(pick) if pick in tfs else 0
        while i < len(tfs) - 1 and (t1 - t0) / E.tf_ms(tfs[i]) > 200:
            i += 1
        tf = tfs[i]
        a = self.agg(tf)
        lo = E.bucket_back(tf, t0, 30)
        hi = E.bucket_open(tf, t1)
        p['snap'] = {'tf': tf, 'c': [c for c in a.series() if lo <= c[0] <= hi]}

    def _persist(self, ids=None):
        _save_session(self.m, self.asset['group'])
        for p in self.pos.values():
            if ids is None or p['id'] in ids:
                _save_pos(self.m['id'], self.m['asset_id'], p)

    # -- views --------------------------------------------------------------------------
    def candles_out(self, tf, limit=500):
        a = self.agg(tf)
        self.m['tf'] = tf
        return [view_candle(c, self.m) for c in a.series(max(1, min(int(limit), 2000)))]

    def decimals(self):
        if self.m['mask_price']:
            return _decimals(self.price * self.m['scale'])
        return self.asset.get('decimals', 2)

    def state(self):
        a = self.asset
        hide = self.m['hide_asset']
        return {
            'id': self.m['id'], 'status': self.m['status'], 'tf': self.m['tf'], 'base': self.feed.base,
            'tfs': [t for t in E.TF_ORDER if E.tf_valid(t, self.feed.base)],
            'asset': None if hide else {'id': a['id'], 'name': a['name'], 'group': a['group']},
            'hide_asset': hide, 'mask_price': self.m['mask_price'],
            'cursor_t': self.cursor_t + self.m['shift'],
            'price': self.price * self.m['scale'], 'decimals': self.decimals(),
            'equity0': self.m['equity0'], 'balance': self.balance(), 'unrealized': self.unreal(),
            'fee_pct': self.m['fee_pct'], 'slip_pct': self.m['slip_pct'],
            'end_of_data': self.eod and self.idx >= len(self.base_c) - 1,
            'positions': [view_pos(p, self.m, False, self.price) for p in sorted(self.pos.values(), key=lambda x: x['n'])],
        }

    # -- replay ---------------------------------------------------------------------------
    def advance(self, n=1, unit='base', tf=None, stop_on_event=True, frames=False):
        with self.lock:
            if self.m['status'] != 'active':
                raise ValueError('Session has ended')
            tf = tf or self.m['tf']
            a = self.agg(tf)
            self.m['tf'] = tf
            n = max(1, int(n))
            first_open = a.cur[0] if a.cur else None
            steps = completed = 0
            events, fr, changed = [], [], set()
            stopped = None
            while True:
                self.ensure_ahead(2)
                if self.idx + 1 >= len(self.base_c):
                    stopped = 'end_of_data'
                    break
                c = self.base_c[self.idx + 1]
                self.idx += 1
                steps += 1
                self.m['cursor_t'] = c[0]
                is_new = False
                for k, ag in self.aggs.items():
                    r = ag.push(c)
                    if k == tf:
                        is_new = r
                evs = []
                for p in self.pos.values():
                    if p['status'] in ('pending', 'open'):
                        e = E.process_candle(p, c)
                        if e:
                            evs.extend(e)
                            changed.add(p['id'])
                            if p['status'] == 'closed' and 'snap' not in p:
                                self._snapshot(p)
                if evs:
                    events.extend(self._evs_out(evs, steps))
                if frames and len(fr) < 2000:
                    fr.append(view_candle(a.cur, self.m) + [1 if is_new else 0])
                hit = stop_on_event and any(e['kind'] in STOP_KINDS for e in evs)
                if unit == 'candle':
                    nxt = self.base_c[self.idx + 1] if self.idx + 1 < len(self.base_c) else None
                    if nxt is None or E.bucket_open(tf, nxt[0]) != a.cur[0]:
                        completed += 1
                done = (completed >= n) if unit == 'candle' else (steps >= n)
                if hit:
                    stopped = 'event'
                    break
                if done:
                    stopped = 'done'
                    break
                if steps >= MAX_STEPS:
                    stopped = 'max_steps'
                    break
            upd = []
            if first_open is not None:
                for cc in reversed(a.series(min(len(a.done) + 1, 3000))):
                    if cc[0] < first_open:
                        break
                    upd.append(view_candle(cc, self.m))
                upd.reverse()
            self._persist(changed)
            return {
                'stopped': stopped, 'steps': steps, 'completed': completed,
                'cursor_t': self.cursor_t + self.m['shift'], 'price': self.price * self.m['scale'],
                'events': events, 'updates': upd, 'frames': fr if frames else None,
                'balance': self.balance(), 'unrealized': self.unreal(),
                'positions': [view_pos(self.pos[i], self.m, False, self.price) for i in changed],
                'end_of_data': self.eod and self.idx >= len(self.base_c) - 1,
            }

    # -- trading ----------------------------------------------------------------------------
    def open_position(self, b):
        with self.lock:
            if self.m['status'] != 'active':
                raise ValueError('Session has ended')
            s = self.m['scale']
            ot = b.get('order_type', 'market')
            op = None if b.get('price') is None else float(b['price']) / s
            tg = [{'price': float(t['price']) / s, 'pct': t.get('pct')} for t in (b.get('targets') or [])]
            qty = None if b.get('qty') is None else float(b['qty']) * s        # masked qty = real / scale
            ra = b.get('risk_amount')
            p = E.new_position(
                side=b.get('side'), order_type=ot, market_price=self.price, order_price=op,
                stop=float(b['stop']) / s if b.get('stop') is not None else None,
                targets=tg, qty=qty, risk_pct=b.get('risk_pct'),
                risk_amount=None if ra is None else float(ra), balance=self.balance(),
                fee_pct=b.get('fee_pct', self.m['fee_pct']), slip_pct=b.get('slip_pct', self.m['slip_pct']),
                be_r=b.get('be_r'))
            p['id'] = 'p_' + uuid.uuid4().hex[:8]
            p['n'] = len(self.pos) + 1
            p['tf'] = b.get('tf') if b.get('tf') in E.TF_MIN else self.m['tf']
            p['placed_t'] = self.cursor_t
            p['meta'] = {f: b.get(f) for f in NOTE_FIELDS if b.get(f) is not None}
            evs = []
            if ot == 'market':
                evs.append(E.fill(p, p['ref_price'], self.cursor_t))
            else:
                p['log'].append({'t': self.cursor_t, 'kind': 'placed', 'price': p['order_price']})
            self.pos[p['id']] = p
            self._persist({p['id']})
            return {'position': view_pos(p, self.m, False, self.price), 'events': self._evs_out(evs),
                    'balance': self.balance()}

    def _get_pos(self, pid):
        p = self.pos.get(pid)
        if not p:
            raise KeyError(pid)
        return p

    def close_position(self, pid, pct=100.0):
        with self.lock:
            if self.m['status'] != 'active':
                raise ValueError('Session has ended')
            p = self._get_pos(pid)
            evs = E.manual_close(p, self.cursor_t, self.price, pct)
            if p['status'] == 'closed':
                self._snapshot(p)
            self._persist({pid})
            return {'position': view_pos(p, self.m, False, self.price), 'events': self._evs_out(evs),
                    'balance': self.balance()}

    def cancel_position(self, pid):
        with self.lock:
            p = self._get_pos(pid)
            evs = E.cancel(p, self.cursor_t)
            self._persist({pid})
            return {'position': view_pos(p, self.m, False, self.price), 'events': self._evs_out(evs),
                    'balance': self.balance()}

    def modify_position(self, pid, b):
        with self.lock:
            p = self._get_pos(pid)
            meta = p.setdefault('meta', {})
            for f in NOTE_FIELDS:
                if f in b:
                    meta[f] = b[f]
            live = p['status'] in ('pending', 'open')
            if live and self.m['status'] == 'active':
                s = self.m['scale']
                long_ = p['side'] == 'long'
                ref = p['entry_price'] if p['status'] == 'open' else p['ref_price']
                if 'stop' in b:
                    ns = float(b['stop']) / s
                    mp = self.price if p['status'] == 'open' else ref
                    if long_ and ns >= mp:
                        raise ValueError('Stop of a long must be below the %s' % ('current price' if p['status'] == 'open' else 'entry'))
                    if not long_ and ns <= mp:
                        raise ValueError('Stop of a short must be above the %s' % ('current price' if p['status'] == 'open' else 'entry'))
                    p['log'].append({'t': self.cursor_t, 'kind': 'stop_moved', 'price': ns, 'why': 'manual'})
                    p['stop'] = ns
                if 'targets' in b:
                    hit = [t for t in p['targets'] if t['hit_t'] is not None]
                    used = sum(t['pct'] for t in hit)
                    chk = self.price if p['status'] == 'open' else ref
                    new = E.clean_targets(p['side'], chk, [{'price': float(t['price']) / s, 'pct': t.get('pct')} for t in b['targets']])
                    if used + sum(t['pct'] for t in new) > 100.0001:
                        raise ValueError('Target percentages add up to more than 100')
                    p['targets'] = sorted(hit + new, key=lambda t: t['price'], reverse=not long_)
                    p['log'].append({'t': self.cursor_t, 'kind': 'targets_changed'})
                if 'be_r' in b:
                    p['be_r'] = float(b['be_r']) if b['be_r'] else None
            self._persist({pid})
            return {'position': view_pos(p, self.m, self.m['status'] == 'ended', self.price)}

    def end(self):
        with self.lock:
            if self.m['status'] == 'ended':
                return self.reveal()
            ids = set()
            for p in self.pos.values():
                if p['status'] == 'open':
                    E.force_close(p, self.cursor_t, self.price)
                    self._snapshot(p)
                    ids.add(p['id'])
                elif p['status'] == 'pending':
                    E.cancel(p, self.cursor_t)
                    ids.add(p['id'])
            self.m['status'] = 'ended'
            self.m['ended_ts'] = now_ms()
            self.m['end_t'] = self.cursor_t
            self._persist(None)
            export_csv()
            return self.reveal()

    def reveal(self):
        a = self.asset
        return {'id': self.m['id'], 'asset': {'id': a['id'], 'name': a['name'], 'group': a['group']},
                'start_real': _iso(self.m['start_t']), 'end_real': _iso(self.m.get('end_t', self.cursor_t)),
                'stats': E.stats(list(self.pos.values())),
                'price_scale': self.m['scale']}


def _new_meta(body, asset, start_t, rng):
    base = int(asset['base'])
    tf = str(body.get('tf', '15'))
    if not E.tf_valid(tf, base):
        raise ValueError('Timeframe %s is not available for %s (base candle %sm)' % (tf, asset['id'], base))
    mask = bool(body.get('mask_price', False))
    return {
        'id': 's_' + uuid.uuid4().hex[:8], 'asset_id': asset['id'], 'start_t': start_t, 'cursor_t': start_t,
        'tf': tf, 'shift': FAKE_ORIGIN - E.bucket_open('W', start_t),
        'scale': (10 ** rng.uniform(-0.7, 0.7)) if mask else 1.0,
        'vscale': (10 ** rng.uniform(-1.0, 1.0)) if mask else 1.0,
        'hide_asset': bool(body.get('hide_asset', False)), 'mask_price': mask,
        'equity0': float(body.get('equity', 10000)), 'fee_pct': float(body.get('fee_pct', 0.05)),
        'slip_pct': float(body.get('slip_pct', 0.0)),
        'warmup': max(50, min(int(body.get('warmup', 300)), 1000)),
        'status': 'active', 'created_ts': now_ms(), 'ended_ts': None,
    }


def _pick_start(asset, body, rng):
    feed = Feed(asset)
    first, last = feed.bounds()
    lo = first + int(body.get('min_history_days', 60)) * E.DAY
    hi = last - int(body.get('min_forward_days', 3)) * E.DAY
    if body.get('date_from'):
        lo = max(lo, int(_dt.datetime.fromisoformat(body['date_from']).replace(tzinfo=_dt.timezone.utc).timestamp() * 1000))
    if body.get('date_to'):
        hi = min(hi, int(_dt.datetime.fromisoformat(body['date_to']).replace(tzinfo=_dt.timezone.utc).timestamp() * 1000))
    if hi <= lo:     # short histories (Yahoo intraday): relax the history requirement
        lo = first + E.DAY
        if hi <= lo:
            raise DataError('Not enough history for %s' % asset['id'])
    t = rng.randint(lo, hi)
    t -= t % feed.base_ms
    s = feed.first_after(t)
    if s is None or s + 2 * E.DAY > last:
        raise DataError('No candles near the random start for %s' % asset['id'])
    return s


def create_session(body):
    rng = random.Random(body['seed']) if body.get('seed') is not None else random.SystemRandom()
    want = body.get('asset', 'random')
    if want == 'random':
        pool = [a for a in load_assets() if a['enabled']]
        if body.get('group'):
            pool = [a for a in pool if a['group'] == body['group']]
        if body.get('assets'):
            pool = [a for a in pool if a['id'] in body['assets']]
        if not pool:
            raise ValueError('No asset matches the request')
        rng.shuffle(pool)
    else:
        pool = [find_asset(want)]
    last_err = None
    for asset in pool[:4]:
        try:
            start = _pick_start(asset, body, rng)
            m = _new_meta(body, asset, start, rng)
            s = Session(m, asset)
            s._init_base()
            s.agg(m['tf'])
            with _glock:
                SESS[m['id']] = s
            s._persist()
            return s
        except DataError as e:
            last_err = e
    raise last_err or DataError('Could not create a session')


def get_session(sid):
    with _glock:
        s = SESS.get(sid)
        if s:
            return s
        c = _conn()
        r = c.execute('SELECT data FROM sessions WHERE id=?', (sid,)).fetchone()
        rows = c.execute('SELECT data FROM positions WHERE session_id=?', (sid,)).fetchall() if r else []
        c.close()
        if not r:
            raise KeyError(sid)
        m = json.loads(r[0])
        s = Session(m, find_asset(m['asset_id']))
        s._init_base()
        s.restore_cursor()
        for (d,) in rows:
            p = json.loads(d)
            s.pos[p['id']] = p
        SESS[sid] = s
        return s


# ------------------------------------------------------------------------ journal
CSV_COLS = ['session', 'n', 'asset', 'group', 'side', 'order_type', 'result', 'tf', 'placed_real', 'entry_real',
            'exit_real', 'entry_price', 'stop_initial', 'stop_final', 'targets', 'qty', 'notional', 'leverage',
            'risk_pct', 'risk_amount', 'fees', 'pnl_gross', 'pnl_net', 'r_gross', 'r_net', 'mfe_r', 'mae_r',
            'bars_held', 'be_r', 'ambiguous', 'exits', 'strategy', 'emotion', 'tags', 'mistake', 'rating',
            'entry_reason', 'note']


def _rows(where='', args=(), include_active=False):
    sql = ('SELECT p.data, s.data FROM positions p JOIN sessions s ON s.id=p.session_id WHERE 1=1 ')
    if not include_active:
        sql += "AND s.status='ended' "
    sql += where + ' ORDER BY COALESCE(p.entry_t,p.placed_t), p.id'
    c = _conn()
    rows = c.execute(sql, args).fetchall()
    c.close()
    return [(json.loads(a), json.loads(b)) for a, b in rows]


def _journal_view(p, m, detail=False):
    reveal = m['status'] == 'ended'
    asset = find_asset(m['asset_id']) if (reveal or not m['hide_asset']) else None
    v = view_pos(p, m, reveal)
    v['asset'] = asset['id'] if asset else None
    v['asset_name'] = asset['name'] if asset else None
    v['group'] = asset['group'] if asset else None
    v['revealed'] = reveal
    if detail:
        sn = p.get('snap')
        v['candles'] = None if not sn else {'tf': sn['tf'], 'c': [view_candle(c, m, reveal) for c in sn['c']]}
        v['log'] = [dict(x, t=x['t'] + m['shift']) for x in p['log']]
    return v


def export_csv():
    out = io.StringIO()
    w = csv.DictWriter(out, CSV_COLS, extrasaction='ignore')
    w.writeheader()
    for p, m in _rows("AND p.status IN ('closed','cancelled')"):
        v = _journal_view(p, m)
        v.update({'session': m['id'], 'stop_final': v['stop'], 'qty': v['qty0'],
                  'targets': ' | '.join('%s@%s%%%s' % (t['price'], t['pct'], '*' if t['hit'] else '') for t in v['targets']),
                  'exits': ' | '.join('%s %s@%s' % (e['kind'], round(e['pct'], 2), e['price']) for e in v['exits']),
                  'tags': ','.join(v['tags']) if isinstance(v.get('tags'), list) else v.get('tags')})
        w.writerow(v)
    tmp = CSV_PATH + '.tmp'
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        f.write(out.getvalue())
    os.replace(tmp, CSV_PATH)
    return out.getvalue()


# ------------------------------------------------------------------------- routes
def _err(msg, code=400):
    return jsonify({'error': str(msg)}), code


def _guard(fn):
    def w(*a, **k):
        try:
            return fn(*a, **k)
        except KeyError as e:
            return _err('Not found: %s' % e, 404)
        except (ValueError, TypeError) as e:
            return _err(e, 400)
        except DataError as e:
            return _err(e, 502)
    w.__name__ = fn.__name__
    return w


def _body():
    return request.get_json(silent=True) or {}


@bt_bp.route('/api/bt/health')
def bt_health():
    return jsonify({'ok': True, 'sessions_in_memory': len(SESS)})


@bt_bp.route('/api/bt/assets')
def bt_assets():
    return jsonify({'assets': [{k: a[k] for k in ('id', 'name', 'group', 'source', 'base', 'decimals')}
                               for a in load_assets() if a['enabled']],
                    'tfs': E.TF_ORDER})


@bt_bp.route('/api/bt/sessions', methods=['POST'])
@_guard
def bt_create():
    b = _body()
    s = create_session(b)
    return jsonify({'session': s.state(), 'candles': s.candles_out(s.m['tf'], b.get('limit', 500))})


@bt_bp.route('/api/bt/sessions', methods=['GET'])
@_guard
def bt_list():
    c = _conn()
    rows = c.execute('SELECT data FROM sessions ORDER BY created_ts DESC').fetchall()
    c.close()
    out = []
    for (d,) in rows:
        m = json.loads(d)
        reveal = m['status'] == 'ended'
        a = find_asset(m['asset_id']) if (reveal or not m['hide_asset']) else None
        ps = [p for p, _ in _rows('AND p.session_id=?', (m['id'],), include_active=True)]
        st = E.stats(ps)
        out.append({'id': m['id'], 'status': m['status'], 'created_ts': m['created_ts'], 'ended_ts': m.get('ended_ts'),
                    'asset': a['id'] if a else None, 'asset_name': a['name'] if a else None,
                    'start_real': _iso(m['start_t']) if reveal else None,
                    'positions': len(ps), 'trades': st['trades'], 'total_r': st['total_r'], 'pnl': st['total_pnl']})
    return jsonify({'sessions': out})


@bt_bp.route('/api/bt/sessions/<sid>')
@_guard
def bt_state(sid):
    return jsonify(get_session(sid).state())


@bt_bp.route('/api/bt/sessions/<sid>/chart')
@_guard
def bt_chart(sid):
    s = get_session(sid)
    tf = request.args.get('tf', s.m['tf'])
    with s.lock:
        c = s.candles_out(tf, request.args.get('limit', 500))
        s._persist(set())
    return jsonify({'tf': tf, 'candles': c, 'decimals': s.decimals(), 'cursor_t': s.cursor_t + s.m['shift']})


@bt_bp.route('/api/bt/sessions/<sid>/advance', methods=['POST'])
@_guard
def bt_advance(sid):
    b = _body()
    unit = b.get('unit', 'candle')
    if unit not in ('base', 'candle'):
        raise ValueError("unit must be 'base' or 'candle'")
    return jsonify(get_session(sid).advance(b.get('n', 1), unit, b.get('tf'), b.get('stop_on_event', True),
                                            bool(b.get('frames', False))))


@bt_bp.route('/api/bt/sessions/<sid>/positions', methods=['POST'])
@_guard
def bt_open(sid):
    return jsonify(get_session(sid).open_position(_body()))


@bt_bp.route('/api/bt/sessions/<sid>/end', methods=['POST'])
@_guard
def bt_end(sid):
    return jsonify(get_session(sid).end())


@bt_bp.route('/api/bt/sessions/<sid>', methods=['DELETE'])
@_guard
def bt_delete(sid):
    c = _conn()
    c.execute('DELETE FROM positions WHERE session_id=?', (sid,))
    c.execute('DELETE FROM sessions WHERE id=?', (sid,))
    c.commit()
    c.close()
    with _glock:
        SESS.pop(sid, None)
    export_csv()
    return jsonify({'deleted': sid})


def _pos_session(pid):
    c = _conn()
    r = c.execute('SELECT session_id FROM positions WHERE id=?', (pid,)).fetchone()
    c.close()
    if not r:
        raise KeyError(pid)
    return get_session(r[0])


def patch_notes(pid, b):
    """Journal notes of a position, straight in the DB (no data download for old sessions)."""
    c = _conn()
    r = c.execute('SELECT p.data, s.data, p.session_id FROM positions p JOIN sessions s ON s.id=p.session_id WHERE p.id=?', (pid,)).fetchone()
    c.close()
    if not r:
        raise KeyError(pid)
    p, m = json.loads(r[0]), json.loads(r[1])
    meta = p.setdefault('meta', {})
    for f in NOTE_FIELDS:
        if f in b:
            meta[f] = b[f]
    _save_pos(m['id'], m['asset_id'], p)
    return {'position': _journal_view(p, m)}


@bt_bp.route('/api/bt/positions/<pid>', methods=['PATCH'])
@_guard
def bt_patch(pid):
    b = _body()
    if all(k in NOTE_FIELDS for k in b):
        out = patch_notes(pid, b)
        export_csv()
        return jsonify(out)
    s = _pos_session(pid)
    out = s.modify_position(pid, b)
    if s.m['status'] == 'ended':
        export_csv()
    return jsonify(out)


@bt_bp.route('/api/bt/positions/<pid>/close', methods=['POST'])
@_guard
def bt_close(pid):
    return jsonify(_pos_session(pid).close_position(pid, _body().get('pct', 100)))


@bt_bp.route('/api/bt/positions/<pid>/cancel', methods=['POST'])
@_guard
def bt_cancel(pid):
    return jsonify(_pos_session(pid).cancel_position(pid))


def _filters(a):
    where, args = '', []
    if a.get('session_id'):
        where += 'AND p.session_id=? '
        args.append(a['session_id'])
    if a.get('side') in ('long', 'short'):
        where += 'AND p.side=? '
        args.append(a['side'])
    if a.get('result'):
        where += 'AND p.result=? '
        args.append(a['result'])
    if a.get('strategy'):
        where += 'AND p.strategy=? '
        args.append(a['strategy'])
    if a.get('emotion'):
        where += 'AND p.emotion=? '
        args.append(a['emotion'])
    if a.get('asset'):        # asset is only known for finished sessions
        where += "AND p.asset_id=? AND s.status='ended' "
        args.append(a['asset'])
    where += "AND p.status IN ('closed'%s) " % (",'cancelled'" if a.get('cancelled') == '1' else '')
    return where, tuple(args)


@bt_bp.route('/api/bt/journal')
@_guard
def bt_journal():
    a = request.args
    where, args = _filters(a)
    rows = _rows(where, args, include_active=a.get('include_active') == '1')
    out = [_journal_view(p, m) for p, m in rows]
    st = E.stats([p for p, _ in rows])
    return jsonify({'positions': out, 'stats': st, 'note': 'Positions of sessions that are still active show masked prices and fake dates.'})


@bt_bp.route('/api/bt/journal/<pid>')
@_guard
def bt_journal_one(pid):
    rows = _rows('AND p.id=?', (pid,), include_active=True)
    if not rows:
        raise KeyError(pid)
    return jsonify(_journal_view(rows[0][0], rows[0][1], detail=True))


@bt_bp.route('/api/bt/journal.csv')
@_guard
def bt_csv():
    return Response(export_csv(), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=manual_backtest.csv'})


@bt_bp.route('/backtest-journal')
def bt_page():
    for d in (os.path.join(HERE, 'templates'), HERE):
        if os.path.exists(os.path.join(d, 'backtest_journal.html')):
            return send_from_directory(d, 'backtest_journal.html')
    return 'backtest_journal.html not added yet', 404


init_db()
