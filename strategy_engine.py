"""
Pure strategy logic (no network, no database) - everything here is unit-testable.

Hierarchy used by the whole project:   strategies > strategy > setups > (offline test | edit | backtest | diagnose)

AASC (Arshia Azizpour Setup Candle) - implemented from the author's specification (کندل_AACS.txt, Phase 1 + 2):
  geometry     bullish: D >= k*B and D > U      bearish: U >= k*B and U > D        (k = 1.5, body colour irrelevant)
  SMA7 slope   bullish: sma7 > previous sma7    bearish: sma7 < previous sma7      (neutral rejects)
  SMA7 band    bullish: L - R/10 < sma7 <= min(O,C)      bearish: max(O,C) <= sma7 < H + R/10   (strict / inclusive kept)
  states       POTENTIAL (forming candle, early warning) -> CONFIRMED (closed candle) or INVALIDATED
  variants     SINGLE (one qualifying candle) / TWIN (two consecutive qualifying candles, same direction; the NEWER one is the reference)
  entry        stop order at the setup candle's extreme: bullish H, bearish L (+ optional buffer); expires after N candles
  stop         CANDLE_EXTREME (owner's current rule): bullish stop = L, bearish stop = H of the setup candle.
               The older spec AASC_RANGE_STOP (bullish L - R, bearish H + R) is still selectable but is NOT the default.
  management   at +1R move the stop to the entry price (initial R is kept)
  exits        R_LADDER (40% @2R, 30% @4R, 20% @7R, rest at the horizon) or SMA7_TOUCH (partial at SMA7 touch)  - separate profiles
  costs        fees + slippage are explicit parameters; every number is reported net and gross.
Nothing the spec leaves open is hard-coded as a rule: it is a parameter (None = disabled) - see DEFAULT params below.

Simulation conventions (OHLC data cannot show the order of events inside a candle, so the CONSERVATIVE order is used):
  * entry candle: if the stop level is also inside the candle's range the position is stopped;
  * inside any candle: stop first, then targets, then the +1R break-even move (which only applies from the NEXT candle);
  * stop orders fill at the worse of stop / open (+ slippage); target orders fill at their price;
  * SMA7_TOUCH uses the SMA7 known at the START of the candle (no look-ahead).
"""
import copy
import math

SPEC_VERSION = 3          # detections stored with an older version were produced by older rules (v3: initial stop = candle Low/High) and are hidden
TIMEFRAMES = {1: "1m", 3: "3m", 5: "5m", 15: "15m", 30: "30m", 60: "1h", 120: "2h", 240: "4h", 1440: "1d"}
DIRECTIONS = ("bullish", "bearish")
PROFILES = ("R_LADDER", "SMA7_TOUCH")
STOP_MODELS = ("CANDLE_EXTREME", "AASC_RANGE_STOP")      # CANDLE_EXTREME = the owner's current rule; AASC_RANGE_STOP = the older spec (kept selectable)
FINAL = ("stop", "breakeven_stop", "timeout", "target")

DEFAULT_AASC = {
    "timeframes": [15, 30, 60, 120, 240, 1440],
    "sma_period": 7,
    "directions": {"bullish": True, "bearish": True},
    "geometry": {
        "dominant_body_ratio": 1.5,       # D >= k*B (bullish) / U >= k*B (bearish)
        "max_minor_wick_ratio": None,     # minor wick <= x * dominant wick   (None = disabled, author has not chosen a value)
        "min_range_pct": None,            # candle range >= x % of price       (None = disabled)
        "min_body_to_range": None,        # body >= x * range                  (None = disabled)
        "tick_eps": 0.0,                  # price tolerance for the inclusive comparisons
    },
    "sma": {"slope": True, "position": True, "band_range_frac": 0.1},      # 0.1 = the "R/10" of the spec
    "entry": {"trigger_buffer_pct": 0.0, "expiry_bars": 3},                # expiry: ASSUMPTION (spec silent) - editable
    "stop": {"model": "CANDLE_EXTREME", "range_mult": 1.0},                # CANDLE_EXTREME: bullish stop = L, bearish = H. range_mult only applies to AASC_RANGE_STOP
    "management": {"breakeven_at_r": 1.0},                                 # None = never move the stop
    "exit": {"profile": "R_LADDER", "horizon": 100, "ladder": [[2, 40], [4, 30], [7, 20]],
             "sma_touch": {"fraction_pct": 50, "min_advance_r": 1.0}},
    "costs": {"fee_in_pct": 0.06, "fee_out_pct": 0.06, "slippage_pct": 0.02},   # slippage: placeholder to calibrate
    "potential": {"enabled": True, "notify": True},
    "log": {"every_signals": 100},                                         # analysis log for AI discussion every N confirmed offline signals (0 = off)
}

STRATEGIES = [
    {
        "id": "aasc",
        "name": "AASC (Arshia Azizpour Setup Candle)",
        "description": "Pin-bar-like candle (dominant wick) whose SMA7 slope and position agree with the direction.",
        "status": "active",
        "setups": [{
            "id": "aasc_setup1", "name": "AASC-setup1", "short": "AASC1", "kind": "aasc_candle",
            "description": "Geometry (dominant wick >= 1.5 x body) + SMA7 slope + SMA7 band, single and twin variants, "
                           "potential and confirmed states. Second-wave confirmation is NOT required.",
            "params": DEFAULT_AASC,
        }],
    },
    {"id": "zones", "name": "Consolidation / accumulation zones", "description": "Planned - no setups yet.",
     "status": "planned", "setups": []},
] + [
    # Owner's own strategies: no automatic detection (yet) - they exist so that positions can be forward-tested
    # (journal mode='forward', fwd_strategy=<id>) and reviewed under Strategies > <name> > Forward test.
    {"id": sid, "name": name, "description": desc, "status": "forward", "setups": []}
    for sid, name, desc in (
        ("g_tcp", "G-TCP", "Forward test only (manual positions)."),
        ("g_aligator", "G-Aligator", "Forward test only (manual positions)."),
        ("g_arzineh", "G-Arzineh", "Forward test only (manual positions)."),
        ("g_me", "G-Me", "Forward test only. Also receives the positions created from chart analysis signals."),
        ("g_saman", "G-Saman", "Forward test only (manual positions)."),
        ("g_mra", "G-MRA", "Forward test only (manual positions)."),
    )
]

# Strategies that can be selected when opening a position as a forward test (order = order in the dropdown).
FORWARD_IDS = ["aasc", "g_tcp", "g_aligator", "g_arzineh", "g_me", "g_saman", "g_mra"]


def all_setups():
    return {s["id"]: {**s, "strategy": st["id"]} for st in STRATEGIES for s in st["setups"]}


def default_params(setup_id):
    return copy.deepcopy(all_setups()[setup_id]["params"])


# ----------------------------------------------------------------- indicators

def sma_at(candles, i, p):
    """SMA of closes ending at candle i (None if not enough candles). Direct sum -> exact boundary behaviour."""
    if i < p - 1 or i >= len(candles):
        return None
    return sum(c["c"] for c in candles[i - p + 1:i + 1]) / p


def sma_series(candles, p):
    return [sma_at(candles, i, p) for i in range(len(candles))]


# ------------------------------------------------------------------- geometry

def metrics(k):
    o, h, l, c = k["o"], k["h"], k["l"], k["c"]
    lo, hi = min(o, c), max(o, c)
    return {"O": o, "H": h, "L": l, "C": c, "B": hi - lo, "U": h - hi, "D": lo - l, "R": h - l,
            "body_low": lo, "body_high": hi}


def _chk(rule, ok, lhs=None, rhs=None):
    return {"rule": rule, "ok": bool(ok), "lhs": lhs, "rhs": rhs}


def geometry_checks(m, direction, g):
    bull = direction == "bullish"
    dom, minor = ("D", "U") if bull else ("U", "D")
    B, R, e, k = m["B"], m["R"], g["tick_eps"], g["dominant_body_ratio"]
    ch = [_chk("range > 0", R > 0, R, 0),
          _chk(f"{dom} >= {k:g} x B", m[dom] >= k * B - e, m[dom], k * B),
          _chk(f"{dom} > {minor}", m[dom] > m[minor], m[dom], m[minor])]
    if g["max_minor_wick_ratio"] is not None:
        x = g["max_minor_wick_ratio"]
        ch.append(_chk(f"{minor} <= {x:g} x {dom}", m[minor] <= x * m[dom], m[minor], x * m[dom]))
    if g["min_range_pct"] is not None:
        mid = (m["H"] + m["L"]) / 2
        pct = m["R"] / mid * 100 if mid else 0
        ch.append(_chk(f"range >= {g['min_range_pct']:g}% of price", pct >= g["min_range_pct"], pct, g["min_range_pct"]))
    if g["min_body_to_range"] is not None:
        r = m["B"] / m["R"] if m["R"] > 0 else 0
        ch.append(_chk(f"B >= {g['min_body_to_range']:g} x range", r >= g["min_body_to_range"], r, g["min_body_to_range"]))
    return ch


def sma_checks(m, direction, now, prev, s, eps=0.0):
    if now is None or prev is None:
        return [_chk("SMA available (needs period + 1 candles)", False)]
    bull = direction == "bullish"
    ch = []
    if s["slope"]:
        ch.append(_chk("SMA7 rising (sma7 > previous sma7)" if bull else "SMA7 falling (sma7 < previous sma7)",
                       now > prev if bull else now < prev, now, prev))
    if s["position"]:
        w = m["R"] * s["band_range_frac"]
        if bull:
            ch.append(_chk("SMA7 > L - R x frac", now > m["L"] - w, now, m["L"] - w))
            ch.append(_chk("SMA7 <= min(O,C)", now <= m["body_low"] + eps, now, m["body_low"]))
        else:
            ch.append(_chk("SMA7 >= max(O,C)", now >= m["body_high"] - eps, now, m["body_high"]))
            ch.append(_chk("SMA7 < H + R x frac", now < m["H"] + w, now, m["H"] + w))
    return ch


def evaluate(params, candles, i):
    """Full, explained evaluation of candles[i] (closed or provisional). None if the SMA cannot exist yet."""
    p = params["sma_period"]
    if i < 0 or i >= len(candles):
        return None
    m = metrics(candles[i])
    now, prev = sma_at(candles, i, p), sma_at(candles, i - 1, p)
    slope = "n/a" if now is None or prev is None else "bullish" if now > prev else "bearish" if now < prev else "neutral"
    out = {"metrics": m, "sma": {"now": now, "prev": prev, "slope": slope}}
    for d in DIRECTIONS:
        geo, sm = geometry_checks(m, d, params["geometry"]), sma_checks(m, d, now, prev, params["sma"], params["geometry"]["tick_eps"])
        enabled = params["directions"][d]
        out[d] = {"enabled": enabled, "geometry_ok": all(c["ok"] for c in geo), "sma_ok": all(c["ok"] for c in sm),
                  "geometry": geo, "sma_checks": sm,
                  "ok": enabled and all(c["ok"] for c in geo) and all(c["ok"] for c in sm),
                  "failed": [c["rule"] for c in geo + sm if not c["ok"]] + ([] if enabled else ["direction disabled"])}
    return out


def levels(params, k, direction):
    """Entry trigger and initial stop of a setup candle k (kept separate from the fill price, see spec section 9)."""
    m, buf, st = metrics(k), params["entry"]["trigger_buffer_pct"] / 100, params["stop"]
    legacy = st["model"] == "AASC_RANGE_STOP"
    if direction == "bullish":
        return k["h"] * (1 + buf), (m["L"] - st["range_mult"] * m["R"]) if legacy else m["L"]
    return k["l"] * (1 - buf), (m["H"] + st["range_mult"] * m["R"]) if legacy else m["H"]


def detect(params, candles, i, status="confirmed"):
    """Signal for candles[i] or None. status: 'confirmed' (closed candle) / 'potential' (forming candle)."""
    ev = evaluate(params, candles, i)
    if ev is None:
        return None
    for d in DIRECTIONS:
        if not ev[d]["ok"]:
            continue
        prev = evaluate(params, candles, i - 1) if i >= 1 else None
        twin = bool(prev and prev[d]["ok"])
        trig, stop = levels(params, candles[i], d)
        m = ev["metrics"]
        dom, minor = ("D", "U") if d == "bullish" else ("U", "D")
        return {"t": candles[i]["t"], "direction": d, "status": status, "variant": "twin" if twin else "single",
                "trigger": trig, "stop": stop, "risk_nominal": abs(trig - stop),
                "sma": ev["sma"]["now"], "sma_prev": ev["sma"]["prev"],
                "candle": {"o": candles[i]["o"], "h": candles[i]["h"], "l": candles[i]["l"], "c": candles[i]["c"]},
                "metrics": {"B": m["B"], "U": m["U"], "D": m["D"], "R": m["R"],
                            "dominant_body_ratio": (m[dom] / m["B"]) if m["B"] > 0 else None,
                            "minor_dominant_ratio": (m[minor] / m[dom]) if m[dom] > 0 else None}}
    return None


def diagnose(params, candles, forming_last=False):
    """One explained row per candle (newest last) - answers 'why did / didn't this candle qualify'."""
    rows = []
    for i in range(len(candles)):
        ev = evaluate(params, candles, i)
        if ev is None:
            continue
        m = ev["metrics"]
        row = {"t": candles[i]["t"], "o": m["O"], "h": m["H"], "l": m["L"], "c": m["C"], "B": m["B"], "U": m["U"],
               "D": m["D"], "R": m["R"], "sma": ev["sma"]["now"], "sma_prev": ev["sma"]["prev"], "slope": ev["sma"]["slope"],
               "forming": forming_last and i == len(candles) - 1}
        for d in DIRECTIONS:
            e = ev[d]
            dom = m["D"] if d == "bullish" else m["U"]
            minor = m["U"] if d == "bullish" else m["D"]
            w = m["R"] * params["sma"]["band_range_frac"]
            row[d] = {"geometry_ok": e["geometry_ok"], "sma_ok": e["sma_ok"], "ok": e["ok"], "failed": e["failed"],
                      "dom_body_ratio": dom / m["B"] if m["B"] > 0 else None,
                      "minor_dom_ratio": minor / dom if dom > 0 else None,
                      "band": [m["L"] - w, m["body_low"]] if d == "bullish" else [m["body_high"], m["H"] + w]}
        sig = detect(params, candles, i, "potential" if row["forming"] else "confirmed")
        row["status"] = "rejected" if not sig else ("potential" if row["forming"] else "confirmed")
        row["variant"] = sig["variant"] if sig else None
        row["direction"] = sig["direction"] if sig else None
        rows.append(row)
    return rows


# ----------------------------------------------------------- trade simulation

def simulate(params, sig, candles, i, profile=None):
    """Trade of the signal on candles[i] (the setup candle) using ONLY the closed candles after it.
    Returns the result AND a complete ledger (events, stop history, targets, per-exit R and costs) so that every number
    can be audited and drawn on a chart.

    Definitions (all explicit):
      * initial stop = sig["stop"] (fixed when the signal was detected); R0 = |fill - initial stop| in PRICE units;
      * MFE / MAE / targets / every R of every part use that same R0 (fill = trigger +- gap/slippage, NOT the trigger);
      * every percentage (ladder %, SMA7-touch %) is a percentage of the INITIAL position;
      * each exit part has its own gross R, fee R and net R; entry fee is shared by the parts in proportion to their size;
      * slippage is applied once, to the entry fill and to stop-market exits (limit targets / timeouts have none);
        fees are charged once per side on the filled notional and are not mixed into the slippage.
    Ordering policy inside one candle (OHLC cannot reveal it): stop first, then targets, then the break-even move, which
    only protects from the NEXT candle. Candles where this choice matters are flagged `ambiguous` in the ledger."""
    ex, cs, mg = params["exit"], params["costs"], params["management"]
    prof = profile or ex["profile"]
    slip, bull = cs["slippage_pct"] / 100, sig["direction"] == "bullish"
    d = 1 if bull else -1
    trig, sl0 = sig["trigger"], sig["stop"]
    fut = candles[i + 1:]
    expiry = params["entry"]["expiry_bars"]
    policy = "stop_first; targets; break-even effective from the next candle"
    base = {"result": None, "r": None, "gross_r": None, "fee_r": None, "fill": None, "entered_t": None, "exit_t": None,
            "exit_price": None, "bars": None, "mfe_r": None, "mae_r": None, "be_moved": False, "exits": [], "risk": None,
            "events": [{"type": "signal", "t": sig["t"], "price": None}], "stop_history": [], "targets": [], "policy": policy,
            "trigger": trig, "initial_stop": sl0, "profile": prof}

    ei = fill = None
    for n, k in enumerate(fut[:expiry]):
        if (k["h"] >= trig) if bull else (k["l"] <= trig):
            px = max(trig, k["o"]) if bull else min(trig, k["o"])      # a gap through the trigger fills at the open
            fill, ei = px * (1 + slip * d), n
            gap_px = px
            break
    if fill is None:
        done = len(fut) >= expiry
        return {**base, "result": "no_entry" if done else "pending",
                "events": base["events"] + ([{"type": "expired", "t": fut[expiry - 1]["t"], "price": trig}] if done else [])}
    R0 = abs(fill - sl0)
    if R0 <= 0:
        return {**base, "result": "no_entry"}
    kt = fut[ei]
    base.update(fill=fill, entered_t=kt["t"], risk=R0)
    events = base["events"] + [{"type": "trigger", "t": kt["t"], "price": trig},
                               {"type": "fill", "t": kt["t"], "price": fill, "trigger": trig, "gap": gap_px != trig, "slippage": fill - gap_px}]
    stop_hist = [{"t": kt["t"], "price": sl0, "kind": "initial"}]
    lad = [(m_, p_ / 100.0) for m_, p_ in ex["ladder"]] if prof == "R_LADDER" else []
    targets = [{"r": m_, "price": fill + d * m_ * R0, "fraction": fr, "hit_t": None} for m_, fr in lad]
    touch = ex["sma_touch"]

    rem, gross, exits, be, cur_sl, mfe, mae, best_adv = 1.0, 0.0, [], False, sl0, 0.0, 0.0, 0.0
    hi_px, lo_px = fill, fill
    touched = False
    final, last = None, None
    ladder = list(lad)

    def close(frac, px, why, k, level=None, ambiguous=False, kind="exit"):
        nonlocal rem, gross, last
        frac = min(frac, rem)
        part = frac * d * (px - fill) / R0
        fee_part = (frac * cs["fee_in_pct"] / 100 * fill + frac * cs["fee_out_pct"] / 100 * px) / R0
        gross += part
        rem -= frac
        ex_ = {"t": k["t"], "price": px, "level": level if level is not None else px, "fraction": frac, "why": why,
               "r_part": round(part, 4), "fee_r_part": round(fee_part, 4), "net_r_part": round(part - fee_part, 4),
               "pnl_price": round(frac * d * (px - fill), 8), "ambiguous": ambiguous}
        exits.append(ex_)
        events.append({"type": kind, **ex_})
        last = (k["t"], px)

    for n in range(ei, len(fut)):
        k, idx = fut[n], i + 1 + n
        hi_px, lo_px = max(hi_px, k["h"]), min(lo_px, k["l"])
        adv = (k["h"] - fill) / R0 if bull else (fill - k["l"]) / R0
        dd = (fill - k["l"]) / R0 if bull else (k["h"] - fill) / R0
        mfe, mae = max(mfe, adv), max(mae, dd)
        if (k["l"] <= cur_sl) if bull else (k["h"] >= cur_sl):                       # 1) stop
            px = (min(cur_sl, k["o"]) if bull else max(cur_sl, k["o"])) * (1 - slip * d)
            amb = any((k["h"] >= t_["price"]) if bull else (k["l"] <= t_["price"]) for t_ in targets if t_["hit_t"] is None)
            kind = "stop" if not be else "breakeven_stop"
            close(rem, px, kind, k, level=cur_sl, ambiguous=amb, kind=kind)
            final = kind
            break
        for lv in list(ladder):                                                      # 2) targets (limit orders)
            price = fill + d * lv[0] * R0
            if (k["h"] >= price) if bull else (k["l"] <= price):
                close(lv[1], price, f"target_{lv[0]:g}R", k, level=price, kind="target")
                for t_ in targets:
                    if t_["r"] == lv[0] and t_["hit_t"] is None:
                        t_["hit_t"] = k["t"]
                ladder.remove(lv)
        if prof == "SMA7_TOUCH" and not touched and best_adv >= touch["min_advance_r"]:
            lvl = sma_at(candles, idx - 1, params["sma_period"])                     # SMA7 known at the candle's start
            if lvl is not None and ((k["l"] <= lvl) if bull else (k["h"] >= lvl)):
                px = (min(lvl, k["o"]) if bull else max(lvl, k["o"])) * (1 - slip * d)
                close(touch["fraction_pct"] / 100.0, px, "sma7_touch", k, level=lvl, kind="sma7_touch")
                touched = True
        if mg["breakeven_at_r"] is not None and not be and adv >= mg["breakeven_at_r"]:   # 3) +1R -> stop to entry
            be, cur_sl = True, fill
            nxt = fut[n + 1]["t"] if n + 1 < len(fut) else None
            events.append({"type": "breakeven_armed", "t": k["t"], "effective_t": nxt, "price": fill,
                           "ambiguous": (k["l"] <= fill) if bull else (k["h"] >= fill)})
            stop_hist.append({"t": nxt if nxt is not None else k["t"], "armed_t": k["t"], "price": fill, "kind": "breakeven"})
        best_adv = max(best_adv, adv)
        if rem <= 1e-9:
            final = "target"
            break
        if n - ei + 1 >= ex["horizon"]:
            close(rem, k["c"], "timeout", k, level=k["c"], kind="timeout")
            final = "timeout"
            break
    held = (len(fut) - ei) if final is None else (n - ei + 1)
    fee_r = sum(x["fee_r_part"] for x in exits) + (rem * cs["fee_in_pct"] / 100 * fill / R0 if rem > 1e-12 else 0.0)
    out = {**base, "be_moved": be, "exits": exits, "mfe_r": round(mfe, 4), "mae_r": round(mae, 4), "bars": held,
           "fee_r": round(fee_r, 4), "gross_r": round(gross, 4), "events": events, "stop_history": stop_hist, "targets": targets,
           "mfe_price": hi_px if bull else lo_px, "mae_price": lo_px if bull else hi_px, "risk_pct": round(R0 / fill * 100, 4)}
    if final is None:
        return {**out, "result": "open", "exit_t": last[0] if last else None, "exit_price": last[1] if last else None}
    return {**out, "result": final, "r": round(gross - fee_r, 4), "exit_t": last[0], "exit_price": last[1]}


def scan(params, candles, profile=None):
    """Backtest: every confirmed signal over closed candles, each with its simulated trade."""
    out = []
    for i in range(params["sma_period"], len(candles)):
        sig = detect(params, candles, i)
        if sig:
            sig.update(simulate(params, sig, candles, i, profile))
            out.append(sig)
    return out


# ---------------------------------------------------------------------- stats

def wilson(wins, n, z=1.96):
    if n == 0:
        return None
    p = wins / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, centre - half) * 100, 1), round(min(1.0, centre + half) * 100, 1)]


def _group(rows):
    done = sorted([r for r in rows if r.get("result") in FINAL and r.get("r") is not None], key=lambda r: r.get("entered_t") or r["t"])
    rs = [r["r"] for r in done]
    wins, losses = [x for x in rs if x > 0], [x for x in rs if x <= 0]
    eq, peak, dd, cum, streak, longest = [], 0.0, 0.0, 0.0, 0, 0
    for x in rs:
        cum += x
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
        eq.append(round(cum, 3))
        streak = streak + 1 if x <= 0 else 0
        longest = max(longest, streak)
    n = len(done)
    wr = len(wins) / n if n else None
    payoff = (sum(wins) / len(wins)) / abs(sum(losses) / len(losses)) if wins and losses and sum(losses) != 0 else None
    return {"signals": len(rows), "trades": n, "wins": len(wins), "losses": len(losses),
            "no_entry": sum(1 for r in rows if r.get("result") == "no_entry"),
            "open": sum(1 for r in rows if r.get("result") in ("open", "pending")),
            "win_rate": round(wr * 100, 1) if wr is not None else None, "win_rate_ci95": wilson(len(wins), n),
            "avg_r": round(sum(rs) / n, 3) if n else None,                       # net expectancy per trade (R)
            "total_r": round(sum(rs), 3), "payoff_ratio": round(payoff, 3) if payoff else None,
            "profit_factor": round(sum(wins) / abs(sum(losses)), 3) if wins and losses and sum(losses) != 0 else None,
            "success_score": round(wr * payoff, 3) if wr is not None and payoff else None,   # author's win_rate x reward_to_risk
            "max_drawdown_r": round(dd, 3), "longest_losing_streak": longest,
            "avg_hold_bars": round(sum(r["bars"] or 0 for r in done) / n, 1) if n else None,
            "avg_mfe_r": round(sum(r["mfe_r"] or 0 for r in done) / n, 3) if n else None,
            "avg_mae_r": round(sum(r["mae_r"] or 0 for r in done) / n, 3) if n else None,
            "avg_fee_r": round(sum(r["fee_r"] or 0 for r in done) / n, 3) if n else None,
            "small_sample": n < 30, "equity": eq}


def stats(rows):
    out = _group(rows)
    lite = lambda sub: {k: v for k, v in _group(sub).items() if k != "equity"}
    out["by_direction"] = {d: lite([r for r in rows if r["direction"] == d]) for d in DIRECTIONS}
    out["by_variant"] = {"single_only": lite([r for r in rows if r.get("variant") == "single"]),
                         "twin": lite([r for r in rows if r.get("variant") == "twin"])}
    out["by_tf"] = {str(t): lite([r for r in rows if r.get("tf") == t]) for t in sorted({r.get("tf") for r in rows if r.get("tf")})}
    out["by_symbol"] = {s: lite([r for r in rows if r.get("symbol") == s]) for s in sorted({r.get("symbol") for r in rows if r.get("symbol")})}
    return out


# ----------------------------------------------------------------- validation

def _num(v, name, lo, hi):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if math.isnan(x) or not lo <= x <= hi:
        raise ValueError(f"{name} must be between {lo:g} and {hi:g}")
    return x


def _opt(v, name, lo, hi):
    return None if v is None or v == "" else _num(v, name, lo, hi)


def validate_params(p):
    """Validate + normalise edited params (missing keys fall back to the defaults). Raises ValueError."""
    if not isinstance(p, dict):
        raise ValueError("params must be an object")
    D = DEFAULT_AASC
    g = lambda sec: {**D[sec], **(p.get(sec) or {})}
    tfs = sorted({int(t) for t in p.get("timeframes", D["timeframes"])})
    if not tfs or any(t not in TIMEFRAMES for t in tfs):
        raise ValueError("timeframes must be a non-empty list of: " + ", ".join(map(str, TIMEFRAMES)))
    dirs = {**D["directions"], **(p.get("directions") or {})}
    if not (dirs["bullish"] or dirs["bearish"]):
        raise ValueError("enable at least one direction")
    ge, sm, en, st, mg, ex, co, po, lg = g("geometry"), g("sma"), g("entry"), g("stop"), g("management"), g("exit"), g("costs"), g("potential"), g("log")
    out = {
        "timeframes": tfs, "sma_period": int(_num(p.get("sma_period", 7), "SMA period", 2, 200)),
        "directions": {"bullish": bool(dirs["bullish"]), "bearish": bool(dirs["bearish"])},
        "geometry": {"dominant_body_ratio": _num(ge["dominant_body_ratio"], "dominant wick / body ratio", 0, 100),
                     "max_minor_wick_ratio": _opt(ge["max_minor_wick_ratio"], "max minor wick ratio", 0, 100),
                     "min_range_pct": _opt(ge["min_range_pct"], "min range %", 0, 100),
                     "min_body_to_range": _opt(ge["min_body_to_range"], "min body / range", 0, 1),
                     "tick_eps": _num(ge["tick_eps"], "tick tolerance", 0, 1e9)},
        "sma": {"slope": bool(sm["slope"]), "position": bool(sm["position"]),
                "band_range_frac": _num(sm["band_range_frac"], "SMA band (fraction of range)", 0, 5)},
        "entry": {"trigger_buffer_pct": _num(en["trigger_buffer_pct"], "trigger buffer %", 0, 10),
                  "expiry_bars": int(_num(en["expiry_bars"], "entry expiry candles", 1, 100))},
        "stop": {"model": st["model"], "range_mult": _num(st["range_mult"], "stop range multiple", 0.1, 10)},
        "management": {"breakeven_at_r": _opt(mg["breakeven_at_r"], "break-even at R", 0.1, 50)},
        "costs": {"fee_in_pct": _num(co["fee_in_pct"], "entry fee %", 0, 5), "fee_out_pct": _num(co["fee_out_pct"], "exit fee %", 0, 5),
                  "slippage_pct": _num(co["slippage_pct"], "slippage %", 0, 5)},
        "potential": {"enabled": bool(po["enabled"]), "notify": bool(po["notify"])},
        "log": {"every_signals": int(_num(lg["every_signals"], "log every N signals", 0, 100000))},
    }
    if out["stop"]["model"] not in STOP_MODELS:
        raise ValueError("stop model must be one of: " + ", ".join(STOP_MODELS))
    if ex["profile"] not in PROFILES:
        raise ValueError("exit profile must be one of: " + ", ".join(PROFILES))
    ladder, total = [], 0.0
    for row in ex["ladder"]:
        m_, pc = _num(row[0], "ladder R", 0.1, 100), _num(row[1], "ladder %", 0, 100)
        ladder.append([m_, pc])
        total += pc
    if total > 100 + 1e-9:
        raise ValueError("ladder percentages add up to more than 100")
    tc = {**D["exit"]["sma_touch"], **(ex.get("sma_touch") or {})}
    out["exit"] = {"profile": ex["profile"], "horizon": int(_num(ex["horizon"], "horizon candles", 1, 2000)), "ladder": sorted(ladder),
                   "sma_touch": {"fraction_pct": _num(tc["fraction_pct"], "SMA7 touch close %", 1, 100),
                                 "min_advance_r": _num(tc["min_advance_r"], "SMA7 touch min advance R", 0, 100)}}
    return out


def describe(params):
    """Human readable feature lines for the strategies page."""
    p, g, s = params, params["geometry"], params["sma"]
    on = lambda v, t: t if v is not None else None
    lines = [("Timeframes", ", ".join(TIMEFRAMES[t] for t in p["timeframes"])),
             ("Directions", " / ".join(d for d in DIRECTIONS if p["directions"][d])),
             ("Geometry (bullish)", f"D >= {g['dominant_body_ratio']:g} x B  and  D > U   (colour of the body is ignored)"),
             ("Geometry (bearish)", f"U >= {g['dominant_body_ratio']:g} x B  and  U > D")]
    opt = [x for x in (on(g["max_minor_wick_ratio"], f"minor wick <= {g['max_minor_wick_ratio']} x dominant wick"),
                       on(g["min_range_pct"], f"range >= {g['min_range_pct']}% of price"),
                       on(g["min_body_to_range"], f"body >= {g['min_body_to_range']} x range")) if x]
    lines.append(("Optional geometry", "; ".join(opt) if opt else "none enabled (thresholds not chosen yet)"))
    if s["slope"]:
        lines.append(("SMA slope", f"SMA({p['sma_period']}) rising (bullish) / falling (bearish) vs the previous candle; flat rejects"))
    if s["position"]:
        f = s["band_range_frac"]
        lines.append(("SMA position (bullish)", f"L - {f:g}R < SMA <= min(O,C)   (not inside / above the body)"))
        lines.append(("SMA position (bearish)", f"max(O,C) <= SMA < H + {f:g}R   (not inside / below the body)"))
    lines.append(("States", "POTENTIAL on the forming candle (early warning, may lapse) -> CONFIRMED at the close, or INVALIDATED" if p["potential"]["enabled"] else "CONFIRMED at the close only (potential disabled)"))
    lines.append(("Variants", "SINGLE = one qualifying candle; TWIN = two consecutive qualifying candles, newer one is the reference"))
    e = p["entry"]
    buf = f" + {e['trigger_buffer_pct']:g}% buffer" if e["trigger_buffer_pct"] else ""
    lines.append(("Entry", f"stop order at the candle's extreme (bullish H, bearish L){buf}; expires after {e['expiry_bars']} candle(s)"))
    if p["stop"]["model"] == "AASC_RANGE_STOP":
        lines.append(("Stop-loss", f"AASC_RANGE_STOP (older spec): bullish L - {p['stop']['range_mult']:g}R, bearish H + {p['stop']['range_mult']:g}R  (R = range of the reference candle)"))
    else:
        lines.append(("Stop-loss", "CANDLE_EXTREME: bullish stop = L of the setup candle, bearish stop = H"))
    be = p["management"]["breakeven_at_r"]
    lines.append(("Break-even", f"stop moves to the entry at +{be:g}R (initial R = |fill - initial stop| is kept for every R)" if be else "disabled"))
    x = p["exit"]
    if x["profile"] == "R_LADDER":
        lad = ", ".join(f"{pc:g}% @ {m:g}R" for m, pc in x["ladder"])
        lines.append(("Exit profile", f"R_LADDER: {lad}; the rest at the {x['horizon']}-candle horizon (HWC trend change is not available)"))
    else:
        t = x["sma_touch"]
        lines.append(("Exit profile", f"SMA7_TOUCH: close {t['fraction_pct']:g}% when a candle touches SMA7 after an advance of >= {t['min_advance_r']:g}R; rest at the {x['horizon']}-candle horizon or stop"))
    c = p["costs"]
    if p["log"]["every_signals"]:
        lines.append(("AI analysis log", f"a Markdown log of the newest {p['log']['every_signals']} confirmed offline signals is written to strategy_logs/ each time that many new ones arrive"))
    lines.append(("Costs", f"fee {c['fee_in_pct']:g}% in / {c['fee_out_pct']:g}% out, slippage {c['slippage_pct']:g}% (all results are net of these)"))
    return lines


# --------------------------------------------------------------- swings / waves
# Same algorithms as swingCalc() / smaWaves() in templates/chart.html - keep in sync (tests compare them on the same data).
# Two methods:
#  * "SMA7 trend" (the author's own indicator, sma7_based_waves_indicator.txt): an SMA(len) that rises (falls) for `streak`
#    consecutive bars CONFIRMS an up (down) trend at that bar; the pivot is the lowest BODY low (highest BODY high) of the
#    window [i0 - lookback, i0] where i0 = first bar of the streak. Pivots are body-based, not candle Low/High.
#    Ties inside the window -> the most recent bar [assumption, verify against TradingView].
#  * "Fractal / %": pivot = bar whose high (low) is the extreme of `left` bars on the left (strict) and `right` bars on the
#    right (first of equals wins), accepted only if the leg from the previous opposite pivot is >= min_pct % and >= min_bars.
# Units: leg pct = (end-start)/start*100 (signed), bars = index distance, ratio = |leg| / |previous leg| (price based);
# structure of a pivot vs the previous pivot of the same type: HH / LH / EH (highs), HL / LL / EL (lows).
# Legs exist only between consecutive pivots of OPPOSITE type (two floors in a row have no leg between them).

def _ma_roll(values, n):
    """SMA exactly as maArr() in chart.html (rolling sum), None before n-1."""
    out, q = [None] * len(values), 0.0
    for i, v in enumerate(values):
        q += v
        if i >= n:
            q -= values[i - n]
        if i >= n - 1:
            out[i] = q / n
    return out


def _swing_finish(candles, pts):
    last_h = last_l = None
    for q in pts:
        q["t"] = candles[q["i"]]["t"]
        if q["type"] == "H":
            q["st"] = "" if last_h is None else "HH" if q["p"] > last_h["p"] else "LH" if q["p"] < last_h["p"] else "EH"
            last_h = q
        else:
            q["st"] = "" if last_l is None else "HL" if q["p"] > last_l["p"] else "LL" if q["p"] < last_l["p"] else "EL"
            last_l = q
    legs = []
    for k in range(1, len(pts)):
        a, b = pts[k - 1], pts[k]
        if a["type"] == b["type"] or b["i"] <= a["i"]:
            continue
        d = b["p"] - a["p"]
        legs.append({"from": a, "to": b, "abs": d, "pct": d / a["p"] * 100, "bars": b["i"] - a["i"], "dir": 1 if d > 0 else -1,
                     "ratio": abs(d) / abs(legs[-1]["abs"]) if legs and legs[-1]["to"] is a else None})
    hs = [z for z in pts if z["type"] == "H"][-2:]
    ls = [z for z in pts if z["type"] == "L"][-2:]
    trend = "n/a"
    if len(hs) == 2 and len(ls) == 2:
        hh, hl = hs[1]["p"] > hs[0]["p"], ls[1]["p"] > ls[0]["p"]
        lh, ll = hs[1]["p"] < hs[0]["p"], ls[1]["p"] < ls[0]["p"]
        trend = "Uptrend (HH + HL)" if hh and hl else "Downtrend (LH + LL)" if lh and ll else "Mixed / range"

    def avg(rows, key):
        return sum(abs(g[key]) for g in rows) / len(rows) if rows else None
    up, dn = [g for g in legs if g["dir"] > 0], [g for g in legs if g["dir"] < 0]
    return legs, trend, {"n": len(legs), "up_n": len(up), "dn_n": len(dn), "up_pct": avg(up, "pct"),
                         "dn_pct": avg(dn, "pct"), "up_bars": avg(up, "bars"), "dn_bars": avg(dn, "bars")}


def sma7_waves(candles, sma_len=7, streak_len=4, lookback=6, repeat=False):
    n = len(candles)
    sma_len, streak_len, lookback = max(2, int(sma_len)), max(2, int(streak_len)), max(1, int(lookback))
    sma = _ma_roll([c["c"] for c in candles], sma_len)
    body_lo = lambda j: min(candles[j]["o"], candles[j]["c"])
    body_hi = lambda j: max(candles[j]["o"], candles[j]["c"])
    us = ds = 0
    pts = []
    for i in range(n):
        up = i > 0 and sma[i] is not None and sma[i - 1] is not None and sma[i] > sma[i - 1]
        dn = i > 0 and sma[i] is not None and sma[i - 1] is not None and sma[i] < sma[i - 1]
        us = us + 1 if up else 0
        ds = ds + 1 if dn else 0
        s_up = us >= streak_len if repeat else us == streak_len
        s_dn = ds >= streak_len if repeat else ds == streak_len
        if not (s_up or s_dn):
            continue
        i0 = i - (streak_len - 1)
        w0 = i0 - lookback
        if w0 < 0:
            continue
        best = w0
        for j in range(w0, i0 + 1):
            if (s_up and body_lo(j) <= body_lo(best)) or (s_dn and body_hi(j) >= body_hi(best)):
                best = j
        kind = "L" if s_up else "H"
        if pts and pts[-1]["type"] == kind and pts[-1]["i"] == best:
            continue                                          # repeat mode: same pivot again
        pts.append({"i": best, "p": body_lo(best) if s_up else body_hi(best), "type": kind, "ci": i,
                    "kind": "floor" if s_up else "ceiling"})
    legs, trend, st = _swing_finish(candles, pts)
    return {"pts": pts, "legs": legs, "prov": None, "trend": trend, "stats": st,
            "streak": {"dir": "up" if us else "down" if ds else None, "n": us or ds, "need": streak_len}}


def swing_points(candles, left=5, right=5, min_pct=1.0, min_bars=1, source="High/Low"):
    n = len(candles)
    left, right, min_bars = max(1, int(left)), max(1, int(right)), max(0, int(min_bars))
    close = source == "Close"
    hi = (lambda i: candles[i]["c"]) if close else (lambda i: candles[i]["h"])
    lo = (lambda i: candles[i]["c"]) if close else (lambda i: candles[i]["l"])
    pts = []

    def push(kind, i):
        p = hi(i) if kind == "H" else lo(i)
        q = pts[-1] if pts else None
        if q is None:
            pts.append({"i": i, "p": p, "type": kind})
            return
        if q["type"] == kind:
            if (p > q["p"]) if kind == "H" else (p < q["p"]):
                q["i"], q["p"] = i, p
            return
        if (p <= q["p"]) if kind == "H" else (p >= q["p"]):
            return
        if abs(p - q["p"]) / q["p"] * 100 < min_pct or i - q["i"] < min_bars:
            return
        pts.append({"i": i, "p": p, "type": kind})

    for i in range(left, n - right):
        ih = il = True
        for k in range(1, left + 1):
            if not (ih or il):
                break
            if hi(i - k) >= hi(i):
                ih = False
            if lo(i - k) <= lo(i):
                il = False
        for k in range(1, right + 1):
            if not (ih or il):
                break
            if hi(i + k) > hi(i):
                ih = False
            if lo(i + k) < lo(i):
                il = False
        if ih and il:
            q = pts[-1] if pts else None
            first = ("L" if q["type"] == "H" else "H") if q else ("L" if candles[i]["c"] >= candles[i]["o"] else "H")
            push(first, i)
            push("H" if first == "L" else "L", i)
        elif ih:
            push("H", i)
        elif il:
            push("L", i)
    legs, trend, st = _swing_finish(candles, pts)
    prov = None
    q = pts[-1] if pts else None
    if q and q["i"] < n - 1:
        bj, bp = -1, float("-inf") if q["type"] == "L" else float("inf")
        for j in range(q["i"] + 1, n):
            v = hi(j) if q["type"] == "L" else lo(j)
            if (v > bp) if q["type"] == "L" else (v < bp):
                bp, bj = v, j
        if bj >= 0 and ((bp > q["p"]) if q["type"] == "L" else (bp < q["p"])) \
                and abs(bp - q["p"]) / q["p"] * 100 >= min_pct and bj - q["i"] >= min_bars:
            prov = {"i": bj, "p": bp, "type": "H" if q["type"] == "L" else "L", "t": candles[bj]["t"]}
    return {"pts": pts, "legs": legs, "prov": prov, "trend": trend, "stats": st}
