"""bt_engine.py - manual backtest (bar replay) engine.  PURE functions, no I/O.

Concepts
--------
* BASE candles (1m for crypto, 5m for Yahoo stocks, anything for CSV) are the only
  thing the market "plays".  Every chart timeframe is built from them, so a 15m
  candle visibly forms step by step (like a live chart).
* Candle = [t, o, h, l, c, v]   (t = bucket open, UTC ms, real time).
* Buckets (same convention as market_feed.py): epoch-aligned below 1 day, UTC day,
  Monday week, 1st-of-month.
* Positions are plain dicts (JSON-serialisable) and are advanced one revealed base
  candle at a time by process_candle().

Fill conventions (conservative, documented in BACKTEST_API.md)
--------------------------------------------------------------
* Market order: fills at the last revealed close, adverse slippage.
* Limit entry: fills at min(limit, open) (long) / max(limit, open) (short), no slippage.
* Stop entry: fills at max(stop, open) (long) / min(stop, open) (short) + adverse slippage.
* Stop loss: checked FIRST inside a candle.  Gap through it -> fills at the open
  (worse price), adverse slippage.  If a target was also touched in the same candle
  the target is NOT credited and the trade is flagged `ambiguous`.
* Targets are limit orders: fill at max(target, open) (long) / min(target, open) (short).
* On the candle in which a pending order fills only the stop can fire (targets are
  ignored because the intra-candle order of events is unknown).
* Break-even automation (`be_r`): when price reaches entry +/- be_r * R0 the stop
  moves to the entry, effective from the NEXT candle.
"""
import math
import datetime as _dt

MIN = 60_000
HOUR = 60 * MIN
DAY = 24 * HOUR
WEEK = 7 * DAY
TF_MIN = {'1': 1, '5': 5, '15': 15, '60': 60, '240': 240, 'D': 1440, 'W': 10080, 'M': 43200}
TF_ORDER = ['1', '5', '15', '60', '240', 'D', 'W', 'M']
_UTC = _dt.timezone.utc
EPS = 1e-12


# --------------------------------------------------------------------------- time
def tf_ms(tf):
    return TF_MIN[tf] * MIN


def tf_valid(tf, base_min):
    return tf in TF_MIN and TF_MIN[tf] % int(base_min) == 0


def _ym(t):
    d = _dt.datetime.fromtimestamp(int(t) / 1000, _UTC)
    return d.year, d.month


def _month_open(y, m):
    return int(_dt.datetime(y, m, 1, tzinfo=_UTC).timestamp() * 1000)


def bucket_open(tf, t):
    t = int(t)
    if tf == 'M':
        y, m = _ym(t)
        return _month_open(y, m)
    if tf == 'W':
        return t - ((t + 3 * DAY) % WEEK)        # epoch is a Thursday -> Monday 00:00
    s = TF_MIN[tf] * MIN
    return t - (t % s)


def bucket_next(tf, t):
    o = bucket_open(tf, t)
    if tf == 'M':
        y, m = _ym(o)
        m += 1
        if m > 12:
            y, m = y + 1, 1
        return _month_open(y, m)
    return o + (WEEK if tf == 'W' else TF_MIN[tf] * MIN)


def bucket_back(tf, t, n):
    """Open of the bucket that lies n buckets before the bucket containing t."""
    o = bucket_open(tf, t)
    if tf == 'M':
        y, m = _ym(o)
        k = y * 12 + (m - 1) - n
        return _month_open(k // 12, k % 12 + 1)
    return o - n * (WEEK if tf == 'W' else TF_MIN[tf] * MIN)


# --------------------------------------------------------------------- aggregation
def aggregate(tf, candles):
    """Aggregate candles (any finer granularity, sorted by t) into tf buckets."""
    out, cur = [], None
    for c in candles:
        t, o, h, l, cl, v = c[0], c[1], c[2], c[3], c[4], c[5]
        b = bucket_open(tf, t)
        if cur is None or cur[0] != b:
            cur = [b, o, h, l, cl, v]
            out.append(cur)
        else:
            if h > cur[2]:
                cur[2] = h
            if l < cur[3]:
                cur[3] = l
            cur[4] = cl
            cur[5] += v
    return out


class Aggregator:
    """Completed candles + the one forming candle of a timeframe."""

    def __init__(self, tf, completed, forming=None):
        self.tf = tf
        self.done = [list(c) for c in completed]
        self.cur = list(forming) if forming else None

    def push(self, c):
        """Feed one revealed base candle.  Returns True when it opened a NEW tf candle."""
        t, o, h, l, cl, v = c[0], c[1], c[2], c[3], c[4], c[5]
        b = bucket_open(self.tf, t)
        k = self.cur
        if k is not None and k[0] == b:
            if h > k[2]:
                k[2] = h
            if l < k[3]:
                k[3] = l
            k[4] = cl
            k[5] += v
            return False
        if k is not None:
            self.done.append(k)
        self.cur = [b, o, h, l, cl, v]
        return True

    def series(self, limit=None):
        s = self.done + ([self.cur] if self.cur else [])
        return s[-limit:] if limit else s


# ---------------------------------------------------------------------- positions
def clean_targets(side, ref, targets):
    ts = list(targets or [])
    if len(ts) > 6:
        raise ValueError('At most 6 targets')
    out, tot = [], 0.0
    for tg in ts:
        try:
            price = float(tg['price'])
        except (KeyError, TypeError, ValueError):
            raise ValueError('Each target needs a numeric price')
        pct = tg.get('pct')
        if pct is None:
            if len(ts) == 1:
                pct = 100.0
            else:
                raise ValueError('Each target needs pct when there are several targets')
        pct = float(pct)
        if not (0 < pct <= 100):
            raise ValueError('Target pct must be in (0, 100]')
        if side == 'long' and price <= ref:
            raise ValueError('Long targets must be above the entry')
        if side == 'short' and price >= ref:
            raise ValueError('Short targets must be below the entry')
        tot += pct
        out.append({'price': price, 'pct': pct, 'hit_t': None, 'hit_price': None})
    if tot > 100.0001:
        raise ValueError('Target percentages add up to more than 100')
    out.sort(key=lambda x: x['price'], reverse=(side == 'short'))
    return out


def new_position(*, side, order_type, market_price, order_price=None, stop, targets=None,
                 qty=None, risk_pct=None, risk_amount=None, balance=0.0,
                 fee_pct=0.0, slip_pct=0.0, be_r=None):
    """Validate and build a position dict (status 'pending'; the caller fills market orders)."""
    if side not in ('long', 'short'):
        raise ValueError("side must be 'long' or 'short'")
    if order_type not in ('market', 'limit', 'stop'):
        raise ValueError("order_type must be market, limit or stop")
    long_ = side == 'long'
    slip = float(slip_pct) / 100.0
    market_price = float(market_price)
    if order_type == 'market':
        ref = market_price * (1 + slip) if long_ else market_price * (1 - slip)
    else:
        if order_price is None:
            raise ValueError('order_price is required for limit / stop orders')
        ref = float(order_price)
        if order_type == 'limit':
            if long_ and ref >= market_price:
                raise ValueError('A buy limit must be below the current price')
            if not long_ and ref <= market_price:
                raise ValueError('A sell limit must be above the current price')
        else:
            if long_ and ref <= market_price:
                raise ValueError('A buy stop must be above the current price')
            if not long_ and ref >= market_price:
                raise ValueError('A sell stop must be below the current price')
    if stop is None:
        raise ValueError('A stop is required')
    stop = float(stop)
    if long_ and stop >= ref:
        raise ValueError('The stop of a long must be below the entry')
    if not long_ and stop <= ref:
        raise ValueError('The stop of a short must be above the entry')
    dist = abs(ref - stop)
    if qty is not None:
        q = float(qty)
    else:
        ra = float(risk_amount) if risk_amount is not None else float(balance) * float(risk_pct if risk_pct is not None else 1.0) / 100.0
        q = ra / dist
    if not (q > 0) or math.isinf(q) or math.isnan(q):
        raise ValueError('Position size must be > 0 (check balance / risk / stop distance)')
    if be_r is not None:
        be_r = float(be_r)
        if be_r <= 0:
            raise ValueError('be_r must be > 0')
    return {
        'side': side, 'order_type': order_type, 'status': 'pending', 'result': None,
        'order_price': float(order_price) if order_price is not None else None,
        'ref_price': ref, 'entry_price': None, 'entry_t': None, 'placed_t': None, 'exit_t': None,
        'stop': stop, 'stop_initial': stop,
        'targets': clean_targets(side, ref, targets),
        'qty0': q, 'qty': 0.0, 'risk_amount': None,
        'risk_pct_plan': (float(risk_pct) if risk_pct is not None else None),
        'balance_at_entry': float(balance),
        'fee_pct': float(fee_pct), 'slip_pct': float(slip_pct), 'fee_in': 0.0,
        'exits': [], 'log': [],
        'pnl_gross': 0.0, 'fees': 0.0, 'pnl_net': 0.0, 'r_gross': 0.0, 'r_net': 0.0,
        'mfe_price': None, 'mae_price': None, 'bars_held': 0,
        'be_r': be_r, 'be_armed': False, 'be_pending': False, 'ambiguous': False,
    }


def _ev(p, kind, t, price=None, qty=None, pct=None, pnl=None, r=None, n=None, **kw):
    e = {'kind': kind, 'pos_id': p.get('id'), 't': t, 'price': price, 'qty': qty,
         'pct': pct, 'pnl': pnl, 'r': r, 'n': n}
    e.update(kw)
    return e


def fill(p, price, t):
    """pending -> open at `price` (real price).  Returns the 'filled' event."""
    p['status'] = 'open'
    p['entry_price'] = price
    p['entry_t'] = t
    p['qty'] = p['qty0']
    p['risk_amount'] = p['qty0'] * max(abs(price - p['stop_initial']), 1e-12)
    p['fee_in'] = p['qty0'] * price * p['fee_pct'] / 100.0
    p['log'].append({'t': t, 'kind': 'filled', 'price': price})
    return _ev(p, 'filled', t, price=price, qty=p['qty0'])


def _recalc(p):
    ex = p['exits']
    p['pnl_gross'] = sum(e['gross'] for e in ex)
    p['fees'] = sum(e['fee'] for e in ex)
    p['pnl_net'] = p['pnl_gross'] - p['fees']
    ra = p['risk_amount'] or 0.0
    p['r_gross'] = p['pnl_gross'] / ra if ra else 0.0
    p['r_net'] = p['pnl_net'] / ra if ra else 0.0


def _exit(p, t, price, qty, kind, evs, n=None):
    """Close `qty` units at `price`.  kind: target|stop|manual|session_end."""
    qty = min(qty, p['qty'])
    long_ = p['side'] == 'long'
    gross = (price - p['entry_price']) * qty if long_ else (p['entry_price'] - price) * qty
    fee_in = p['fee_in'] * qty / p['qty0']
    fee_out = qty * price * p['fee_pct'] / 100.0
    net = gross - fee_in - fee_out
    ra = p['risk_amount'] or 1e-12
    pct = qty / p['qty0'] * 100.0
    p['qty'] -= qty
    p['exits'].append({'t': t, 'price': price, 'qty': qty, 'pct': pct, 'kind': kind, 'n': n,
                       'gross': gross, 'fee': fee_in + fee_out, 'net': net, 'r': net / ra})
    p['log'].append({'t': t, 'kind': kind, 'price': price, 'pct': pct})
    _recalc(p)
    evs.append(_ev(p, 'target' if kind == 'target' else ('stop' if kind == 'stop' else 'partial' if p['qty'] > EPS * p['qty0'] else 'closed'),
                   t, price=price, qty=qty, pct=pct, pnl=net, r=net / ra, n=n))
    if p['qty'] <= EPS * p['qty0']:
        p['qty'] = 0.0
        p['status'] = 'closed'
        p['exit_t'] = t
        last = kind
        p['result'] = {'target': 'targeted', 'stop': 'stopped'}.get(last, 'closed')
        if last in ('target', 'stop'):
            evs.append(_ev(p, 'closed', t, price=price, pnl=p['pnl_net'], r=p['r_net'], result=p['result']))
        else:
            evs[-1]['result'] = p['result']


def _try_fill(p, c, evs):
    t, o, h, l, cl, v = c[:6]
    long_ = p['side'] == 'long'
    op = p['order_price']
    slip = p['slip_pct'] / 100.0
    if p['order_type'] == 'limit':
        if long_ and l <= op:
            px = min(op, o)
        elif (not long_) and h >= op:
            px = max(op, o)
        else:
            return False
    else:
        if long_ and h >= op:
            px = max(op, o) * (1 + slip)
        elif (not long_) and l <= op:
            px = min(op, o) * (1 - slip)
        else:
            return False
    evs.append(fill(p, px, t))
    return True


def process_candle(p, c):
    """Advance one position by ONE revealed base candle.  Returns a list of events."""
    evs = []
    if p['status'] not in ('pending', 'open'):
        return evs
    t, o, h, l, cl, v = c[:6]
    long_ = p['side'] == 'long'
    filled_now = False
    if p['status'] == 'pending':
        if not _try_fill(p, c, evs):
            return evs
        filled_now = True
    # break-even stop armed on an earlier candle becomes effective now
    if p['be_pending']:
        ns = max(p['stop'], p['entry_price']) if long_ else min(p['stop'], p['entry_price'])
        if ns != p['stop']:
            p['stop'] = ns
            p['log'].append({'t': t, 'kind': 'stop_moved', 'price': ns, 'why': 'break-even'})
        p['be_pending'] = False
    stop = p['stop']
    slip = p['slip_pct'] / 100.0
    stop_hit = (l <= stop) if long_ else (h >= stop)
    pend_t = [tg for tg in p['targets'] if tg['hit_t'] is None]
    hit_t = [] if filled_now else [tg for tg in pend_t if (h >= tg['price'] if long_ else l <= tg['price'])]
    if stop_hit:
        if hit_t or (filled_now and p['order_type'] == 'stop'):
            p['ambiguous'] = True
        px = min(stop, o) if long_ else max(stop, o)
        px = px * (1 - slip) if long_ else px * (1 + slip)
        _exit(p, t, px, p['qty'], 'stop', evs)
        return evs
    for i, tg in enumerate(p['targets']):
        if tg['hit_t'] is not None or not any(tg is x for x in hit_t):
            continue
        px = max(tg['price'], o) if long_ else min(tg['price'], o)
        tg['hit_t'], tg['hit_price'] = t, px
        _exit(p, t, px, p['qty0'] * tg['pct'] / 100.0, 'target', evs, n=i + 1)
        if p['status'] == 'closed':
            return evs
    if not filled_now:
        p['bars_held'] += 1
        if long_:
            p['mfe_price'] = h if p['mfe_price'] is None else max(p['mfe_price'], h)
            p['mae_price'] = l if p['mae_price'] is None else min(p['mae_price'], l)
        else:
            p['mfe_price'] = l if p['mfe_price'] is None else min(p['mfe_price'], l)
            p['mae_price'] = h if p['mae_price'] is None else max(p['mae_price'], h)
        if p['be_r'] and not p['be_armed']:
            r0 = abs(p['entry_price'] - p['stop_initial'])
            reach = (h >= p['entry_price'] + p['be_r'] * r0) if long_ else (l <= p['entry_price'] - p['be_r'] * r0)
            if reach:
                p['be_armed'] = p['be_pending'] = True
                p['log'].append({'t': t, 'kind': 'be_armed'})
                evs.append(_ev(p, 'be_armed', t, price=p['entry_price']))
    return evs


def manual_close(p, t, price, pct=100.0):
    """Market-close pct (0-100] of the ORIGINAL size (at most what is left)."""
    if p['status'] != 'open':
        raise ValueError('Only an open position can be closed')
    pct = float(pct)
    if not (0 < pct <= 100):
        raise ValueError('pct must be in (0, 100]')
    slip = p['slip_pct'] / 100.0
    px = price * (1 - slip) if p['side'] == 'long' else price * (1 + slip)
    qty = p['qty'] if pct >= 100 else min(p['qty'], p['qty0'] * pct / 100.0)
    evs = []
    _exit(p, t, px, qty, 'manual', evs)
    return evs


def force_close(p, t, price):
    """Session end: close what is left at the last price (no slippage, still fees)."""
    evs = []
    if p['status'] == 'open':
        q = p['slip_pct']
        p['slip_pct'] = 0.0
        try:
            _exit(p, t, price, p['qty'], 'session_end', evs)
        finally:
            p['slip_pct'] = q
        p['result'] = 'closed'
    return evs


def cancel(p, t):
    if p['status'] != 'pending':
        raise ValueError('Only a pending order can be cancelled')
    p['status'] = 'cancelled'
    p['result'] = 'cancelled'
    p['exit_t'] = t
    p['log'].append({'t': t, 'kind': 'cancelled'})
    return [_ev(p, 'cancelled', t)]


def unrealized(p, price):
    if p['status'] != 'open':
        return 0.0
    d = (price - p['entry_price']) if p['side'] == 'long' else (p['entry_price'] - price)
    return d * p['qty']


def excursion_r(p):
    """(mfe_r, mae_r) in units of R0 (>= 0 each)."""
    if p['entry_price'] is None or p['mfe_price'] is None:
        return 0.0, 0.0
    r0 = abs(p['entry_price'] - p['stop_initial']) or 1e-12
    if p['side'] == 'long':
        return max(0.0, (p['mfe_price'] - p['entry_price']) / r0), max(0.0, (p['entry_price'] - p['mae_price']) / r0)
    return max(0.0, (p['entry_price'] - p['mfe_price']) / r0), max(0.0, (p['mae_price'] - p['entry_price']) / r0)


# ------------------------------------------------------------------------- stats
def wilson(w, n, z=1.96):
    if n <= 0:
        return None, None
    ph = w / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    m = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - m), min(1.0, c + m)


def stats(positions):
    cl = [p for p in positions if p.get('status') == 'closed']
    cl.sort(key=lambda p: p.get('exit_t') or 0)
    n = len(cl)
    z = {'trades': 0, 'wins': 0, 'losses': 0, 'breakeven': 0, 'win_rate': None, 'win_rate_ci95': None,
         'expectancy_r': None, 'total_r': 0.0, 'avg_win_r': None, 'avg_loss_r': None, 'payoff': None,
         'profit_factor': None, 'total_pnl': 0.0, 'total_fees': 0.0, 'max_drawdown_r': 0.0,
         'longest_losing_streak': 0, 'avg_bars_held': None, 'avg_mfe_r': None, 'avg_mae_r': None,
         'small_sample': True}
    if not n:
        return z
    rs = [p['r_net'] for p in cl]
    wins = [r for r in rs if r > 1e-9]
    losses = [r for r in rs if r < -1e-9]
    z['trades'] = n
    z['wins'], z['losses'], z['breakeven'] = len(wins), len(losses), n - len(wins) - len(losses)
    z['win_rate'] = len(wins) / n
    z['win_rate_ci95'] = list(wilson(len(wins), n))
    z['total_r'] = sum(rs)
    z['expectancy_r'] = z['total_r'] / n
    z['avg_win_r'] = (sum(wins) / len(wins)) if wins else None
    z['avg_loss_r'] = (sum(losses) / len(losses)) if losses else None
    if wins and losses:
        z['payoff'] = z['avg_win_r'] / abs(z['avg_loss_r'])
    gp = sum(p['pnl_net'] for p in cl if p['pnl_net'] > 0)
    gl = -sum(p['pnl_net'] for p in cl if p['pnl_net'] < 0)
    z['profit_factor'] = (gp / gl) if gl > 0 else None
    z['total_pnl'] = sum(p['pnl_net'] for p in cl)
    z['total_fees'] = sum(p['fees'] for p in cl)
    cum = peak = dd = 0.0
    streak = best = 0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
        streak = streak + 1 if r < -1e-9 else 0
        best = max(best, streak)
    z['max_drawdown_r'], z['longest_losing_streak'] = dd, best
    z['avg_bars_held'] = sum(p['bars_held'] for p in cl) / n
    ex = [excursion_r(p) for p in cl]
    z['avg_mfe_r'] = sum(e[0] for e in ex) / n
    z['avg_mae_r'] = sum(e[1] for e in ex) / n
    z['small_sample'] = n < 30
    return z
