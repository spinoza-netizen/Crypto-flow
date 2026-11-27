"""
Synthetic tests for strategy_engine.py (AASC spec, Phase 1 + 2).   Run:  python test_strategy_engine.py   (or pytest)
They pin the exact boundary behaviour of the spec: strict vs inclusive inequalities, zero-body candles, both directions,
twin / potential states and the conservative trade-simulation conventions.
"""
import copy

import strategy_engine as eng

P = eng.default_params("aasc_setup1")
P["costs"] = {"fee_in_pct": 0.0, "fee_out_pct": 0.0, "slippage_pct": 0.0}       # tests below add costs explicitly
PL = copy.deepcopy(P)                                                          # legacy stop model: bullish L - R, bearish H + R
PL["stop"] = {"model": "AASC_RANGE_STOP", "range_mult": 1.0}


def K(o, h, l, c, t=0):
    return {"t": t, "o": o, "h": h, "l": l, "c": c}


def series(closes, last):
    """candles whose closes are `closes`, followed by the candle `last` (its close is part of the SMA)."""
    cs = [K(c, c + .01, c - .01, c, t=i * 900000) for i, c in enumerate(closes)]
    cs.append({**last, "t": len(cs) * 900000})
    return cs


def m_of(o, h, l, c):
    return eng.metrics(K(o, h, l, c))


# ------------------------------------------------------------------ geometry

def test_geometry_bullish_boundaries():
    g = P["geometry"]
    ok = lambda o, h, l, c: all(x["ok"] for x in eng.geometry_checks(m_of(o, h, l, c), "bullish", g))
    assert ok(100, 103.5, 95.5, 103)            # D = 4.5 = 1.5 x B exactly -> inclusive, U = 0.5 < D
    assert not ok(100, 103.5, 95.6, 103)        # D = 4.4 < 4.5
    assert ok(100, 105.5, 95.5, 103)            # U = 2.5 < D = 4.5 -> still dominant
    assert not ok(100, 107.5, 95.5, 103)        # U = 4.5 = D -> D > U fails (strict)


def test_geometry_color_is_irrelevant():
    g = P["geometry"]
    green = m_of(100, 100.5, 98, 100.4)         # bullish colour
    red = m_of(100.4, 100.5, 98, 100)           # bearish colour, same shape
    f = lambda m: all(x["ok"] for x in eng.geometry_checks(m, "bullish", g))
    assert f(green) and f(red)


def test_zero_body_candle():
    g = P["geometry"]
    ok = lambda m, d: all(x["ok"] for x in eng.geometry_checks(m, d, g))
    assert ok(m_of(100, 100.5, 98, 100), "bullish")         # B = 0, D = 2 > U = 0.5
    assert not ok(m_of(100, 102, 98, 100), "bullish")       # D == U -> no dominant wick
    assert ok(m_of(100, 102, 99.5, 100), "bearish")
    assert not ok(m_of(100, 100, 100, 100), "bullish")      # zero range


def test_bearish_mirrors_bullish():
    g = P["geometry"]
    bull = eng.geometry_checks(m_of(100, 103.5, 95.5, 103), "bullish", g)
    bear = eng.geometry_checks(m_of(103, 104.5, 96.5, 100), "bearish", g)      # mirrored through the body
    assert all(x["ok"] for x in bull)
    m = m_of(100, 104.5, 99.5, 100.2)                                         # U = 4.3 > 1.5 x 0.2, D = 0.5
    assert all(x["ok"] for x in eng.geometry_checks(m, "bearish", g))
    assert not all(x["ok"] for x in eng.geometry_checks(m, "bullish", g))


def test_optional_geometry_parameters_are_off_by_default_and_work_when_set():
    g = copy.deepcopy(P["geometry"])
    m = m_of(100, 103.5, 95.5, 103)                                           # minor/dominant = 0.5/4.5
    assert all(x["ok"] for x in eng.geometry_checks(m, "bullish", g))
    g["max_minor_wick_ratio"] = 0.1
    assert not all(x["ok"] for x in eng.geometry_checks(m, "bullish", g))
    g["max_minor_wick_ratio"] = 0.2
    assert all(x["ok"] for x in eng.geometry_checks(m, "bullish", g))


# ----------------------------------------------------------------- SMA7 rules

S = P["sma"]
M = {"L": 90.0, "H": 100.0, "O": 98.0, "C": 99.0, "R": 10.0, "body_low": 98.0, "body_high": 99.0, "B": 1.0, "U": 1.0, "D": 8.0}


def sma_ok(d, now, prev):
    return all(c["ok"] for c in eng.sma_checks(M, d, now, prev, S))


def test_sma_position_boundaries_bullish():
    assert sma_ok("bullish", 98.0, 97.0)            # SMA == body low -> inclusive
    assert not sma_ok("bullish", 98.0001, 97.0)     # inside the body
    assert not sma_ok("bullish", 89.0, 88.0)        # == L - R/10 -> strict
    assert sma_ok("bullish", 89.0001, 88.0)
    assert not sma_ok("bullish", 85.0, 84.0)        # far below the band


def test_sma_position_boundaries_bearish():
    assert sma_ok("bearish", 99.0, 100.0)           # SMA == body high -> inclusive
    assert not sma_ok("bearish", 98.9999, 100.0)    # inside the body
    assert not sma_ok("bearish", 101.0, 102.0)      # == H + R/10 -> strict
    assert sma_ok("bearish", 100.9999, 102.0)


def test_sma_slope_neutral_rejects_both():
    assert not sma_ok("bullish", 98.0, 98.0)
    assert not sma_ok("bearish", 99.0, 99.0)
    assert not sma_ok("bullish", 98.0, 99.0)        # falling slope is wrong for bullish
    assert not sma_ok("bearish", 99.0, 98.0)


def test_sma_failure_is_reported_separately_from_geometry():
    cs = series([90, 97, 98, 99, 100, 101, 102], K(100, 103.5, 95.5, 103))   # SMA7 = 100 = body low -> qualifies
    ev = eng.evaluate(P, cs, len(cs) - 1)
    assert ev["bullish"]["ok"] and ev["bullish"]["geometry_ok"] and ev["bullish"]["sma_ok"]
    cs2 = series([90, 97, 98, 99, 100, 101, 102], K(99, 102.5, 94.5, 102))  # geometry still fine, SMA7 (99.86) now inside the body
    ev2 = eng.evaluate(P, cs2, len(cs2) - 1)
    assert ev2["bullish"]["geometry_ok"] and not ev2["bullish"]["sma_ok"] and not ev2["bullish"]["ok"]
    assert any("min(O,C)" in r for r in ev2["bullish"]["failed"])


def candles_for_bull():
    return series([90, 97, 98, 99, 100, 101, 102], K(100, 103.5, 95.5, 103))   # sma7 = (97+..+102+103)/7 = 100


def test_detect_bullish_and_levels():
    cs = candles_for_bull()
    sig = eng.detect(P, cs, len(cs) - 1)
    assert sig and sig["direction"] == "bullish" and sig["status"] == "confirmed" and sig["variant"] == "single"
    assert sig["trigger"] == 103.5                      # entry trigger = H
    assert sig["stop"] == 95.5                          # CANDLE_EXTREME (current rule): stop = L of the setup candle
    assert eng.detect(PL, cs, len(cs) - 1)["stop"] == 95.5 - 8.0     # the older AASC_RANGE_STOP model stays available: L - R, R = 8
    assert sig["sma"] == 100.0 and sig["sma_prev"] < 100.0
    assert abs(sig["metrics"]["dominant_body_ratio"] - 1.5) < 1e-12


def test_detect_bearish_and_levels():
    cs = series([110, 103, 102, 101, 100, 99, 98], K(100, 104.5, 99.5, 100.2))   # SMA7 falls; sma = 100.46 inside band
    # SMA7 must be >= body_high (100.2) and < H + R/10 = 104.5 + 0.5
    sig = eng.detect(P, cs, len(cs) - 1)
    assert sig and sig["direction"] == "bearish"
    assert sig["trigger"] == 99.5                       # entry trigger = L
    assert sig["stop"] == 104.5                        # bearish CANDLE_EXTREME stop = H
    assert abs(eng.detect(PL, cs, len(cs) - 1)["stop"] - (104.5 + 5.0)) < 1e-9      # legacy: H + R


def test_direction_can_be_disabled():
    p = copy.deepcopy(P)
    p["directions"]["bullish"] = False
    cs = candles_for_bull()
    assert eng.detect(p, cs, len(cs) - 1) is None
    assert not eng.evaluate(p, cs, len(cs) - 1)["bullish"]["ok"]


def test_twin_marks_the_newer_candle_only():
    cs = series([90, 97, 98, 99, 100, 101, 102], K(100, 103.5, 95.5, 103))      # candle A qualifies
    cs.append({**K(103, 104.5, 98.5, 103.5), "t": len(cs) * 900000})            # candle B qualifies as well (same direction)
    a, b = eng.detect(P, cs, len(cs) - 2), eng.detect(P, cs, len(cs) - 1)
    assert a and a["variant"] == "single"                                       # the older candle stays a single
    assert b and b["variant"] == "twin" and b["trigger"] == 104.5               # the newer one is the reference
    assert b["stop"] == 98.5                                                    # stop = Low of the NEWER (reference) candle


def test_potential_uses_provisional_values_and_may_change():
    cs = candles_for_bull()
    assert eng.detect(P, cs, len(cs) - 1, "potential")["status"] == "potential"
    cs[-1] = {**cs[-1], "l": 99.9}                                  # the forming candle's low rises -> no longer qualifies
    assert eng.detect(P, cs, len(cs) - 1, "potential") is None


def test_diagnose_names_the_failed_condition():
    cs = candles_for_bull()
    cs[-1] = {**cs[-1], "l": 99.9}
    row = eng.diagnose(P, cs)[-1]
    assert row["status"] == "rejected" and row["bullish"]["failed"]
    assert any("D >=" in r for r in row["bullish"]["failed"])


# --------------------------------------------------------- trade simulation

def trade_setup(extra):
    """bullish setup at index n-1 (trigger 103.5, LEGACY stop 87.5, R0 = 16 when filled at the trigger) + following candles.
    These simulation tests use the older AASC_RANGE_STOP model to keep their numbers; the owner's current rule has its own tests below."""
    cs = candles_for_bull()
    i = len(cs) - 1
    for k in extra:
        cs.append({**k, "t": len(cs) * 900000})
    return cs, i, eng.detect(PL, cs, i)


def test_entry_fill_gap_slippage_and_expiry():
    cs, i, sig = trade_setup([K(104, 105, 103, 104.5)])             # gaps above the trigger -> fills at the open
    r = eng.simulate(PL, sig, cs, i)
    assert r["fill"] == 104
    p = copy.deepcopy(PL)
    p["costs"]["slippage_pct"] = 1.0
    assert abs(eng.simulate(p, sig, cs, i)["fill"] - 104 * 1.01) < 1e-9
    cs2, i2, sig2 = trade_setup([K(100, 102, 99, 101)] * 3)           # never reaches the trigger
    assert eng.simulate(PL, sig2, cs2, i2)["result"] == "no_entry"
    cs3, i3, sig3 = trade_setup([K(100, 102, 99, 101)])               # only 1 of 3 candles seen
    assert eng.simulate(PL, sig3, cs3, i3)["result"] == "pending"


def test_stop_and_same_candle_conflict_stop_wins():
    cs, i, sig = trade_setup([K(103, 104, 103, 103.8), K(103.8, 140, 80, 100)])    # fill on candle 1, then a huge candle
    r = eng.simulate(PL, sig, cs, i)
    assert r["result"] == "stop" and abs(r["gross_r"] + 1.0) < 0.05 and r["r"] < 0     # stop beats any target inside the candle


def test_breakeven_move_after_plus_1r():
    # fill = 103.5 (trigger), R0 = 16 -> +1R = 119.5 ; stop moves to the entry afterwards
    cs, i, sig = trade_setup([K(103, 104, 103, 103.8), K(103.8, 120, 103.8, 119.9), K(119.9, 120, 100, 101)])
    r = eng.simulate(PL, sig, cs, i)
    assert r["be_moved"] and r["result"] == "breakeven_stop" and abs(r["gross_r"]) < 1e-9
    assert r["risk"] == 16.0                                          # initial R is retained


def test_r_ladder_partials_and_costs():
    # +2R = 135.5, +4R = 167.5, +7R = 215.5
    bars = [K(103, 104, 103, 103.8), K(103.8, 136, 103.8, 135.9), K(135.9, 170, 135, 168), K(168, 216, 167, 215)]
    cs, i, sig = trade_setup(bars)
    p = copy.deepcopy(PL)
    p["exit"]["horizon"] = 4
    r = eng.simulate(p, sig, cs, i)
    assert [x["why"] for x in r["exits"][:3]] == ["target_2R", "target_4R", "target_7R"]
    assert abs(r["gross_r"] - (0.4 * 2 + 0.3 * 4 + 0.2 * 7 + 0.1 * (215 - 103.5) / 16)) < 1e-3   # runner closed at the horizon (results are rounded to 4 decimals)
    p["costs"] = {"fee_in_pct": 0.06, "fee_out_pct": 0.06, "slippage_pct": 0.0}
    net = eng.simulate(p, sig, cs, i)
    assert net["fee_r"] > 0 and abs(net["r"] - (net["gross_r"] - net["fee_r"])) < 1e-3


def test_sma7_touch_profile_closes_partial():
    # strong advance (each candle +4) -> SMA7 climbs above the entry; the dip candle then touches SMA7 (prev SMA7 = 124)
    rise = [K(104 + 4 * j, 108.5 + 4 * j, 103.5 + 4 * j, 108 + 4 * j) for j in range(8)]
    cs, i, sig = trade_setup([K(103, 104, 103, 103.8)] + rise + [K(136, 136.5, 122, 123)])
    r = eng.simulate(PL, sig, cs, i, profile="SMA7_TOUCH")
    hit = [x for x in r["exits"] if x["why"] == "sma7_touch"]
    assert hit and abs(hit[0]["fraction"] - 0.5) < 1e-9 and abs(hit[0]["price"] - 124.0) < 1e-9
    assert eng.simulate(PL, sig, cs, i, profile="R_LADDER")["exits"][0]["why"].startswith("target")   # profiles stay independent


def test_stats_net_numbers():
    rows = [{"direction": "bullish", "variant": "single", "result": "stop", "r": -1.0, "bars": 3, "mfe_r": .2, "mae_r": 1, "fee_r": .0, "t": 1, "entered_t": 1},
            {"direction": "bullish", "variant": "twin", "result": "timeout", "r": 2.0, "bars": 5, "mfe_r": 2.5, "mae_r": .3, "fee_r": .0, "t": 2, "entered_t": 2},
            {"direction": "bearish", "variant": "single", "result": "stop", "r": -1.0, "bars": 2, "mfe_r": .1, "mae_r": 1, "fee_r": .0, "t": 3, "entered_t": 3}]
    s = eng.stats(rows)
    assert s["trades"] == 3 and s["wins"] == 1 and s["losses"] == 2 and s["longest_losing_streak"] == 1
    assert s["profit_factor"] == 1.0 and s["payoff_ratio"] == 2.0 and s["small_sample"]
    assert s["by_variant"]["twin"]["trades"] == 1


# ------------------------------------------------------------------- swings

def test_sma7_waves_floor_and_ceiling():
    # falling prices, then rising for > 4 bars -> a Floor (lowest BODY low before the streak start), later a Ceiling
    prices = [110 - i for i in range(15)] + [96 + 2 * i for i in range(14)] + [122 - 3 * i for i in range(12)]
    cs = [K(p, p + .5, p - .5, p + .1, t=i * 900000) for i, p in enumerate(prices)]
    r = eng.sma7_waves(cs, 7, 4, 6)
    kinds = [q["kind"] for q in r["pts"]]
    assert "floor" in kinds and "ceiling" in kinds
    fl = next(q for q in r["pts"] if q["kind"] == "floor")
    assert fl["p"] == min(min(c["o"], c["c"]) for c in cs[fl["i"] - 0:fl["i"] + 1])      # body based, not candle low
    assert r["legs"] and r["legs"][0]["from"]["type"] != r["legs"][0]["to"]["type"]


# ------------------------------------------------ audit of the owner's BTCUSDT 15m sample (2026-10-13 06:30 UTC)
SAMPLE = dict(o=83718, h=83758.42, l=83655.05, c=83722)
SAMPLE_PATH = [K(83750, 83790, 83700, 83780), K(83780, 83900, 83770, 83890), K(83890, 84168, 83880, 84100),
               K(84100, 84120, 83980, 84000), K(84000, 84010, 83900, 83920), K(83920, 83930, 83820, 83830),
               K(83830, 83840, 83800, 83810), K(83810, 83815, 83656.3, 83680)]     # extremes from the log: high 84168, MAE low ~83656.3, 8 candles


def sample_candles():
    cs = [{"t": 0, **SAMPLE}]
    for n, k in enumerate(SAMPLE_PATH, 1):
        cs.append({**k, "t": n * 900000})
    return cs


def sample_params(model, ladder):
    p = copy.deepcopy(P)
    p["stop"] = {"model": model, "range_mult": 1.0}
    p["exit"]["ladder"] = ladder
    p["costs"] = {"fee_in_pct": 0.06, "fee_out_pct": 0.06, "slippage_pct": 0.02}
    return p


def sample_trade(model, ladder):
    p, cs = sample_params(model, ladder), sample_candles()
    trig, stop = eng.levels(p, cs[0], "bullish")
    sig = {"t": 0, "direction": "bullish", "trigger": trig, "stop": stop}
    return sig, eng.simulate(p, sig, cs, 0), p


def test_owner_log_is_reproduced_by_the_legacy_range_stop():
    """Cause of the discrepancy: the log was produced with AASC_RANGE_STOP (stop = L - R) and the ladder 2.5/4/7."""
    sig, r, _ = sample_trade("AASC_RANGE_STOP", [[2.5, 40], [4, 30], [7, 20]])
    assert abs(sig["trigger"] - 83758.42) < 1e-9 and abs(sig["stop"] - 83551.68) < 0.01          # log: trigger 83758.4, stop 83551.7
    assert abs(r["fill"] - 83775.2) < 0.05 and abs(r["risk"] - 223.5) < 0.1                       # log: fill 83775.2
    assert r["result"] == "breakeven_stop" and r["bars"] == 8                                     # log: breakeven_stop, 8 candles
    assert abs(r["r"] - (-0.525)) < 0.002                                                          # log: net R -0.525
    assert abs(r["mfe_r"] - 1.76) < 0.01 and abs(r["mae_r"] - 0.532) < 0.005                      # log: MFE 1.76R, MAE 0.532R
    assert abs(r["fee_r"] - 0.45) < 0.01 and abs(r["gross_r"] + 0.075) < 0.002                    # fees explain almost all of the loss
    assert abs((84168 - r["fill"]) / r["risk"] - r["mfe_r"]) < 1e-3                               # MFE is computed from the SAME R as the stop
    assert abs((83775.2 - 83656.3) / r["risk"] - r["mae_r"]) < 0.005


def test_83541_is_L_minus_1_1_R_not_a_different_candle():
    m = eng.metrics({"t": 0, **SAMPLE})
    assert abs(m["L"] - 1.1 * m["R"] - 83541.34) < 0.01          # the second stop value seen by the owner = a run with stop.range_mult 1.1


def test_current_rule_stop_is_the_candle_low_and_mfe_matches_the_owner_hand_calculation():
    sig, r, _ = sample_trade("CANDLE_EXTREME", [[2.5, 40], [4, 30], [7, 20]])
    assert sig["stop"] == 83655.05                                # initial stop = AASC.low
    assert abs(r["risk"] - (r["fill"] - 83655.05)) < 1e-9 and abs(r["risk"] - 120.15) < 0.05      # owner: 83775.2 - 83655.05 = 120.15
    assert abs(r["mfe_r"] - 3.27) < 0.01                          # owner: (84168 - 83775.2) / 120.15 = 3.27R
    assert abs((84168 - 83758.42) / (83758.42 - 83655.05) - 3.96) < 0.01      # ... and 3.96R if (wrongly) measured from the trigger
    assert [e["why"] for e in r["exits"]] == ["target_2.5R", "breakeven_stop"]
    assert abs(r["exits"][0]["fraction"] - 0.4) < 1e-9 and abs(r["exits"][1]["fraction"] - 0.6) < 1e-9     # % of the INITIAL position


def test_owner_scenario_B_is_a_separate_run_and_is_not_mixed_with_the_logged_ladder():
    _, a, _ = sample_trade("CANDLE_EXTREME", [[2.5, 40], [4, 30], [7, 20]])
    _, b, _ = sample_trade("CANDLE_EXTREME", [[1, 10], [3, 40]])             # 10% @ +1R, 40% @ +3R
    assert [e["why"] for e in b["exits"]] == ["target_1R", "target_3R", "breakeven_stop"]
    assert [round(e["fraction"], 6) for e in b["exits"]] == [0.1, 0.4, 0.5]
    assert abs(b["gross_r"] - (0.1 * 1 + 0.4 * 3 + 0.5 * (-0.1399))) < 0.002
    assert a["gross_r"] != b["gross_r"] and a["targets"][0]["r"] == 2.5 and b["targets"][0]["r"] == 1


def test_parts_add_up_and_costs_are_charged_once():
    _, r, p = sample_trade("CANDLE_EXTREME", [[2.5, 40], [4, 30], [7, 20]])
    assert abs(sum(x["r_part"] for x in r["exits"]) - r["gross_r"]) < 1e-3
    assert abs(sum(x["net_r_part"] for x in r["exits"]) - r["r"]) < 1e-3                         # every part carries its share of both fees
    fee = (p["costs"]["fee_in_pct"] / 100 * r["fill"] + sum(x["fraction"] * p["costs"]["fee_out_pct"] / 100 * x["price"] for x in r["exits"])) / r["risk"]
    assert abs(fee - r["fee_r"]) < 1e-3
    p0 = copy.deepcopy(p)
    p0["costs"] = {"fee_in_pct": 0.0, "fee_out_pct": 0.0, "slippage_pct": 0.0}
    cs = sample_candles()
    sig = {"t": 0, "direction": "bullish", "trigger": 83758.42, "stop": 83655.05}
    z = eng.simulate(p0, sig, cs, 0)
    assert z["r"] == z["gross_r"] and z["fee_r"] == 0 and z["fill"] == 83758.42                  # without costs: net == gross, fill == trigger
    ps = copy.deepcopy(p0)
    ps["costs"]["slippage_pct"] = 0.02
    s_ = eng.simulate(ps, sig, cs, 0)
    assert s_["fee_r"] == 0 and s_["gross_r"] < z["gross_r"] + 0.5                                # slippage alone changes fills, adds no fee


def test_R_is_measured_from_the_fill_not_from_the_trigger():
    p = copy.deepcopy(P)
    p["costs"]["slippage_pct"] = 1.0
    cs = candles_for_bull() + [{**K(103, 200, 103, 150), "t": 99 * 900000}]
    sig = eng.detect(p, cs[:-1], len(cs) - 2)
    r = eng.simulate(p, sig, cs, len(cs) - 2)
    assert abs(r["fill"] - 103.5 * 1.01) < 1e-9 and abs(r["risk"] - (r["fill"] - sig["stop"])) < 1e-9
    assert abs(r["targets"][0]["price"] - (r["fill"] + 2 * r["risk"])) < 1e-9


def test_ledger_orders_events_and_flags_ambiguous_candles():
    cs, i, sig = trade_setup([K(103, 104, 103, 103.8), K(103.8, 119.9, 90, 100)])      # +1R touched AND the entry price lost in one candle
    r = eng.simulate(PL, sig, cs, i)
    types = [e["type"] for e in r["events"]]
    assert types[:3] == ["signal", "trigger", "fill"] and types.index("breakeven_armed") > types.index("fill")
    arm = next(e for e in r["events"] if e["type"] == "breakeven_armed")
    assert arm["ambiguous"] is True and r["result"] == "open"            # the low lost the entry price in the arming candle, but the protection starts next candle (policy)
    assert r["stop_history"][0]["kind"] == "initial"
    cs2, i2, sig2 = trade_setup([K(103, 104, 103, 103.8), K(103.8, 136, 80, 100)])     # stop AND the 2R target inside one candle
    r2 = eng.simulate(PL, sig2, cs2, i2)
    stop_ev = next(e for e in r2["events"] if e["type"] == "stop")
    assert stop_ev["ambiguous"] is True and r2["result"] == "stop" and r2["policy"].startswith("stop_first")


def test_break_even_applies_from_the_next_candle_and_levels_do_not_repeat():
    # +1R (119.5) touched in candle 2 while its low (110) stays above the entry; candle 3 falls to the entry -> stopped at the entry, not earlier
    cs, i, sig = trade_setup([K(103, 104, 103, 103.8), K(103.8, 120, 110, 119), K(119, 121, 100, 101), K(101, 140, 101, 139)])
    r = eng.simulate(PL, sig, cs, i)
    hist = r["stop_history"]
    assert [h["kind"] for h in hist] == ["initial", "breakeven"] and hist[1]["price"] == r["fill"] and hist[1]["t"] > hist[1]["armed_t"]
    assert r["result"] == "breakeven_stop" and len([e for e in r["exits"] if e["why"].startswith("target")]) == 0     # the +2R of candle 4 is never reached
    bars = [K(103, 104, 103, 103.8), K(103.8, 136, 103.8, 135.9), K(135.9, 137, 130, 136), K(136, 137, 130, 136)]       # 2R touched on three candles
    cs2, i2, sig2 = trade_setup(bars)
    r2 = eng.simulate(PL, sig2, cs2, i2)
    assert [e["why"] for e in r2["exits"]].count("target_2R") == 1 and sum(e["fraction"] for e in r2["exits"] if e["why"] == "target_2R") == 0.4


def test_short_trade_mirrors_long_rules():
    cs = series([110, 103, 102, 101, 100, 99, 98], K(100, 104.5, 99.5, 100.2))
    sig = eng.detect(P, cs, len(cs) - 1)
    assert sig["direction"] == "bearish" and sig["stop"] == 104.5 and sig["trigger"] == 99.5
    for k in (K(100, 100.1, 99.0, 99.2), K(99.2, 99.3, 80, 85)):               # fills at 99.5, then a big drop through every R target
        cs.append({**k, "t": len(cs) * 900000})
    r = eng.simulate(P, sig, cs, len(cs) - 3)
    assert r["fill"] == 99.5 and abs(r["risk"] - 5.0) < 1e-9 and r["exits"][0]["price"] == 99.5 - 2 * 5.0
    assert r["mfe_r"] > 2 and r["gross_r"] > 0


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print("ok  ", name)
    print(f"\n{len(tests)} tests passed")
