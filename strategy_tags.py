"""
AASC candle tags (a / b / c / d) - the author's hand-made labels that are exported to an AI chat to tune the detector.

  a  an AASC candle and its trade reached the target
  b  an AASC setup candle whose trade did NOT reach the target
  c  NOT an AASC candle (the author writes the reasons in a text box)
  d  a VALID AASC candle that the program did NOT detect (picked by hand on the chart)

Storage: table `tags` in strategy.db (one row per setup + asset + timeframe + candle) AND a mirror file
strategy_tags/<setup>_tags.jsonl (one JSON object per line, rewritten after every change).
Every tag stores the candle, the program's own explanation of that candle (`eng.evaluate`: B / U / D / R, SMA7, which rules
failed for each direction), what the program says about it (detected or not), the stored signal / trade result, and the id of the
parameter set the rules were evaluated with.  The existing note of the candle (notes table, used by the chart markers and the AI
logs) is kept in sync: a,b -> valid, c -> invalid, d -> missed.

When `threshold` (default 200) new tags have been added since the last export the chart tells the author to export them.
Export = a Markdown file that starts with instructions for the AI (find the strategy in AI_CONTEXT.md of the repository, study the
tagged candles, fix what is programmed wrong, send back the rewritten file and the new error rate) followed by the data.

Register in main.py:   from strategy_tags import tg_bp   +   app.register_blueprint(tg_bp)
"""
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, Response, jsonify, request

import strategy_api as sapi
import strategy_engine as eng

tg_bp = Blueprint("strategy_tags", __name__)

TAG_DIR = Path(__file__).with_name("strategy_tags")
DEFAULT_SETUP = "aasc_setup1"
DEFAULT_THRESHOLD = 200
REPO_URL = "https://github.com/spinoza-netizen/Crypto-flow"
TAGS = ("a", "b", "c", "d")
TAG_TEXT = {
    "a": "AASC candle and its trade reached the target",
    "b": "AASC setup candle, but its trade did NOT reach the target",
    "c": "NOT an AASC candle (the reason is written by the author)",
    "d": "VALID AASC candle that the program did NOT detect (marked by hand)",
}
TAG_VERDICT = {"a": "valid", "b": "valid", "c": "invalid", "d": "missed"}     # kept in the notes table for the chart markers / AI logs
SYMBOL_RE = sapi.SYMBOL_RE

_ready_for = None


def _db():
    """strategy.db connection with the `tags` table created (checked again when the database file changes, e.g. in tests)."""
    global _ready_for
    c = sapi.db()
    if _ready_for != str(sapi.DB_PATH):
        with c:
            c.execute("""CREATE TABLE IF NOT EXISTS tags (setup_id TEXT NOT NULL, symbol TEXT NOT NULL, tf INTEGER NOT NULL, t INTEGER NOT NULL,
                tag TEXT NOT NULL, reason TEXT, params_id TEXT, record TEXT, created_ts INTEGER, updated_ts INTEGER,
                PRIMARY KEY (setup_id, symbol, tf, t))""")
        _ready_for = str(sapi.DB_PATH)
    return c


def _err(msg, code=400):
    return jsonify({"error": msg}), code


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M") if ms else "-"


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


# ------------------------------------------------------------- record building

def _signal_row(c, setup_id, symbol, tf, t):
    rows = c.execute("SELECT * FROM signals WHERE setup_id=? AND symbol=? AND tf=? AND t=? AND ver=? "
                     "ORDER BY CASE mode WHEN 'offline' THEN 0 ELSE 1 END", (setup_id, symbol, tf, t, eng.SPEC_VERSION)).fetchall()
    return rows[0] if rows else None


def _signal_summary(r):
    d = json.loads(r["details"] or "{}")
    tg = d.get("targets") or []
    return {"mode": r["mode"], "status": r["status"], "direction": r["direction"], "variant": r["variant"],
            "trigger": r["entry"], "stop": r["stop"], "fill": r["fill"], "result": r["result"], "net_r": r["r"],
            "mfe_r": r["mfe_r"], "mae_r": r["mae_r"], "bars": r["bars"],
            "targets_hit": sum(1 for x in tg if x.get("hit_t")) if tg else None, "targets_total": len(tg) or None,
            "params_id": d.get("params_id"), "history": [h.get("status") for h in d.get("history", [])]}


def _eval_part(ev, d):
    e = ev[d]
    return {"ok": e["ok"], "geometry_ok": e["geometry_ok"], "sma_ok": e["sma_ok"], "failed": e["failed"]}


def _diagnose(params, symbol, tf, t, client_candle):
    """What the program thinks of this candle (re-evaluated now with `params`). Never raises: a network failure only
    means the explanation comes from the candle the chart sent."""
    try:
        candles = sapi.fetch_klines(symbol, tf, params["sma_period"] + 4, t + 1)
        i = next((n for n, k in enumerate(candles) if k["t"] == t), None)
        if i is None:
            raise ValueError("candle is not in the downloaded window")
        closed = candles[i].get("closed", True)
        ev, prev = eng.evaluate(params, candles, i), (eng.evaluate(params, candles, i - 1) if i >= 1 else None)
        sig = eng.detect(params, candles, i, "confirmed" if closed else "potential")
        m = ev["metrics"]
        rng = m["R"] or 0
        diag = {"source": "binance", "closed": bool(closed),
                "candle": {k: candles[i][k] for k in ("o", "h", "l", "c")},
                "B": m["B"], "U": m["U"], "D": m["D"], "R": m["R"],
                "body_to_range": (m["B"] / rng) if rng else None, "upper_to_range": (m["U"] / rng) if rng else None,
                "lower_to_range": (m["D"] / rng) if rng else None,
                "sma7": ev["sma"]["now"], "sma7_prev": ev["sma"]["prev"], "sma7_slope": ev["sma"]["slope"],
                "bullish": _eval_part(ev, "bullish"), "bearish": _eval_part(ev, "bearish"),
                "previous_candle_qualifies": {d: bool(prev and prev[d]["ok"]) for d in eng.DIRECTIONS}}
        program = {"detects": bool(sig), "direction": sig["direction"] if sig else None, "variant": sig["variant"] if sig else None}
        return diag, program
    except Exception as error:                                                    # FeedError, bad window, ...
        k = client_candle
        diag = {"source": "chart", "error": str(error)[:200], "candle": k}
        if k:
            m = eng.metrics(k)
            diag.update({"B": m["B"], "U": m["U"], "D": m["D"], "R": m["R"]})
        return diag, {"detects": None, "direction": None, "variant": None}


def _client_candle(b):
    k = b.get("candle")
    if not isinstance(k, dict):
        return None
    out = {x: _num(k.get(x)) for x in ("o", "h", "l", "c")}
    return out if all(v is not None for v in out.values()) else None


def build_record(setup_id, symbol, tf, t, tag, reason, client_candle=None):
    c = _db()
    try:
        row = _signal_row(c, setup_id, symbol, tf, t)
    finally:
        c.close()
    own = sapi.get_param_set((json.loads(row["details"] or "{}")).get("params_id")) if row else None
    params = own or sapi.get_params(setup_id)                                       # a signal is judged with the rules that made it
    pid = sapi.snap_params(params)
    diag, program = _diagnose(params, symbol, tf, t, client_candle)
    return {"id": f"{symbol}|{tf}|{t}", "setup_id": setup_id, "symbol": symbol, "tf": tf, "tf_name": eng.TIMEFRAMES.get(tf, str(tf)),
            "t": t, "time_utc": _iso(t), "tag": tag, "tag_meaning": TAG_TEXT[tag], "reason": reason, "params_id": pid,
            "program": program, "diagnose": diag, "signal": _signal_summary(row) if row else None, "saved_ts": int(time.time())}


# ------------------------------------------------------------------ storage

def _all(c, setup_id):
    out = []
    for r in c.execute("SELECT * FROM tags WHERE setup_id=? ORDER BY t", (setup_id,)):
        rec = json.loads(r["record"] or "{}")
        rec.update({"tag": r["tag"], "reason": r["reason"] or "", "symbol": r["symbol"], "tf": r["tf"], "t": r["t"]})
        out.append(rec)
    return out


def _write_file(setup_id):
    TAG_DIR.mkdir(exist_ok=True)
    c = _db()
    try:
        rows = _all(c, setup_id)
    finally:
        c.close()
    path = TAG_DIR / f"{setup_id}_tags.jsonl"
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(path)
    return path


def _counts(c, setup_id):
    n = {t: 0 for t in TAGS}
    for r in c.execute("SELECT tag, COUNT(*) AS n FROM tags WHERE setup_id=? GROUP BY tag", (setup_id,)):
        if r["tag"] in n:
            n[r["tag"]] = r["n"]
    return n


def status(setup_id):
    c = _db()
    try:
        counts = _counts(c, setup_id)
    finally:
        c.close()
    total = sum(counts.values())
    exported = min(int(sapi.get_meta(f"tags_exported:{setup_id}", "0")), total)
    thr = int(sapi.get_meta(f"tags_threshold:{setup_id}", str(DEFAULT_THRESHOLD)))
    since = total - exported
    return {"setup_id": setup_id, "counts": counts, "total": total, "exported_at_count": exported, "since_export": since,
            "threshold": thr, "due": since >= thr, "file": str(TAG_DIR / f"{setup_id}_tags.jsonl")}


def _setup_id():
    sid = request.values.get("setup_id") or (request.get_json(silent=True) or {}).get("setup_id") or DEFAULT_SETUP
    return sid if sid in eng.all_setups() else None


@tg_bp.route("/api/strategy/tags", methods=["GET", "POST"])
def api_tags():
    """GET ?setup_id&symbol&tf -> [{t, tag, reason}] (for the letters drawn on the chart).
    POST {setup_id, symbol, tf, t, tag: a|b|c|d | '' (= remove), reason, candle?} -> saves, returns the new status."""
    if request.method == "GET":
        sid = _setup_id()
        if not sid:
            return _err("unknown setup_id")
        sql, args = "SELECT t, tag, reason, symbol, tf FROM tags WHERE setup_id=?", [sid]
        for col, val in (("symbol", request.args.get("symbol")), ("tf", request.args.get("tf", type=int))):
            if val not in (None, ""):
                sql += f" AND {col}=?"
                args.append(val)
        c = _db()
        try:
            rows = [dict(r) for r in c.execute(sql + " ORDER BY t DESC LIMIT 2000", args)]
        finally:
            c.close()
        return jsonify({"tags": rows})
    b = request.get_json(silent=True) or {}
    sid = b.get("setup_id") or DEFAULT_SETUP
    symbol = str(b.get("symbol", "")).upper().strip()
    try:
        tf, t = int(b.get("tf")), int(b.get("t"))
    except (TypeError, ValueError):
        return _err("tf and t (candle open time, ms) are required")
    tag = str(b.get("tag") or "").lower()
    if sid not in eng.all_setups() or not SYMBOL_RE.match(symbol) or tf not in eng.TIMEFRAMES:
        return _err("setup_id, symbol (e.g. BTCUSDT) and tf (minutes) are required")
    if tag not in TAGS + ("",):
        return _err("tag must be one of: a, b, c, d (or empty to remove)")
    reason = str(b.get("reason") or "").strip()[:4000]
    cc = _client_candle(b)
    if tag == "":
        c = _db()
        try:
            with c:
                c.execute("DELETE FROM tags WHERE setup_id=? AND symbol=? AND tf=? AND t=?", (sid, symbol, tf, t))
        finally:
            c.close()
        old = next((n for n in sapi.get_notes(sid, symbol, tf, 5000) if n["t"] == t), None)
        if old and re.match(r"^\[[abcd]\]", old.get("note") or ""):              # only a note that this feature wrote
            sapi.save_note(sid, symbol, tf, t, None, None)
    else:
        rec = build_record(sid, symbol, tf, t, tag, reason, cc)
        now = int(time.time())
        c = _db()
        try:
            with c:
                c.execute("INSERT INTO tags (setup_id,symbol,tf,t,tag,reason,params_id,record,created_ts,updated_ts) VALUES (?,?,?,?,?,?,?,?,?,?) "
                          "ON CONFLICT(setup_id,symbol,tf,t) DO UPDATE SET tag=excluded.tag, reason=excluded.reason, params_id=excluded.params_id, "
                          "record=excluded.record, updated_ts=excluded.updated_ts",
                          (sid, symbol, tf, t, tag, reason, rec["params_id"], json.dumps(rec, ensure_ascii=False), now, now))
        finally:
            c.close()
        k = cc or rec["diagnose"].get("candle")
        sapi.save_note(sid, symbol, tf, t, TAG_VERDICT[tag], f"[{tag}] {reason}".strip(), k if isinstance(k, dict) else None)
    _write_file(sid)
    return jsonify({"ok": True, "status": status(sid)})


@tg_bp.route("/api/strategy/tags/status")
def api_tags_status():
    sid = _setup_id()
    return jsonify(status(sid)) if sid else _err("unknown setup_id")


@tg_bp.route("/api/strategy/tags/config", methods=["POST"])
def api_tags_config():
    b = request.get_json(silent=True) or {}
    sid = b.get("setup_id") or DEFAULT_SETUP
    try:
        thr = int(b.get("threshold"))
    except (TypeError, ValueError):
        return _err("threshold must be a whole number")
    if sid not in eng.all_setups() or not 5 <= thr <= 100000:
        return _err("setup_id is required and threshold must be between 5 and 100000")
    sapi.set_meta(f"tags_threshold:{sid}", thr)
    return jsonify(status(sid))


# ------------------------------------------------------------------- export

def _confusion(recs):
    """How the program's own answer compares with the author's tag (using the answer stored when the tag was made)."""
    n = {"a_detected": 0, "b_detected": 0, "ab_missed": 0, "c_rejected": 0, "c_detected": 0, "d_missed": 0, "d_detected_now": 0, "unknown": 0}
    for r in recs:
        det, tag = (r.get("program") or {}).get("detects"), r["tag"]
        if det is None:
            n["unknown"] += 1
        elif tag in ("a", "b"):
            n[f"{tag}_detected" if det else "ab_missed"] += 1
        elif tag == "c":
            n["c_detected" if det else "c_rejected"] += 1
        elif tag == "d":
            n["d_detected_now" if det else "d_missed"] += 1
    fp, fn = n["c_detected"], n["ab_missed"] + n["d_missed"]
    judged = len(recs) - n["unknown"]
    n.update(false_positives=fp, false_negatives=fn, judged=judged, error_rate_pct=round((fp + fn) / judged * 100, 1) if judged else None)
    return n


def _round(x):
    """10 significant digits: removes float noise such as 0.09999999999999432 from the export (saves the AI's tokens)."""
    if isinstance(x, float):
        return float(f"{x:.10g}")
    if isinstance(x, dict):
        return {k: _round(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_round(v) for v in x]
    return x


def _row_line(i, r):
    dg, pg, sg = r.get("diagnose") or {}, r.get("program") or {}, r.get("signal") or {}
    says = "not detected" if pg.get("detects") is False else "unknown" if pg.get("detects") is None else f"{pg.get('direction')} {pg.get('variant')}"
    o = {"n": i, "tag": r["tag"], "asset": r["symbol"], "tf": r.get("tf_name"), "time_utc": r.get("time_utc"), "reason": r.get("reason") or "",
         "program_says": says, "candle": dg.get("candle"), "B": dg.get("B"), "U": dg.get("U"), "D": dg.get("D"), "R": dg.get("R"),
         "body_to_range": dg.get("body_to_range"), "upper_to_range": dg.get("upper_to_range"), "lower_to_range": dg.get("lower_to_range"),
         "sma7": dg.get("sma7"), "sma7_prev": dg.get("sma7_prev"), "sma7_slope": dg.get("sma7_slope"),
         "bullish": dg.get("bullish"), "bearish": dg.get("bearish"), "previous_candle_qualifies": dg.get("previous_candle_qualifies"),
         "closed": dg.get("closed"), "data_source": dg.get("source"),
         "trade": ({k: sg.get(k) for k in ("status", "direction", "variant", "result", "net_r", "mfe_r", "mae_r", "targets_hit", "targets_total", "trigger", "stop", "fill")} if sg else None),
         "params_id": r.get("params_id")}
    return json.dumps(_round({k: v for k, v in o.items() if v is not None}), ensure_ascii=False, separators=(",", ":"))


def build_export(setup_id):
    setup = eng.all_setups()[setup_id]
    c = _db()
    try:
        recs = _all(c, setup_id)
    finally:
        c.close()
    counts, cf = {t: sum(1 for r in recs if r["tag"] == t) for t in TAGS}, _confusion(recs)
    out = [f"# {setup['name']} - tagged candles for AI review", "",
           f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC · setup `{setup_id}` · rule version {eng.SPEC_VERSION} · "
           f"{len(recs)} tagged candles (a: {counts['a']}, b: {counts['b']}, c: {counts['c']}, d: {counts['d']})", "",
           "## Instructions for the AI (read this first)", "",
           f"The author labelled candles of the strategy **{setup['name']}** by hand. Your job is to make the program recognise this "
           "strategy more accurately. The author writes in Persian; code, UI texts and files are English.", "",
           f"1. **Find the strategy in the project memory.** Open the repository {REPO_URL}, read `AI_CONTEXT.md`: first the revision log "
           "and section 9 (Development Rules), then every part about AASC (sections 14, 16, 17, 28 and 29 where alarms are involved), "
           "then `strategy_engine.py` (and `strategy_api.py` / `aasc_alerts.py` only where needed). Those texts are the intended behaviour. "
           "Priority when they disagree: latest explicit instructions > current formulas > older documents > marked assumptions.",
           "2. **Study the labelled candles below** (section *Labelled candles*). Each row has the OHLC, B / U / D / R, SMA7 now and previous, "
           "the result of every rule for both directions (`failed` lists the rules the program rejected the candle with), what the program says, "
           "the trade result when a signal exists, and the author's reason text.",
           "3. **Find where the strategy is not programmed correctly**: (a) implementation bugs or a wrong reading of a rule; (b) thresholds that are "
           "too strict or too loose; (c) conditions that are missing - the author's reasons of tags `c` and `d` usually point to them. "
           "For every change say which tagged candles it fixes, which ones it could break, and whether it is a bug fix or a rule / threshold choice. "
           "Choices must stay parameters (`None` = off), as in the repository.",
           "4. **Do not fit blindly to a few samples.** Fix implementation errors first; propose parameter changes only with the evidence from the rows, "
           "and say how many more tags you would need to be sure.",
           "5. **Deliver the corrected files, rewritten completely** (not diffs): at least `strategy_engine.py`, plus any other file you had to change. "
           "Bump `SPEC_VERSION` if the detection rules change, keep every existing test passing (`python test_strategy_engine.py`, `python test_strategy_api.py`), "
           "add regression tests built from the labelled candles, and add a short change description in the style of `AI_CONTEXT.md`.",
           "6. **Report the error rate before and after** on the labelled candles: false positives (tag c detected), false negatives (tags a, b, d not detected), "
           "error rate = (false positives + false negatives) / judged candles. The baseline of the current program is in the table below; recompute it "
           "for your corrected rules from the numbers in the rows (for twin candles use `previous_candle_qualifies`). Say clearly what you could not verify "
           "(no browser, no live Binance data).",
           "7. Do not change anything that is unrelated to the detection of this strategy and respect the owner rules of section 9 of `AI_CONTEXT.md`.", "",
           "## Tag legend", ""] + [f"- **{t}** - {TAG_TEXT[t]}" for t in TAGS] + [
           "", "## The program's answers versus the author's tags (baseline)", "",
           "| measure | count |", "|---|---|",
           f"| a: detected by the program (correct) | {cf['a_detected']} |", f"| b: detected by the program (correct) | {cf['b_detected']} |",
           f"| a / b: NOT detected (false negative) | {cf['ab_missed']} |", f"| c: rejected by the program (correct) | {cf['c_rejected']} |",
           f"| c: detected by the program (false positive) | {cf['c_detected']} |", f"| d: not detected (false negative) | {cf['d_missed']} |",
           f"| d: detected when tagged (parameters changed since) | {cf['d_detected_now']} |", f"| answer unknown (no market data at tagging time) | {cf['unknown']} |",
           f"| **error rate** = (false positives {cf['false_positives']} + false negatives {cf['false_negatives']}) / {cf['judged']} judged | "
           f"**{'-' if cf['error_rate_pct'] is None else str(cf['error_rate_pct']) + '%'}** |", ""]
    ids = sorted({r.get("params_id") for r in recs if r.get("params_id")})
    out += ["## Parameter sets the rows were evaluated with", ""]
    for pid in ids:
        ps = sapi.get_param_set(pid)
        out += [f"### `{pid}` ({sum(1 for r in recs if r.get('params_id') == pid)} rows)", ""]
        if ps:
            out += [f"- **{k}**: {v}" for k, v in eng.describe(ps)] + ["", "```json", json.dumps(ps), "```", ""]
        else:
            out += ["(parameters of this set are no longer stored)", ""]
    out += ["## Labelled candles (one JSON object per line)", "", "```jsonl"]
    out += [_row_line(i, r) for i, r in enumerate(recs, 1)] + ["```", ""]
    return "\n".join(out), len(recs)


@tg_bp.route("/api/strategy/tags/export")
def api_tags_export():
    """Markdown file (AI instructions + parameters + every tagged candle). Marks the tags as exported (?mark=0 keeps the counter)."""
    sid = _setup_id()
    if not sid:
        return _err("unknown setup_id")
    text, n = build_export(sid)
    if not n:
        return _err("no tagged candles yet")
    name = f"{sid}_tags_{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    try:
        sapi.LOG_DIR.mkdir(exist_ok=True)
        (sapi.LOG_DIR / name).write_text(text, encoding="utf-8")
    except OSError:
        pass
    if request.args.get("mark", "1") != "0":
        sapi.set_meta(f"tags_exported:{sid}", n)
    return Response(text, mimetype="text/markdown", headers={"Content-Disposition": f'attachment; filename="{name}"'})
