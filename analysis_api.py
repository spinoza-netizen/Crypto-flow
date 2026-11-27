"""
Chart analyses API (SQLite analysis.db).

An analysis = what the owner wrote and drew on a chart about one symbol at one moment:
  id, symbol, tf, created_ts (publication time, ms), ended_ts (set by "End analysis"), status ('open' | 'ended'),
  title, text (the written analysis), items (JSON list of drawings, see ITEM_KINDS), last_edit_ts

Review (Analyses page): highlights = [{id, s, e, c, tag, note}] on the analysis text (character offsets s..e; c = g2 strong green,
g1 light green, r2 strong red, r1 light red = good / bad points), review = free notes (mistakes, inferences, what was good),
verdict = '' | 'right' | 'partly' | 'wrong', reviewed_ts.  A review reminder is due every REVIEW_EVERY_H hours after the
analysis was started (or last reviewed) for REVIEW_UNTIL_H hours (chart.html blinks in the right sidebar).
Editing the text of an analysis clears its highlights (offsets would be wrong).

Chart visibility (computed in chart.html from ended_ts): strong for 24 h after "End analysis", faint for another 24 h,
then hidden (the analysis stays here and is shown on the Analyses page).  Only Binance-style symbols (BTCUSDT, ...) are
accepted: no DEMO / CUSTOM / IDX:* charts.  Free-hand pen drawings are NOT allowed in analyses (owner decision).
"""
import json
import re
import sqlite3
import time
from pathlib import Path

from flask import Blueprint, jsonify, request

HERE = Path(__file__).parent
DB_PATH = HERE / "analysis.db"

ITEM_KINDS = ("arrow", "line", "box", "text")
MAX_ITEMS = 400
MAX_TEXT = 20000
MAX_ITEMS_JSON = 600_000
MAX_HIGHLIGHTS = 300
HL_COLORS = ("g2", "g1", "r2", "r1")
VERDICTS = ("", "right", "partly", "wrong")
REVIEW_EVERY_H = 6
REVIEW_UNTIL_H = 48
SYMBOL_RE = re.compile(r"^[A-Z0-9]{4,20}$")
BAD_SYMBOLS = ("DEMO", "CUSTOM")

an_bp = Blueprint("analysis", __name__)


def now_ms():
    return int(time.time() * 1000)


def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    c = conn()
    with c:
        c.execute("""CREATE TABLE IF NOT EXISTS analyses (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, tf TEXT, created_ts INTEGER NOT NULL,
            ended_ts INTEGER, status TEXT NOT NULL DEFAULT 'open', title TEXT DEFAULT '', text TEXT DEFAULT '',
            items TEXT DEFAULT '[]', last_edit_ts INTEGER)""")
        have = [r[1] for r in c.execute("PRAGMA table_info(analyses)")]
        for col, typ in (("highlights", "TEXT DEFAULT '[]'"), ("review", "TEXT DEFAULT ''"),
                         ("verdict", "TEXT DEFAULT ''"), ("reviewed_ts", "INTEGER")):
            if col not in have:
                c.execute(f"ALTER TABLE analyses ADD COLUMN {col} {typ}")
        c.execute("CREATE INDEX IF NOT EXISTS ix_an_symbol ON analyses(symbol, created_ts)")
    c.close()


def valid_symbol(s):
    return bool(s) and bool(SYMBOL_RE.match(s)) and s not in BAD_SYMBOLS


def out(row):
    d = dict(row)
    for k in ("items", "highlights"):
        try:
            d[k] = json.loads(d.get(k) or "[]")
        except ValueError:
            d[k] = []
    return d


def check_items(items):
    """Returns an error string or None."""
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        return f"items must be a list of at most {MAX_ITEMS} drawings"
    for it in items:
        if not isinstance(it, dict) or it.get("k") not in ITEM_KINDS:
            return "only arrow / line / box / text drawings are allowed in an analysis (no pen)"
    if len(json.dumps(items)) > MAX_ITEMS_JSON:
        return "drawings are too large"
    return None


def check_highlights(hl, text):
    """Returns (clean list, error)."""
    if not isinstance(hl, list) or len(hl) > MAX_HIGHLIGHTS:
        return None, f"highlights must be a list of at most {MAX_HIGHLIGHTS}"
    clean = []
    for h in hl:
        try:
            s, e = int(h["s"]), int(h["e"])
        except (TypeError, ValueError, KeyError):
            return None, "every highlight needs integer s and e"
        if h.get("c") not in HL_COLORS or not (0 <= s < e <= len(text)):
            return None, "bad highlight colour or range"
        clean.append({"id": str(h.get("id") or f"{s}-{e}")[:40], "s": s, "e": e, "c": h["c"],
                      "tag": str(h.get("tag") or "").strip()[:60], "note": str(h.get("note") or "")[:2000]})
    clean.sort(key=lambda z: z["s"])
    for a, b in zip(clean, clean[1:]):
        if b["s"] < a["e"]:
            return None, "highlights must not overlap"
    return clean, None


def due_rows(c):
    t = now_ms()
    out_ = []
    for r in c.execute("SELECT id,symbol,tf,title,created_ts,reviewed_ts FROM analyses ORDER BY created_ts DESC"):
        age_h = (t - r["created_ts"]) / 3.6e6
        last = r["reviewed_ts"] or r["created_ts"]
        if age_h <= REVIEW_UNTIL_H and (t - last) / 3.6e6 >= REVIEW_EVERY_H:
            out_.append({"id": r["id"], "symbol": r["symbol"], "tf": r["tf"], "title": r["title"],
                         "created_ts": r["created_ts"], "age_h": round(age_h, 1)})
    return out_


@an_bp.route("/api/analysis/due", methods=["GET"])
def analyses_due():
    c = conn()
    try:
        return jsonify(due_rows(c))
    finally:
        c.close()


@an_bp.route("/api/analysis/stats", methods=["GET"])
def analyses_stats():
    """Frequent good / bad points (highlight tags), verdict counts."""
    c = conn()
    try:
        rows = [out(r) for r in c.execute("SELECT * FROM analyses")]
    finally:
        c.close()
    good, bad = {}, {}
    verdicts = {"right": 0, "partly": 0, "wrong": 0, "": 0}
    for a in rows:
        verdicts[a.get("verdict") or ""] = verdicts.get(a.get("verdict") or "", 0) + 1
        for h in a["highlights"]:
            tag = (h.get("tag") or "").strip().lower() or "(no tag)"
            d = (good if h["c"].startswith("g") else bad).setdefault(tag, {"tag": tag, "count": 0, "strong": 0, "analyses": []})
            d["count"] += 1
            d["strong"] += 1 if h["c"].endswith("2") else 0
            if a["id"] not in d["analyses"]:
                d["analyses"].append(a["id"])
    rank = lambda m: sorted(m.values(), key=lambda z: (-z["count"], -z["strong"], z["tag"]))
    return jsonify({"analyses": len(rows), "reviewed": sum(1 for a in rows if a.get("reviewed_ts")),
                    "verdicts": verdicts, "good": rank(good), "bad": rank(bad)})


@an_bp.route("/api/analysis", methods=["GET"])
def list_analyses():
    q, a, w = "SELECT * FROM analyses", [], []
    if request.args.get("symbol"):
        w.append("symbol=?")
        a.append(request.args["symbol"].upper())
    status = [x for x in (request.args.get("status") or "").split(",") if x in ("open", "ended")]
    if status:
        w.append(f"status IN ({','.join('?' * len(status))})")
        a += status
    since = request.args.get("since", type=int)
    if since is not None:
        w.append("created_ts>=?")
        a.append(since)
    if w:
        q += " WHERE " + " AND ".join(w)
    limit = max(1, min(request.args.get("limit", 200, type=int), 1000))
    c = conn()
    try:
        return jsonify([out(r) for r in c.execute(q + " ORDER BY created_ts DESC LIMIT ?", a + [limit])])
    finally:
        c.close()


@an_bp.route("/api/analysis/<int:aid>", methods=["GET"])
def get_analysis(aid):
    c = conn()
    try:
        r = c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
    finally:
        c.close()
    return jsonify(out(r)) if r else (jsonify({"error": "not found"}), 404)


@an_bp.route("/api/analysis", methods=["POST"])
def create_analysis():
    d = request.get_json(force=True) or {}
    sym = (d.get("symbol") or "").upper()
    if not valid_symbol(sym):
        return jsonify({"error": "analyses work on Binance symbols only (not DEMO / index / custom charts)"}), 400
    c = conn()
    try:
        r = c.execute("SELECT * FROM analyses WHERE symbol=? AND status='open' ORDER BY id DESC LIMIT 1", (sym,)).fetchone()
        if r:                                              # one open analysis per symbol: resume it
            return jsonify(out(r))
        t = now_ms()
        with c:
            cur = c.execute("INSERT INTO analyses (symbol,tf,created_ts,status,title,text,items,last_edit_ts) "
                            "VALUES (?,?,?,?,?,?,?,?)", (sym, str(d.get("tf") or ""), t, "open",
                                                          (d.get("title") or "")[:200], "", "[]", t))
        return jsonify(out(c.execute("SELECT * FROM analyses WHERE id=?", (cur.lastrowid,)).fetchone()))
    finally:
        c.close()


@an_bp.route("/api/analysis/<int:aid>", methods=["PATCH"])
def patch_analysis(aid):
    d = request.get_json(force=True) or {}
    c = conn()
    try:
        r = c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
        if not r:
            return jsonify({"error": "not found"}), 404
        sets, args = [], []
        if "title" in d:
            sets.append("title=?")
            args.append(str(d["title"] or "")[:200])
        text_now = r["text"] or ""
        if "text" in d:
            new_text = str(d["text"] or "")[:MAX_TEXT]
            sets.append("text=?")
            args.append(new_text)
            if new_text != text_now and "highlights" not in d:      # offsets would be wrong
                sets.append("highlights='[]'")
            text_now = new_text
        if "highlights" in d:
            clean, err = check_highlights(d["highlights"], text_now)
            if err:
                return jsonify({"error": err}), 400
            sets.append("highlights=?")
            args.append(json.dumps(clean, separators=(",", ":")))
        if "review" in d:
            sets.append("review=?")
            args.append(str(d["review"] or "")[:10000])
        if "verdict" in d:
            if d["verdict"] not in VERDICTS:
                return jsonify({"error": "verdict must be '', right, partly or wrong"}), 400
            sets.append("verdict=?")
            args.append(d["verdict"])
        if d.get("reviewed"):
            sets.append("reviewed_ts=?")
            args.append(now_ms())
        if "items" in d:
            err = check_items(d["items"])
            if err:
                return jsonify({"error": err}), 400
            sets.append("items=?")
            args.append(json.dumps(d["items"], separators=(",", ":")))
        if d.get("status") == "ended" and r["status"] != "ended":
            sets += ["status='ended'", "ended_ts=?"]
            args.append(now_ms())
        elif d.get("status") == "open" and r["status"] != "open":
            if c.execute("SELECT 1 FROM analyses WHERE symbol=? AND status='open' AND id!=?", (r["symbol"], aid)).fetchone():
                return jsonify({"error": "another analysis of this symbol is still open"}), 409
            sets += ["status='open'", "ended_ts=NULL"]
        if sets:
            sets.append("last_edit_ts=?")
            args.append(now_ms())
            with c:
                c.execute(f"UPDATE analyses SET {','.join(sets)} WHERE id=?", args + [aid])
        return jsonify(out(c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()))
    finally:
        c.close()


@an_bp.route("/api/analysis/<int:aid>", methods=["DELETE"])
def delete_analysis(aid):
    c = conn()
    try:
        with c:
            c.execute("DELETE FROM analyses WHERE id=?", (aid,))
    finally:
        c.close()
    return jsonify({"deleted": aid})


init_db()
