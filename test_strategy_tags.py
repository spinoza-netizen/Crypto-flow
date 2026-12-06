"""Tests of strategy_tags.py (AASC candle tags a / b / c / d).  Run:  python test_strategy_tags.py
No network and no real database: Binance is replaced by a synthetic series, strategy.db / strategy_tags/ / strategy_logs/ live in a temp dir."""
import json
import tempfile
import unittest
from pathlib import Path

import strategy_api as sapi
import strategy_engine as eng
import strategy_tags as tg
from flask import Flask

T0, TF_MS, SYM, TF = 1_790_000_000_000, 15 * 60_000, "BTCUSDT", 15
HAMMER, PLAIN = 25, 10                      # candle indexes: a bullish AASC candle / an ordinary one


def make_candles():
    out = []
    for i in range(40):
        px = 100 + i * 0.2                  # steady rise -> SMA7 rising
        o, c = px, px + 0.1
        h, l = c + 0.05, o - 0.05
        if i == HAMMER:                     # B = 0.1, U = 0.02, D = 0.8  ->  D >= 1.5 B and D > U, SMA7 below the body
            o, c, h, l = 105.0, 105.1, 105.12, 104.2
        out.append({"t": T0 + i * TF_MS, "o": o, "h": h, "l": l, "c": c, "v": 1.0, "closed": True})
    return out


CANDLES = make_candles()


def fake_klines(symbol, tf, limit=100, end_ms=None):
    rows = [k for k in CANDLES if end_ms is None or k["t"] <= end_ms]
    return rows[-limit:]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (sapi.DB_PATH, sapi.LOG_DIR, tg.TAG_DIR, sapi.fetch_klines, sapi._ready, tg._ready_for)
        sapi.DB_PATH, sapi.LOG_DIR, tg.TAG_DIR = root / "strategy.db", root / "strategy_logs", root / "strategy_tags"
        sapi._ready, tg._ready_for = False, None
        sapi.fetch_klines = fake_klines
        app = Flask(__name__)
        app.register_blueprint(tg.tg_bp)
        self.c = app.test_client()

    def tearDown(self):
        sapi.DB_PATH, sapi.LOG_DIR, tg.TAG_DIR, sapi.fetch_klines, sapi._ready, tg._ready_for = self.saved
        self.tmp.cleanup()

    def tag(self, idx, tag, reason="", **extra):
        body = {"setup_id": "aasc_setup1", "symbol": SYM, "tf": TF, "t": CANDLES[idx]["t"], "tag": tag, "reason": reason, **extra}
        return self.c.post("/api/strategy/tags", json=body)


class TagTests(Base):
    def test_candle_series_is_what_the_tests_assume(self):
        p = eng.default_params("aasc_setup1")
        self.assertIsNotNone(eng.detect(p, CANDLES, HAMMER))
        self.assertIsNone(eng.detect(p, CANDLES, PLAIN))

    def test_false_positive_tag_c_is_saved_with_the_programs_explanation(self):
        r = self.tag(HAMMER, "c", "the SMA7 is flat here, the candle sits inside a range")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"]["counts"]["c"], 1)
        rec = json.loads((tg.TAG_DIR / "aasc_setup1_tags.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue(rec["program"]["detects"])                                  # program said yes, author says no -> false positive
        self.assertEqual(rec["diagnose"]["source"], "binance")
        self.assertAlmostEqual(rec["diagnose"]["D"], 0.8, places=6)
        self.assertTrue(rec["diagnose"]["bullish"]["ok"])
        self.assertEqual(rec["reason"], "the SMA7 is flat here, the candle sits inside a range")
        note = sapi.get_notes("aasc_setup1", SYM, TF)[0]                           # chart markers / AI logs keep working
        self.assertEqual((note["verdict"], note["note"][:3]), ("invalid", "[c]"))

    def test_missed_candle_tag_d_records_why_the_program_rejected_it(self):
        r = self.tag(PLAIN, "d", "pin bar at support")
        self.assertEqual(r.status_code, 200)
        rec = json.loads((tg.TAG_DIR / "aasc_setup1_tags.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertFalse(rec["program"]["detects"])
        self.assertTrue(rec["diagnose"]["bullish"]["failed"])                       # the exact rules that rejected it
        self.assertEqual(sapi.get_notes("aasc_setup1", SYM, TF)[0]["verdict"], "missed")

    def test_signal_result_is_attached_to_tag_a_and_b(self):
        pid = sapi.snap_params(eng.default_params("aasc_setup1"))
        c = sapi.db()
        with c:
            c.execute("INSERT INTO signals (setup_id,mode,symbol,tf,t,direction,entry,stop,status,variant,result,r,mfe_r,mae_r,ver,details) "
                      "VALUES ('aasc_setup1','offline',?,?,?,'bullish',105.12,104.2,'confirmed','single','target',2.5,3.1,0.4,?,?)",
                      (SYM, TF, CANDLES[HAMMER]["t"], eng.SPEC_VERSION,
                       json.dumps({"params_id": pid, "history": [{"status": "potential"}, {"status": "confirmed"}],
                                   "targets": [{"r": 2, "hit_t": 1}, {"r": 4, "hit_t": None}]})))
        c.close()
        self.tag(HAMMER, "a", "clean pin bar, target reached")
        rec = json.loads((tg.TAG_DIR / "aasc_setup1_tags.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((rec["signal"]["result"], rec["signal"]["targets_hit"], rec["signal"]["targets_total"]), ("target", 1, 2))
        self.assertEqual(rec["params_id"], pid)
        self.assertEqual(rec["signal"]["history"], ["potential", "confirmed"])

    def test_no_market_data_still_saves_the_tag_using_the_candle_from_the_chart(self):
        def boom(*a, **k):
            raise sapi.FeedError("no network")
        sapi.fetch_klines = boom
        r = self.tag(PLAIN, "c", "range candle", candle={"o": 1, "h": 2, "l": 0.5, "c": 1.2})
        self.assertEqual(r.status_code, 200)
        rec = json.loads((tg.TAG_DIR / "aasc_setup1_tags.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["diagnose"]["source"], "chart")
        self.assertIsNone(rec["program"]["detects"])
        self.assertAlmostEqual(rec["diagnose"]["R"], 1.5)

    def test_retagging_updates_and_removing_deletes_only_the_note_it_wrote(self):
        self.tag(HAMMER, "b", "first")
        self.tag(HAMMER, "a", "second")
        st = self.c.get("/api/strategy/tags/status").get_json()
        self.assertEqual((st["counts"]["a"], st["counts"]["b"], st["total"]), (1, 0, 1))
        self.assertEqual(len(self.c.get(f"/api/strategy/tags?symbol={SYM}&tf={TF}").get_json()["tags"]), 1)
        self.tag(HAMMER, "")                                                        # remove the tag -> its auto note goes too
        self.assertEqual(self.c.get("/api/strategy/tags/status").get_json()["total"], 0)
        self.assertEqual(sapi.get_notes("aasc_setup1", SYM, TF), [])
        self.tag(PLAIN, "c", "x")
        sapi.save_note("aasc_setup1", SYM, TF, CANDLES[PLAIN]["t"], "unsure", "my own note")    # the author edits the note by hand
        self.tag(PLAIN, "")
        self.assertEqual(sapi.get_notes("aasc_setup1", SYM, TF)[0]["note"], "my own note")       # not an auto note: kept

    def test_validation(self):
        self.assertEqual(self.tag(HAMMER, "z").status_code, 400)
        self.assertEqual(self.c.post("/api/strategy/tags", json={"setup_id": "aasc_setup1", "symbol": "bad symbol!", "tf": TF, "t": 1, "tag": "a"}).status_code, 400)
        self.assertEqual(self.c.post("/api/strategy/tags", json={"setup_id": "nope", "symbol": SYM, "tf": TF, "t": 1, "tag": "a"}).status_code, 400)
        self.assertEqual(self.c.post("/api/strategy/tags/config", json={"threshold": 1}).status_code, 400)

    def test_counter_reaches_threshold_and_export_resets_it(self):
        self.assertEqual(self.c.post("/api/strategy/tags/config", json={"threshold": 5}).get_json()["threshold"], 5)
        for i, tag in enumerate(["a", "b", "c", "d", "c"]):
            self.tag(PLAIN + i, tag, f"reason {i}")
        st = self.c.get("/api/strategy/tags/status").get_json()
        self.assertTrue(st["due"])
        self.assertEqual((st["total"], st["since_export"]), (5, 5))
        self.assertEqual(self.c.get("/api/strategy/tags/export?mark=0").status_code, 200)
        self.assertTrue(self.c.get("/api/strategy/tags/status").get_json()["due"])  # mark=0 keeps the counter
        r = self.c.get("/api/strategy/tags/export")
        text = r.get_data(as_text=True)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        for needle in ("Instructions for the AI", "AI_CONTEXT.md", "Crypto-flow", "rewritten completely", "error rate", "Labelled candles",
                       "reason 3", '"tag":"d"', "program_says", "SPEC_VERSION"):
            self.assertIn(needle, text)
        after = self.c.get("/api/strategy/tags/status").get_json()
        self.assertEqual((after["since_export"], after["due"]), (0, False))
        self.assertTrue(list(sapi.LOG_DIR.glob("aasc_setup1_tags_*.md")))
        self.tag(PLAIN + 7, "c", "one more")                                        # a new tag after the export counts again
        self.assertEqual(self.c.get("/api/strategy/tags/status").get_json()["since_export"], 1)

    def test_export_confusion_numbers(self):
        self.tag(HAMMER, "c", "false positive")      # detected, author says no
        self.tag(PLAIN, "d", "false negative")       # not detected, author says yes
        self.tag(PLAIN + 1, "c", "true negative")    # not detected, author says no
        text, n = tg.build_export("aasc_setup1")
        self.assertEqual(n, 3)
        self.assertIn("false positives 1 + false negatives 1) / 3 judged", text)
        self.assertIn("**66.7%**", text)

    def test_empty_export_is_refused(self):
        self.assertEqual(self.c.get("/api/strategy/tags/export").status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
