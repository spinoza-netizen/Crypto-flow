"""
API-level tests for strategy_api.py with a mocked Binance (no network).   Run:  python test_strategy_api.py
Covers: first-version database migration, POTENTIAL -> CONFIRMED / INVALIDATED / lapsed, trade resolution of confirmed
signals, backtest with both exit profiles, diagnose output and the swings endpoint.
"""
import os
import sqlite3
import tempfile
from pathlib import Path

from flask import Flask

import strategy_api as api
import strategy_engine as eng

STEP = 900000          # 15m
T0 = 1_700_000_000_000 // STEP * STEP


def K(i, o, h, l, c, closed=True):
    return {"t": T0 + i * STEP, "o": o, "h": h, "l": l, "c": c, "v": 1, "closed": closed}


def history():
    return [K(i, c, c + .01, c - .01, c) for i, c in enumerate([90, 97, 98, 99, 100, 101, 102])]


def fresh_db(old_schema=False):
    path = Path(tempfile.mkdtemp()) / "strategy.db"
    api.DB_PATH, api._ready = path, False
    if old_schema:                                   # a database made by the first version of this module
        c = sqlite3.connect(path)
        c.executescript("""
            CREATE TABLE signals (id INTEGER PRIMARY KEY AUTOINCREMENT, setup_id TEXT NOT NULL, mode TEXT NOT NULL,
              symbol TEXT NOT NULL, tf INTEGER NOT NULL, t INTEGER NOT NULL, direction TEXT NOT NULL, entry REAL, stop REAL,
              target REAL, sma REAL, norm TEXT, detected_ts INTEGER, result TEXT NOT NULL DEFAULT 'open', r REAL, mfe_pct REAL,
              mae_pct REAL, bars INTEGER, exit_t INTEGER, exit_price REAL, UNIQUE (setup_id, mode, symbol, tf, t));
            CREATE TABLE cursor (setup_id TEXT, symbol TEXT, tf INTEGER, last_t INTEGER, PRIMARY KEY (setup_id, symbol, tf));
            CREATE TABLE setup_params (setup_id TEXT PRIMARY KEY, params TEXT NOT NULL);
            INSERT INTO signals (setup_id,mode,symbol,tf,t,direction,entry,stop,result) VALUES ('aasc_setup1','offline','BTCUSDT',15,1,'bull',1,1,'target');
            INSERT INTO cursor VALUES ('aasc_setup1','BTCUSDT',15,5);
            INSERT INTO setup_params VALUES ('aasc_setup1','{"timeframes":[15],"shapes":{}}');""")
        c.close()
    return path


def setups():
    return [eng.all_setups()["aasc_setup1"]]


def no_costs():
    p = eng.default_params("aasc_setup1")
    p["costs"] = {"fee_in_pct": 0.0, "fee_out_pct": 0.0, "slippage_pct": 0.0}
    c = api.db()
    with c:
        c.execute("INSERT OR REPLACE INTO setup_params VALUES ('aasc_setup1', ?)", (api.json.dumps(p),))
    c.close()


def rows(status="all"):
    return api.query_signals("aasc_setup1", "offline", status=status, limit=50)


SETUP_CANDLE = (100, 103.5, 95.5, 103)         # bullish AASC after history() : SMA7 = 100 = body low


def test_migration_hides_old_results_and_old_params():
    fresh_db(old_schema=True)
    api.init_db()
    c = api.db()
    cols = {r["name"] for r in c.execute("PRAGMA table_info(signals)")}
    assert {"status", "variant", "details", "fill", "ver"} <= cols
    assert c.execute("SELECT COUNT(*) FROM signals WHERE setup_id='aasc_setup1@v1'").fetchone()[0] == 1   # kept, renamed
    assert c.execute("SELECT COUNT(*) FROM cursor").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM setup_params").fetchone()[0] == 0
    c.close()
    assert rows() == []                                                    # old detections are not shown
    assert api.get_params("aasc_setup1") == eng.default_params("aasc_setup1")


def test_potential_then_confirmed_then_trade_resolves():
    fresh_db()
    no_costs()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE, closed=False)], setups())     # forming candle qualifies
    r = rows()
    assert len(r) == 1 and r[0]["status"] == "potential" and r[0]["direction"] == "bullish" and r[0]["variant"] == "single"
    assert r[0]["details"]["history"][-1]["status"] == "potential"
    # the candle closes unchanged, the next one is forming -> CONFIRMED, trade pending (no candle after the setup yet)
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)], setups())
    r = rows()
    assert len(r) == 1 and r[0]["status"] == "confirmed" and r[0]["result"] == "pending"
    assert [h["status"] for h in r[0]["details"]["history"]] == ["potential", "confirmed"]
    assert r[0]["trigger"] == 103.5 and r[0]["stop"] == 95.5            # current rule: stop = Low of the setup candle
    # trigger touched -> position open; then the stop (87.5) is hit -> final result with R = -1
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 104, 103, 103.8), K(9, 103.8, 104, 96, 97)], setups())
    r = rows()[0]
    assert r["result"] == "open" and r["fill"] == 103.5
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 104, 103, 103.8), K(9, 103.8, 104, 96, 97),
                                                  K(10, 97, 98, 85, 86), K(11, 86, 87, 85, 86, closed=False)], setups())
    r = rows()[0]
    assert r["result"] == "stop" and abs(r["r"] + 1.0) < 1e-6 and r["exit_price"] == 95.5       # stopped exactly at the setup candle's Low


def test_invalidated_when_the_closed_candle_no_longer_qualifies():
    fresh_db()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE, closed=False)], setups())
    assert rows()[0]["status"] == "potential"
    api.process_pair("BTCUSDT", 15, history() + [K(7, 100, 103.5, 99.9, 103), K(8, 103, 103.1, 102.9, 103, closed=False)], setups())
    r = rows(status="invalidated")
    assert len(r) == 1 and r[0]["details"]["history"][-1]["status"] == "invalidated"
    assert rows(status="active") == []                                     # not drawn on the chart


def test_potential_lapses_inside_the_candle_and_can_return():
    fresh_db()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE, closed=False)], setups())
    api.process_pair("BTCUSDT", 15, history() + [K(7, 100, 103.5, 99.9, 103, closed=False)], setups())
    assert rows()[0]["status"] == "lapsed"
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE, closed=False)], setups())
    r = rows()[0]
    assert r["status"] == "potential" and [h["status"] for h in r["details"]["history"]] == ["potential", "lapsed", "potential"]


def test_confirmed_signal_never_changes_and_no_duplicates():
    fresh_db()
    cs = history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)]
    api.process_pair("BTCUSDT", 15, cs, setups())
    api.process_pair("BTCUSDT", 15, cs, setups())
    assert len(rows()) == 1 and rows()[0]["status"] == "confirmed"


def test_stats_endpoint_funnel_and_diagnose_and_backtest():
    fresh_db()
    no_costs()
    app = Flask(__name__)
    app.register_blueprint(api.st_bp)
    cl = app.test_client()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE, closed=False)], setups())
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)], setups())
    st = cl.get("/api/strategy/stats?setup_id=aasc_setup1&mode=offline").get_json()
    assert st["potential_funnel"] == {"seen": 1, "confirmed": 1, "invalidated": 0, "still_open": 0}
    assert cl.get("/api/strategy/signals?symbol=BTCUSDT&tf=15").get_json()["signals"][0]["status"] == "confirmed"
    # diagnose: every row explains itself
    api.fetch_klines = lambda s, tf, limit=100, end_ms=None: history() + [K(7, 100, 103.5, 99.9, 103, closed=False)]
    d = cl.get("/api/strategy/diagnose?setup_id=aasc_setup1&symbol=BTCUSDT&tf=15&bars=50").get_json()
    last = d["rows"][-1]
    assert last["forming"] and last["status"] == "rejected" and any("D >=" in x for x in last["bullish"]["failed"])
    assert "band" in last["bullish"] and last["slope"] == "bullish"
    # backtest: both profiles are reported on the same signals, long history is closed candles only
    prices = [100 + (i % 13) * 0.5 for i in range(300)]
    hist = [K(i, p, p + 1, p - 1, p + .2) for i, p in enumerate(prices)]
    hist[250] = K(250, 100, 103.5, 95.5, 103)
    api.fetch_history = lambda s, tf, bars: hist
    bt = cl.post("/api/strategy/backtest", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, bars=300)).get_json()
    assert set(bt["profiles"]) == {"R_LADDER", "SMA7_TOUCH"} and bt["candles"] == 300 and "Potential" in bt["note"]
    assert bt["profiles"]["R_LADDER"]["signals"] == bt["profiles"]["SMA7_TOUCH"]["signals"]
    bad = cl.post("/api/strategy/backtest", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=5, bars=300))
    assert bad.status_code == 400 and "runs only on" in bad.get_json()["error"]


def test_edit_validation_roundtrip():
    fresh_db()
    app = Flask(__name__)
    app.register_blueprint(api.st_bp)
    cl = app.test_client()
    p = cl.get("/api/strategy/setup/aasc_setup1").get_json()["params"]
    p["geometry"]["dominant_body_ratio"] = 2.0
    p["geometry"]["max_minor_wick_ratio"] = 0.3
    ok = cl.put("/api/strategy/setup/aasc_setup1", json=dict(params=p)).get_json()
    assert ok["params"]["geometry"]["dominant_body_ratio"] == 2.0 and ok["params"]["geometry"]["max_minor_wick_ratio"] == 0.3
    p["exit"]["ladder"] = [[2, 70], [4, 50]]
    assert "100" in cl.put("/api/strategy/setup/aasc_setup1", json=dict(params=p)).get_json()["error"]
    reset = cl.delete("/api/strategy/setup/aasc_setup1").get_json()
    assert reset["params"] == eng.default_params("aasc_setup1")


def make_client():
    app = Flask(__name__)
    app.register_blueprint(api.st_bp)
    return app.test_client()


def test_notes_are_keyed_by_candle_and_survive_reruns():
    fresh_db()
    no_costs()
    cl = make_client()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)], setups())
    t = T0 + 7 * STEP
    ok = cl.post("/api/strategy/notes", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, t=t, verdict="invalid", note="wick too short | really")).get_json()
    assert ok["ok"]
    sig = cl.get("/api/strategy/signals?symbol=BTCUSDT&tf=15").get_json()["signals"][0]
    assert sig["verdict"] == "invalid" and "wick" in sig["note"] and sig["details"]["candle"]["h"] == 103.5
    # a backtest over the same candle shows the same note, and re-running it keeps the note
    hist = history() + [K(7, *SETUP_CANDLE)] + [K(8 + i, 103, 104, 102, 103) for i in range(5)]
    api.fetch_history = lambda s, tf, bars: hist
    for _ in range(2):
        bt = cl.post("/api/strategy/backtest", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, bars=100)).get_json()
        assert bt["signals"] and bt["signals"][0]["verdict"] == "invalid"
    # a note on a candle that is not a signal ("missed") is stored too and can be listed
    cl.post("/api/strategy/notes", json=dict(setup_id="aasc_setup1", symbol="ETHUSDT", tf=60, t=T0, verdict="missed", note="clear pin bar", candle={"o": 1, "h": 2, "l": 0.5, "c": 1.1}))
    assert len(cl.get("/api/strategy/notes?setup_id=aasc_setup1").get_json()["notes"]) == 2
    assert cl.post("/api/strategy/notes", json=dict(setup_id="aasc_setup1", symbol="ETHUSDT", tf=60, t=T0, verdict="bogus")).status_code == 400
    cl.post("/api/strategy/notes", json=dict(setup_id="aasc_setup1", symbol="ETHUSDT", tf=60, t=T0, verdict="", note=""))      # empty = delete
    assert len(cl.get("/api/strategy/notes?setup_id=aasc_setup1").get_json()["notes"]) == 1


def test_analysis_log_every_n_signals_contains_everything_needed_for_an_ai_chat():
    fresh_db()
    no_costs()
    api.LOG_DIR = Path(tempfile.mkdtemp())
    cl = make_client()
    p = cl.get("/api/strategy/setup/aasc_setup1").get_json()["params"]
    p["costs"] = {"fee_in_pct": 0.0, "fee_out_pct": 0.0, "slippage_pct": 0.0}
    p["log"]["every_signals"] = 2
    assert cl.put("/api/strategy/setup/aasc_setup1", json=dict(params=p)).status_code == 200
    cs = history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)]
    api.process_pair("BTCUSDT", 15, cs, setups())
    assert api.maybe_write_logs() == []                                  # one signal only -> no log yet
    api.process_pair("ETHUSDT", 15, cs, setups())
    cl.post("/api/strategy/notes", json=dict(setup_id="aasc_setup1", symbol="ETHUSDT", tf=15, t=T0 + 7 * STEP, verdict="valid", note="textbook pin bar"))
    names = api.maybe_write_logs()
    assert len(names) == 1 and api.maybe_write_logs() == []              # exactly once per batch
    text = (api.LOG_DIR / names[0]).read_text(encoding="utf-8")
    for needle in ("## Parameters", "dominant_body_ratio", "## Rules in plain words", "## Signals (newest first)", "BTCUSDT", "ETHUSDT",
                   "textbook pin bar", "Verdicts vs results", "2 signals in this log", "net R"):
        assert needle in text, needle
    listing = cl.get("/api/strategy/logs").get_json()["logs"]
    assert listing[0]["name"] == names[0] and cl.get("/api/strategy/logs/" + names[0]).status_code == 200
    assert cl.get("/api/strategy/logs/..%2Fsecret.md").status_code == 404 and cl.get("/api/strategy/logs/x.txt").status_code == 404
    made = cl.post("/api/strategy/logs/make", json=dict(setup_id="aasc_setup1", mode="offline", limit=10)).get_json()
    assert made["name"].endswith(".md")
    cl.delete("/api/strategy/signals?setup_id=aasc_setup1&mode=offline")
    assert api.get_meta("log_count:aasc_setup1") is None                 # clearing the results restarts the counter


def test_preview_shows_effect_of_unsaved_parameters():
    fresh_db()
    cl = make_client()
    api.fetch_klines = lambda s, tf, limit=100, end_ms=None: history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)]
    p = cl.get("/api/strategy/setup/aasc_setup1").get_json()["params"]
    r = cl.post("/api/strategy/preview", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, bars=50, params=p)).get_json()
    assert r["qualified"] == r["saved_qualified"] == 1 and r["added"] == r["removed"] == 0
    p["geometry"]["dominant_body_ratio"] = 5.0                           # stricter than the saved 1.5 -> the candle drops out
    r = cl.post("/api/strategy/preview", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, bars=50, params=p)).get_json()
    assert r["qualified"] == 0 and r["saved_qualified"] == 1 and r["removed"] == 1
    assert [c["old"]["d"] for c in r["candles"] if c["old"]] == ["bullish"] and all(c["new"] is None for c in r["candles"])
    p["sma_period"] = 1
    assert cl.post("/api/strategy/preview", json=dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, params=p)).status_code == 400


def test_migration_v2_to_v3_hides_old_results_and_switches_saved_params_to_the_current_stop_rule():
    path = fresh_db()
    api.init_db()
    c = api.db()
    with c:
        c.execute("UPDATE meta SET v='2' WHERE k='schema_ver'")
        p = eng.default_params("aasc_setup1")
        p["stop"] = {"model": "AASC_RANGE_STOP", "range_mult": 1.1}
        p["exit"]["ladder"] = [[2.5, 40], [4, 30], [7, 20]]
        c.execute("INSERT OR REPLACE INTO setup_params VALUES ('aasc_setup1', ?)", (api.json.dumps(p),))
        c.execute("INSERT INTO signals (setup_id,mode,symbol,tf,t,direction,entry,stop,result,ver,status) VALUES ('aasc_setup1','backtest','BTCUSDT',15,5,'bullish',1,0.5,'stop',2,'confirmed')")
    c.close()
    api._ready = False
    api.init_db()
    c = api.db()
    assert c.execute("SELECT COUNT(*) FROM signals WHERE setup_id='aasc_setup1@v2'").fetchone()[0] == 1       # kept under another id, hidden
    c.close()
    assert api.query_signals("aasc_setup1", "backtest") == []
    got = api.get_params("aasc_setup1")
    assert got["stop"]["model"] == "CANDLE_EXTREME" and got["exit"]["ladder"] == [[2.5, 40], [4, 30], [7, 20]]     # only the stop rule changed


def test_a_trade_keeps_the_parameters_it_was_opened_with():
    fresh_db()
    no_costs()
    cl = make_client()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)], setups())
    first = rows()[0]
    pid = first["details"]["params_id"]
    p = cl.get("/api/strategy/setup/aasc_setup1").get_json()["params"]
    p["exit"]["ladder"] = [[1, 50]]                                     # the owner edits the ladder while the trade is still open
    p["costs"] = {"fee_in_pct": 1.0, "fee_out_pct": 1.0, "slippage_pct": 1.0}
    cl.put("/api/strategy/setup/aasc_setup1", json=dict(params=p))
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 104, 103, 103.8), K(9, 103.8, 135.9, 103.8, 135.0), K(10, 135, 136, 134, 135, closed=False)], setups())
    r = rows()[0]
    assert r["details"]["params_id"] == pid and r["fill"] == 103.5                  # old costs (none) and old fill, not the edited 1% slippage
    ledger = api.signals_by_ids([r["id"]])[0]["details"]
    assert r["result"] == "open" and ledger["targets"][0]["price"] == 103.5 + 2 * 8 and ledger["targets"][0]["hit_t"] is not None   # old ladder (2R), not the edited 1R
    assert api.get_param_set(pid)["exit"]["ladder"] == [[2.0, 40.0], [4.0, 30.0], [7.0, 20.0]] and api.params_id(api.get_params("aasc_setup1")) != pid


def test_trade_ledger_is_stored_served_on_demand_and_kept_out_of_lists():
    fresh_db()
    no_costs()
    cl = make_client()
    api.process_pair("BTCUSDT", 15, history() + [K(7, *SETUP_CANDLE), K(8, 103, 103.4, 102.9, 103.2, closed=False)], setups())      # the setup candle is confirmed first
    cs = history() + [K(7, *SETUP_CANDLE), K(8, 103, 104, 103, 103.8), K(9, 103.8, 135.9, 103.8, 135.0), K(10, 135, 136, 80, 90), K(11, 90, 91, 89, 90, closed=False)]
    api.process_pair("BTCUSDT", 15, cs, setups())
    light = cl.get("/api/strategy/signals?symbol=BTCUSDT&tf=15").get_json()["signals"][0]
    assert light["has_ledger"] and "events" not in light["details"] and "targets" not in light["details"]
    full = cl.get("/api/strategy/trades?ids=%d" % light["id"]).get_json()["trades"][0]["details"]
    kinds = [e["type"] for e in full["events"]]
    assert kinds[:3] == ["signal", "trigger", "fill"] and "target" in kinds and kinds[-1] in ("stop", "breakeven_stop")
    assert full["stop_history"][0]["kind"] == "initial" and full["stop_history"][0]["price"] == 95.5
    assert full["targets"][0]["hit_t"] is not None and full["policy"].startswith("stop_first")
    assert cl.get("/api/strategy/signals?symbol=BTCUSDT&tf=15&full=1").get_json()["signals"][0]["details"]["events"]
    assert cl.get("/api/strategy/trades?ids=abc").status_code == 400


def test_audit_rebuilds_one_trade_on_real_candles_with_overridden_parameters():
    fresh_db()
    no_costs()
    cl = make_client()
    cs = history() + [K(7, *SETUP_CANDLE), K(8, 103, 104, 103, 103.8), K(9, 103.8, 135.9, 103.8, 135.0), K(10, 135, 136, 80, 90)]
    cs += [K(11 + n, 90, 91, 89, 90) for n in range(6)]
    api.fetch_klines = lambda s, tf, limit=100, end_ms=None: cs
    body = dict(setup_id="aasc_setup1", symbol="BTCUSDT", tf=15, t=T0 + 7 * STEP)
    a = cl.post("/api/strategy/audit", json=body).get_json()
    b = cl.post("/api/strategy/audit", json={**body, "params": {"stop": {"model": "AASC_RANGE_STOP"}}}).get_json()
    assert a["qualified"] and b["qualified"] and a["signal"]["stop"] == 95.5 and b["signal"]["stop"] == 95.5 - 8
    assert a["params_id"] != b["params_id"] and a["trade"]["risk"] == 8 and b["trade"]["risk"] == 16        # R follows the stop model
    assert [e["type"] for e in a["trade"]["events"]][:3] == ["signal", "trigger", "fill"] and a["candles"]
    nq = cl.post("/api/strategy/audit", json={**body, "t": T0 + 3 * STEP}).get_json()
    assert nq["qualified"] is False and nq["evaluation"]["bullish"]["failed"]
    assert cl.post("/api/strategy/audit", json={**body, "t": 5}).status_code == 404
    assert cl.post("/api/strategy/audit", json={**body, "params": {"stop": {"model": "nope"}}}).status_code == 400
    assert api.query_signals("aasc_setup1", "all") == []                  # auditing never writes results


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for name, fn in tests:
        fn()
        print("ok  ", name)
    print(f"\n{len(tests)} tests passed")
