"""
Trading journal API (SQLite + automatic CSV).

  journal.db   positions (real + demo), accounts (exchange/platform balances), transactions (deposits / withdrawals /
               adjustments), candles recorded from entry until exit
  journal.csv  positions, rewritten after every change      ledger.csv  statement, rewritten after every change

Balance of an account = SUM(transactions) + SUM(pnl_abs of its closed positions).
Real positions belong to a 'real' account, DEMO-chart positions to a 'demo' account (mode = 'demo').
SCALED EXITS: positions.targets = JSON [{price, pct, r?, hit_t?, hit_price?}] (pct = % of the ORIGINAL size closed at that
price, sum <= 100, a remainder stays open until the stop / a manual close); positions.exits = JSON list of fills
[{t, price, pct, kind: target|stop|manual, n?, part: true for partial exits, pnl_abs?}]; positions.part_pnl = realized
profit of the partial exits (derived from exits).  An open position counts its partial profit in the balance at once;
when it closes, pnl_abs is the TOTAL result and the ledger shows the partial exits at their own time plus the rest.
positions.target stays = the furthest target price (the old single-target field).
LEVERAGED TRADES / FEES (risk calculator): positions.exchange (profile name), leverage, margin, liq_price, fee_open_rate,
fee_close_rate (fractions, 0.0005 = 0.05 %), fees (total $ paid, set when it closes), pnl_gross; for a position that has fee
rates pnl_abs is the NET result (after fees) and r_multiple = net / risk_amount, so a stop-out is exactly -1R. Older
positions without fee rates keep their old (gross) numbers. Manual fields filled after a trade: tracking, mistake, ps_tag,
rating, exit_type (the Trade log tab warns in red while tracking / mistake are empty); strategy / entry_type are chosen
when opening. Screenshots: shot_entry / shot_exit (files in journal_shots/, POST .../shot), transactions.shot.
EXCHANGE PROFILES (table exchanges): fee_open, fee_close, safety_pct (liquidation must be this % of the entry beyond the
stop) and a tier table [{upto: notional, max_lev, mmr}] (Bitunix defaults are seeded, everything is editable).
FORWARD-TEST positions (mode = 'forward', fwd_strategy = strategy id) belong to the strategy's own virtual wallet:
one account per strategy (type = 'forward', accounts.fwd_strategy = id, FORWARD_START dollars). These wallets are
separate from each other and from the real / demo accounts, so a forward test never changes a real balance.
"""
import base64
import csv
import io
import json
import re
import sqlite3
import time
from pathlib import Path

from flask import Blueprint, Response, jsonify, request, send_from_directory

import strategy_engine as _eng

HERE = Path(__file__).parent
DB_PATH = HERE / "journal.db"
CSV_PATH = HERE / "journal.csv"
SHOT_DIR = HERE / "journal_shots"
MAX_SHOT_BYTES = 900_000
LEDGER_CSV_PATH = HERE / "ledger.csv"
TEMPLATES = HERE / "templates"

COLS = ["id", "mode", "account_id", "session", "symbol", "side", "tf", "entry_time", "entry", "stop", "target", "size",
        "order_type", "placed_time", "stop_initial", "risk_pct", "risk_amount", "equity_at_entry", "status",
        "exit_time", "exit", "pnl_pct", "pnl_abs", "r_multiple", "mfe_pct", "mae_pct", "bars",
        "duration_s", "emotion_entry", "note_entry", "emotion_exit", "note_exit", "tags", "fwd_strategy",
        "targets", "exits", "part_pnl", "exchange", "leverage", "margin", "liq_price", "fee_open_rate", "fee_close_rate",
        "fees", "pnl_gross", "strategy", "tracking", "mistake", "ps_tag", "entry_type", "exit_type", "rating",
        "shot_entry", "shot_exit",
        "candle_interval", "created"]
EDITABLE = [c for c in COLS if c not in ("id", "created")]
CLOSED = ("target", "stopped", "closed")
TX_TYPES = ("deposit", "withdrawal", "adjustment")
FORWARD_START = 5000.0                               # virtual capital of every forward-test wallet (USD)
FORWARD_STRATEGIES = {sid: ("AASC" if sid == "aasc" else next(s["name"] for s in _eng.STRATEGIES if s["id"] == sid))
                      for sid in _eng.FORWARD_IDS}

jr_bp = Blueprint("journal", __name__)


def now_ms():
    return int(time.time() * 1000)


def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


# ------------------------------------------------------------------ schema

def init_db():
    c = conn()
    with c:
        c.execute("""CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, side TEXT NOT NULL, tf TEXT,
            entry_time INTEGER, entry REAL, stop REAL, target REAL, size REAL, status TEXT DEFAULT 'open',
            exit_time INTEGER, exit REAL, pnl_pct REAL, pnl_abs REAL, r_multiple REAL, mfe_pct REAL,
            mae_pct REAL, bars INTEGER, duration_s INTEGER, emotion_entry TEXT, note_entry TEXT,
            emotion_exit TEXT, note_exit TEXT, tags TEXT, candle_interval TEXT, created INTEGER)""")
        have = [r[1] for r in c.execute("PRAGMA table_info(positions)")]
        for col, typ in (("order_type", "TEXT"), ("placed_time", "INTEGER"), ("stop_initial", "REAL"),
                         ("risk_pct", "REAL"), ("risk_amount", "REAL"), ("equity_at_entry", "REAL"),
                         ("account_id", "INTEGER"), ("mode", "TEXT"), ("session", "TEXT"), ("fwd_strategy", "TEXT"),
                         ("targets", "TEXT"), ("exits", "TEXT"), ("part_pnl", "REAL"), ("exchange", "TEXT"), ("leverage", "REAL"),
                         ("margin", "REAL"), ("liq_price", "REAL"), ("fee_open_rate", "REAL"), ("fee_close_rate", "REAL"),
                         ("fees", "REAL"), ("pnl_gross", "REAL"), ("strategy", "TEXT"), ("tracking", "TEXT"), ("mistake", "TEXT"),
                         ("ps_tag", "TEXT"), ("entry_type", "TEXT"), ("exit_type", "TEXT"), ("rating", "INTEGER"),
                         ("shot_entry", "TEXT"), ("shot_exit", "TEXT")):
            if col not in have:                      # upgrade an older journal.db in place
                c.execute(f"ALTER TABLE positions ADD COLUMN {col} {typ}")
        c.execute("""CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT DEFAULT '', exchange TEXT DEFAULT '',
            type TEXT DEFAULT 'real', currency TEXT DEFAULT 'USD', created INTEGER)""")
        if "fwd_strategy" not in [r[1] for r in c.execute("PRAGMA table_info(accounts)")]:
            c.execute("ALTER TABLE accounts ADD COLUMN fwd_strategy TEXT")
        c.execute("""CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, ts INTEGER NOT NULL,
            type TEXT NOT NULL, amount REAL NOT NULL, note TEXT DEFAULT '')""")
        if "shot" not in [r[1] for r in c.execute("PRAGMA table_info(transactions)")]:
            c.execute("ALTER TABLE transactions ADD COLUMN shot TEXT")
        c.execute("""CREATE TABLE IF NOT EXISTS exchanges (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, fee_open REAL NOT NULL, fee_close REAL NOT NULL,
            safety_pct REAL NOT NULL, tiers TEXT NOT NULL, is_default INTEGER DEFAULT 0)""")
        c.execute("""CREATE TABLE IF NOT EXISTS journal_candles (
            position_id INTEGER NOT NULL, ts INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL, v REAL,
            PRIMARY KEY (position_id, ts)) WITHOUT ROWID""")
        _migrate(c)
    c.close()


def _migrate(c):
    """First run (or upgrade from the single-account journal): create Main + Demo accounts, move old positions."""
    if c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
        start = 1000.0
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account'").fetchone():
            r = c.execute("SELECT start_equity FROM account WHERE id=1").fetchone()
            start = r[0] if r and r[0] else 1000.0
        first = c.execute("SELECT MIN(COALESCE(placed_time,entry_time,created)) FROM positions").fetchone()[0]
        t0 = (first or now_ms()) - 1
        c.execute("INSERT INTO accounts (id,name,email,exchange,type,currency,created) VALUES (1,'Main','','binance','real','USD',?)", (now_ms(),))
        c.execute("INSERT INTO accounts (id,name,email,exchange,type,currency,created) VALUES (2,'Demo','','demo','demo','USD',?)", (now_ms(),))
        c.execute("INSERT INTO transactions (account_id,ts,type,amount,note) VALUES (1,?,'deposit',?,'Initial capital')", (t0, start))
        c.execute("INSERT INTO transactions (account_id,ts,type,amount,note) VALUES (2,?,'deposit',1000,'Demo capital')", (t0,))
    c.execute("UPDATE positions SET mode=CASE WHEN symbol='DEMO' THEN 'demo' ELSE 'real' END WHERE mode IS NULL")
    c.execute("""UPDATE positions SET account_id=(SELECT id FROM accounts WHERE type=positions.mode ORDER BY id LIMIT 1)
                 WHERE account_id IS NULL AND mode!='forward'""")
    ensure_forward_wallets(c)
    c.execute("""UPDATE positions SET account_id=(SELECT id FROM accounts WHERE fwd_strategy=positions.fwd_strategy LIMIT 1)
                 WHERE mode='forward' AND account_id IS NULL""")


def ensure_forward_wallets(c):
    """One virtual wallet (account type 'forward') per forward-test strategy, created once with FORWARD_START dollars."""
    for sid, name in FORWARD_STRATEGIES.items():
        if c.execute("SELECT 1 FROM accounts WHERE fwd_strategy=?", (sid,)).fetchone():
            continue
        cur = c.execute("INSERT INTO accounts (name,email,exchange,type,currency,created,fwd_strategy) "
                        "VALUES (?,?,?,?,?,?,?)", ("FWD " + name, "", "forward-test", "forward", "USD", now_ms(), sid))
        c.execute("INSERT INTO transactions (account_id,ts,type,amount,note) VALUES (?,?,?,?,?)",
                  (cur.lastrowid, now_ms() - 1, "deposit", FORWARD_START, "Forward-test capital"))


# ------------------------------------------------------------------ helpers

MAX_TARGETS = 6
EXIT_KINDS = ("target", "stop", "manual")


def _loads(v):
    try:
        x = json.loads(v) if isinstance(v, str) and v else []
    except ValueError:
        x = []
    return x if isinstance(x, list) else []


def pos_out(r):
    d = dict(r)
    d["targets"] = _loads(d.get("targets"))
    d["exits"] = _loads(d.get("exits"))
    return d


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def clean_targets(v):
    """(list, error) - at most MAX_TARGETS targets, each pct in (0,100], the percentages add up to <= 100."""
    if not isinstance(v, list) or len(v) > MAX_TARGETS:
        return None, f"targets must be a list of at most {MAX_TARGETS}"
    out_, tot = [], 0.0
    for t in v:
        price, pct = _num((t or {}).get("price")), _num((t or {}).get("pct"))
        if price is None or price <= 0 or pct is None or not (0 < pct <= 100):
            return None, "every target needs a price > 0 and a pct in (0, 100]"
        tot += pct
        o = {"price": price, "pct": pct}
        if _num(t.get("r")) is not None:
            o["r"] = _num(t["r"])
        if t.get("hit_t") is not None:
            o["hit_t"], o["hit_price"] = int(t["hit_t"]), _num(t.get("hit_price"))
        out_.append(o)
    if tot > 100.0001:
        return None, f"the target percentages add up to {tot:.1f}% (max 100%)"
    return out_, None


def clean_exits(v):
    if not isinstance(v, list) or len(v) > 40:
        return None, "exits must be a list of at most 40 fills"
    out_ = []
    for e in v:
        t, price, pct = _num((e or {}).get("t")), _num(e.get("price")), _num(e.get("pct"))
        if t is None or price is None or pct is None or not (0 < pct <= 100) or e.get("kind") not in EXIT_KINDS:
            return None, "bad exit entry"
        o = {"t": int(t), "price": price, "pct": pct, "kind": e["kind"], "part": bool(e.get("part"))}
        if e.get("n") is not None:
            o["n"] = int(e["n"])
        if _num(e.get("pnl_abs")) is not None:
            o["pnl_abs"] = _num(e["pnl_abs"])
        out_.append(o)
    return out_, None


def prep_scaled(d):
    """Validates / serialises targets + exits in a request body (in place). Returns an error string or None."""
    if "targets" in d:
        v, err = clean_targets(d["targets"]) if d["targets"] is not None else ([], None)
        if err:
            return err
        d["targets"] = json.dumps(v, separators=(",", ":")) if v else None
    if "exits" in d:
        v, err = clean_exits(d["exits"]) if d["exits"] is not None else ([], None)
        if err:
            return err
        d["exits"] = json.dumps(v, separators=(",", ":")) if v else None
        d["part_pnl"] = sum(e.get("pnl_abs") or 0 for e in v if e["part"])
    return None


def row_or_none(c, pid):
    r = c.execute("SELECT * FROM positions WHERE id=?", (pid,)).fetchone()
    return pos_out(r) if r else None


def money(v):
    s = ("%.2f" % v).rstrip("0").rstrip(".")
    return (s or "0") + "$"


def account_rows(c):
    out = []
    for a in c.execute("SELECT * FROM accounts ORDER BY id"):
        a = dict(a)
        i = a["id"]
        led = c.execute("SELECT COALESCE(SUM(amount),0), COALESCE(SUM(CASE WHEN type='deposit' THEN amount END),0), "
                        "COALESCE(-SUM(CASE WHEN type='withdrawal' THEN amount END),0) FROM transactions WHERE account_id=?", (i,)).fetchone()
        realized = c.execute("SELECT COALESCE(SUM(CASE WHEN status IN ('target','stopped','closed') THEN pnl_abs "
                             "WHEN status='open' THEN COALESCE(part_pnl,0) ELSE 0 END),0) FROM positions WHERE account_id=?", (i,)).fetchone()[0]
        risk = c.execute("SELECT COALESCE(SUM(risk_amount),0) FROM positions WHERE account_id=? AND status='open'", (i,)).fetchone()[0]
        a.update(deposits=led[1], withdrawals=led[2], realized=realized, open_risk=risk,
                 total_assets=led[0] + realized)
        a["total_assets_display"] = money(a["total_assets"])
        out.append(a)
    return out


def write_csv():
    c = conn()
    try:
        rows = c.execute("SELECT * FROM positions ORDER BY COALESCE(entry_time,placed_time)").fetchall()
        led = ledger(c)
    finally:
        c.close()
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        for r in rows:
            w.writerow([r[k] for k in COLS])
    with open(LEDGER_CSV_PATH, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(LEDGER_COLS)
        for e in led:
            w.writerow([e[k] for k in LEDGER_COLS])


LEDGER_COLS = ["ts", "account_id", "account", "type", "amount", "balance", "note", "ref_id"]


def ledger(c, account_id=None, types=None, t_from=None, t_to=None):
    """Statement: transactions + closed trades with a running balance per account."""
    names = {r["id"]: r["name"] for r in c.execute("SELECT id,name FROM accounts")}
    ent = [dict(ts=r["ts"], account_id=r["account_id"], type=r["type"], amount=r["amount"], note=r["note"],
                ref_id=r["id"], kind="tx", shot=r["shot"]) for r in c.execute("SELECT * FROM transactions")]
    for r in c.execute("SELECT id,account_id,exit_time,pnl_abs,exits,symbol,side,status,mode FROM positions "
                       "WHERE account_id IS NOT NULL AND (status IN ('target','stopped','closed') OR "
                       "(status='open' AND exits IS NOT NULL))"):
        parts = [e for e in _loads(r["exits"]) if e.get("part")]
        for e in parts:
            ent.append(dict(ts=e["t"], account_id=r["account_id"], type="trade", amount=e.get("pnl_abs") or 0,
                            note=f"{r['symbol']} {r['side']} TP{e.get('n', '')} {e['pct']:g}%", ref_id=r["id"], kind="trade"))
        if r["status"] in CLOSED and r["pnl_abs"] is not None:
            rest = r["pnl_abs"] - sum(e.get("pnl_abs") or 0 for e in parts)
            ent.append(dict(ts=r["exit_time"] or 0, account_id=r["account_id"], type="trade", amount=rest,
                            note=f"{r['symbol']} {r['side']} {r['status']}" + (" (rest)" if parts else ""),
                            ref_id=r["id"], kind="trade"))
    ent.sort(key=lambda e: (e["ts"], e["kind"] != "tx"))
    run, out = {}, []
    for e in ent:
        run[e["account_id"]] = run.get(e["account_id"], 0) + e["amount"]
        e["balance"] = run[e["account_id"]]
        e["account"] = names.get(e["account_id"], "?")
        out.append(e)
    return [e for e in out if (account_id is None or e["account_id"] == account_id)
            and (not types or e["type"] in types) and (t_from is None or e["ts"] >= t_from)
            and (t_to is None or e["ts"] <= t_to)]


def _csv_response(header, rows, name):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})


def _int(name):
    v = request.args.get(name)
    return int(v) if v not in (None, "") else None


# ---------------------------------------------------------------- positions

@jr_bp.route("/api/journal/positions", methods=["GET"])
def list_positions():
    q, a, w = "SELECT * FROM positions", [], []
    status = request.args.get("status")
    if status:                                       # "open,pending" is allowed
        sts = [x for x in status.split(",") if x]
        w.append(f"status IN ({','.join('?' * len(sts))})")
        a += sts
    for col in ("symbol", "mode", "session", "fwd_strategy"):
        if request.args.get(col):
            w.append(f"{col}=?")
            a.append(request.args[col])
    if _int("account_id") is not None:
        w.append("account_id=?")
        a.append(_int("account_id"))
    if _int("from") is not None:
        w.append("COALESCE(entry_time,placed_time)>=?")
        a.append(_int("from"))
    if _int("to") is not None:
        w.append("COALESCE(entry_time,placed_time)<=?")
        a.append(_int("to"))
    if w:
        q += " WHERE " + " AND ".join(w)
    c = conn()
    try:
        return jsonify([pos_out(r) for r in c.execute(q + " ORDER BY COALESCE(entry_time,placed_time) DESC", a)])
    finally:
        c.close()


@jr_bp.route("/api/journal/positions", methods=["POST"])
def create_position():
    d = request.get_json(force=True)
    for k in ("symbol", "side", "entry", "stop", "target"):
        if d.get(k) in (None, ""):
            return jsonify({"error": f"missing {k}"}), 400
    if d["side"] not in ("long", "short"):
        return jsonify({"error": "side must be long or short"}), 400
    err = prep_scaled(d)
    if err:
        return jsonify({"error": err}), 400
    d["mode"] = d.get("mode") or ("demo" if d["symbol"] == "DEMO" else "real")
    status = d.get("status") if d.get("status") in ("open", "pending") else ("open" if d.get("entry_time") else "pending")
    d.setdefault("placed_time", now_ms())
    d.setdefault("stop_initial", d["stop"])
    d.setdefault("order_type", "market")
    c = conn()
    try:
        if d["mode"] == "forward":                   # a forward test always uses its strategy's own wallet
            r = c.execute("SELECT id FROM accounts WHERE fwd_strategy=?", (d.get("fwd_strategy"),)).fetchone()
            if not r:
                return jsonify({"error": "unknown or missing fwd_strategy"}), 400
            d["account_id"] = r["id"]
        elif not d.get("account_id"):
            r = c.execute("SELECT id FROM accounts WHERE type=? ORDER BY id LIMIT 1", (d["mode"],)).fetchone()
            d["account_id"] = r["id"] if r else None
        keys = [k for k in EDITABLE if k in d and k != "status"]
        with c:
            cur = c.execute(f"INSERT INTO positions ({','.join(keys)},status,created) VALUES ({','.join('?' * len(keys))},?,?)",
                            [d[k] for k in keys] + [status, now_ms()])
        out = row_or_none(c, cur.lastrowid)
    finally:
        c.close()
    write_csv()
    return jsonify(out)


@jr_bp.route("/api/journal/positions/<int:pid>", methods=["PATCH"])
def patch_position(pid):
    d = request.get_json(force=True)
    err = prep_scaled(d)
    if err:
        return jsonify({"error": err}), 400
    keys = [k for k in EDITABLE if k in d]
    c = conn()
    try:
        if keys:
            with c:
                c.execute(f"UPDATE positions SET {','.join(k + '=?' for k in keys)} WHERE id=?", [d[k] for k in keys] + [pid])
        out = row_or_none(c, pid)
    finally:
        c.close()
    if out is None:
        return jsonify({"error": "not found"}), 404
    write_csv()
    return jsonify(out)


@jr_bp.route("/api/journal/positions/<int:pid>", methods=["DELETE"])
def delete_position(pid):
    c = conn()
    try:
        with c:
            c.execute("DELETE FROM journal_candles WHERE position_id=?", (pid,))
            c.execute("DELETE FROM positions WHERE id=?", (pid,))
    finally:
        c.close()
    write_csv()
    return jsonify({"deleted": pid})


@jr_bp.route("/api/journal/demo/reset", methods=["POST"])
def demo_reset():
    """Demo markets live only in the browser. Open/pending demo positions of an older page/session can never
    resolve, so they are cancelled (keep=<current session id> spares the running one)."""
    keep = request.args.get("keep", "")
    c = conn()
    try:
        with c:
            n = c.execute("UPDATE positions SET status='cancelled', note_exit=COALESCE(note_exit,'demo session ended') "
                          "WHERE mode='demo' AND status IN ('open','pending') AND COALESCE(session,'')!=?", (keep,)).rowcount
    finally:
        c.close()
    write_csv()
    return jsonify({"cancelled": n})


@jr_bp.route("/api/journal/positions/<int:pid>/candles", methods=["POST"])
def save_candles(pid):
    candles = request.get_json(force=True).get("candles", [])
    c = conn()
    try:
        with c:
            c.executemany("INSERT OR REPLACE INTO journal_candles VALUES (?,?,?,?,?,?,?)",
                          [(pid, k["ts"], k["o"], k["h"], k["l"], k["c"], k["v"]) for k in candles])
    finally:
        c.close()
    return jsonify({"saved": len(candles)})


@jr_bp.route("/api/journal/positions/<int:pid>/candles", methods=["GET"])
def get_candles(pid):
    c = conn()
    try:
        return jsonify([dict(r) for r in c.execute("SELECT ts,o,h,l,c,v FROM journal_candles WHERE position_id=? ORDER BY ts", (pid,))])
    finally:
        c.close()


@jr_bp.route("/api/journal/export.csv")
def export_csv():
    c = conn()
    try:
        rows = c.execute("SELECT * FROM positions ORDER BY COALESCE(entry_time,placed_time)").fetchall()
    finally:
        c.close()
    return _csv_response(COLS, [[r[k] for k in COLS] for r in rows], "journal.csv")


@jr_bp.route("/api/journal/positions/<int:pid>/candles.csv")
def export_candles(pid):
    c = conn()
    try:
        rows = c.execute("SELECT ts,o,h,l,c,v FROM journal_candles WHERE position_id=? ORDER BY ts", (pid,)).fetchall()
    finally:
        c.close()
    return _csv_response(["ts", "open", "high", "low", "close", "volume"], [list(r) for r in rows], f"position_{pid}_candles.csv")


# ----------------------------------------------------- accounts / transactions

@jr_bp.route("/api/journal/accounts", methods=["GET"])
def list_accounts():
    c = conn()
    try:
        rows = account_rows(c)
    finally:
        c.close()
    if request.args.get("format") == "simple":       # [{'email':..,'exchange':..,'total_assets':'200$'}, ...]
        return jsonify([{"email": a["email"], "exchange": a["exchange"], "total_assets": a["total_assets_display"]}
                        for a in rows if a["type"] == "real"])
    return jsonify(rows)


@jr_bp.route("/api/journal/accounts", methods=["POST"])
def create_account():
    d = request.get_json(force=True)
    if not (d.get("name") or "").strip():
        return jsonify({"error": "name is required"}), 400
    c = conn()
    try:
        with c:
            cur = c.execute("INSERT INTO accounts (name,email,exchange,type,currency,created) VALUES (?,?,?,?,?,?)",
                            (d["name"].strip(), d.get("email", ""), d.get("exchange", ""),
                             d.get("type") if d.get("type") in ("real", "demo") else "real", d.get("currency", "USD"), now_ms()))
            if float(d.get("initial_deposit") or 0) > 0:
                c.execute("INSERT INTO transactions (account_id,ts,type,amount,note) VALUES (?,?,?,?,?)",
                          (cur.lastrowid, now_ms(), "deposit", float(d["initial_deposit"]), "Initial deposit"))
        out = [a for a in account_rows(c) if a["id"] == cur.lastrowid][0]
    finally:
        c.close()
    write_csv()
    return jsonify(out)


@jr_bp.route("/api/journal/accounts/<int:aid>", methods=["PATCH"])
def patch_account(aid):
    d = request.get_json(force=True)
    keys = [k for k in ("name", "email", "exchange", "type", "currency") if k in d]
    c = conn()
    try:
        if keys:
            with c:
                c.execute(f"UPDATE accounts SET {','.join(k + '=?' for k in keys)} WHERE id=?", [d[k] for k in keys] + [aid])
        out = [a for a in account_rows(c) if a["id"] == aid]
    finally:
        c.close()
    return jsonify(out[0]) if out else (jsonify({"error": "not found"}), 404)


@jr_bp.route("/api/journal/accounts/<int:aid>", methods=["DELETE"])
def delete_account(aid):
    c = conn()
    try:
        if c.execute("SELECT 1 FROM positions WHERE account_id=? LIMIT 1", (aid,)).fetchone():
            return jsonify({"error": "account has positions; delete or move them first"}), 409
        with c:
            c.execute("DELETE FROM transactions WHERE account_id=?", (aid,))
            c.execute("DELETE FROM accounts WHERE id=?", (aid,))
    finally:
        c.close()
    write_csv()
    return jsonify({"deleted": aid})


@jr_bp.route("/api/journal/accounts/<int:aid>/reconcile", methods=["POST"])
def reconcile(aid):
    """Set the account's balance to the real figure shown by the exchange: the difference becomes an adjustment."""
    actual = float(request.get_json(force=True)["actual"])
    c = conn()
    try:
        cur = [a for a in account_rows(c) if a["id"] == aid]
        if not cur:
            return jsonify({"error": "not found"}), 404
        diff = actual - cur[0]["total_assets"]
        if abs(diff) > 1e-9:
            with c:
                c.execute("INSERT INTO transactions (account_id,ts,type,amount,note) VALUES (?,?,?,?,?)",
                          (aid, now_ms(), "adjustment", diff, "Reconcile to actual balance"))
        out = [a for a in account_rows(c) if a["id"] == aid][0]
    finally:
        c.close()
    write_csv()
    return jsonify(out)


@jr_bp.route("/api/journal/transactions", methods=["POST"])
def add_transaction():
    d = request.get_json(force=True)
    t = d.get("type")
    try:
        amount = float(d["amount"])
        aid = int(d["account_id"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "account_id and a numeric amount are required"}), 400
    if t not in TX_TYPES:
        return jsonify({"error": "type must be deposit, withdrawal or adjustment"}), 400
    amount = abs(amount) if t == "deposit" else -abs(amount) if t == "withdrawal" else amount
    c = conn()
    try:
        if not c.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
            return jsonify({"error": "unknown account"}), 404
        with c:
            cur = c.execute("INSERT INTO transactions (account_id,ts,type,amount,note) VALUES (?,?,?,?,?)",
                            (aid, int(d.get("ts") or now_ms()), t, amount, d.get("note", "")))
        out = dict(c.execute("SELECT * FROM transactions WHERE id=?", (cur.lastrowid,)).fetchone())
    finally:
        c.close()
    write_csv()
    return jsonify(out)


@jr_bp.route("/api/journal/transactions/<int:tid>", methods=["DELETE"])
def delete_transaction(tid):
    c = conn()
    try:
        with c:
            c.execute("DELETE FROM transactions WHERE id=?", (tid,))
    finally:
        c.close()
    write_csv()
    return jsonify({"deleted": tid})


@jr_bp.route("/api/journal/ledger")
def api_ledger():
    types = [x for x in (request.args.get("type") or "").split(",") if x]
    c = conn()
    try:
        return jsonify(ledger(c, _int("account_id"), types, _int("from"), _int("to")))
    finally:
        c.close()


@jr_bp.route("/api/journal/ledger.csv")
def ledger_csv():
    c = conn()
    try:
        rows = ledger(c, _int("account_id"), [x for x in (request.args.get("type") or "").split(",") if x], _int("from"), _int("to"))
    finally:
        c.close()
    return _csv_response(LEDGER_COLS, [[e[k] for k in LEDGER_COLS] for e in rows], "ledger.csv")


# ------------------------------------------------------------------ exchange profiles (fees, safety buffer, tier table)
BITUNIX_TIERS = [(100_000, 200, 0.003), (400_000, 150, 0.004), (1_000_000, 100, 0.005), (4_000_000, 75, 0.0065),
                 (10_000_000, 50, 0.01), (20_000_000, 25, 0.02), (30_000_000, 20, 0.025), (50_000_000, 10, 0.05),
                 (80_000_000, 5, 0.10), (120_000_000, 2, 0.25), (200_000_000, 1, 0.50)]


def default_tiers():
    return [{"upto": u, "max_lev": m, "mmr": r} for u, m, r in BITUNIX_TIERS]


def ensure_exchanges(c):
    if not c.execute("SELECT 1 FROM exchanges").fetchone():
        c.execute("INSERT INTO exchanges (name,fee_open,fee_close,safety_pct,tiers,is_default) VALUES (?,?,?,?,?,1)",
                  ("Bitunix", 0.0005, 0.0005, 0.5, json.dumps(default_tiers())))


def exch_out(r):
    d = dict(r)
    d["tiers"] = _loads(d.get("tiers"))
    d["is_default"] = bool(d.get("is_default"))
    return d


def clean_tiers(v):
    """(list, error): 1..30 rows, `upto` strictly increasing (the last one is the largest notional the tier table covers)."""
    if not isinstance(v, list) or not 1 <= len(v) <= 30:
        return None, "the tier table needs 1 to 30 rows"
    out_, prev = [], 0.0
    for t in v:
        u, m, r = _num((t or {}).get("upto")), _num((t or {}).get("max_lev")), _num((t or {}).get("mmr"))
        if u is None or m is None or r is None or u <= prev or not (1 <= m <= 1000) or not (0 <= r < 1):
            return None, "every tier needs: upto > previous row, max_lev 1..1000, mmr 0..1 (a fraction: 0.3 % = 0.003)"
        out_.append({"upto": u, "max_lev": int(m), "mmr": r})
        prev = u
    return out_, None


def clean_exchange(d, partial=False):
    out_ = {}
    if "name" in d or not partial:
        nm = str(d.get("name") or "").strip()[:40]
        if not nm:
            return None, "the exchange needs a name"
        out_["name"] = nm
    for k, hi in (("fee_open", 0.1), ("fee_close", 0.1), ("safety_pct", 50)):
        if k in d or not partial:
            v = _num(d.get(k))
            if v is None or not 0 <= v <= hi:
                return None, f"{k} must be a number between 0 and {hi}"
            out_[k] = v
    if "tiers" in d or not partial:
        t, err = clean_tiers(d.get("tiers"))
        if err:
            return None, err
        out_["tiers"] = json.dumps(t, separators=(",", ":"))
    return out_, None


@jr_bp.route("/api/journal/exchanges", methods=["GET"])
def list_exchanges():
    c = conn()
    try:
        with c:
            ensure_exchanges(c)
        return jsonify([exch_out(r) for r in c.execute("SELECT * FROM exchanges ORDER BY is_default DESC, id")])
    finally:
        c.close()


@jr_bp.route("/api/journal/exchanges", methods=["POST"])
def add_exchange():
    d = request.get_json(force=True) or {}
    c = conn()
    try:
        base = None
        if d.get("copy_from") is not None:
            base = c.execute("SELECT * FROM exchanges WHERE id=?", (d["copy_from"],)).fetchone()
        if base is not None:
            d = {"fee_open": base["fee_open"], "fee_close": base["fee_close"], "safety_pct": base["safety_pct"],
                 "tiers": _loads(base["tiers"]), "name": d.get("name")}
        else:
            d = {"fee_open": d.get("fee_open", 0.0005), "fee_close": d.get("fee_close", 0.0005),
                 "safety_pct": d.get("safety_pct", 0.5), "tiers": d.get("tiers") or default_tiers(), "name": d.get("name")}
        v, err = clean_exchange(d)
        if err:
            return jsonify({"error": err}), 400
        if c.execute("SELECT 1 FROM exchanges WHERE name=?", (v["name"],)).fetchone():
            return jsonify({"error": "an exchange with this name already exists"}), 409
        with c:
            cur = c.execute("INSERT INTO exchanges (name,fee_open,fee_close,safety_pct,tiers) VALUES (?,?,?,?,?)",
                            (v["name"], v["fee_open"], v["fee_close"], v["safety_pct"], v["tiers"]))
        return jsonify(exch_out(c.execute("SELECT * FROM exchanges WHERE id=?", (cur.lastrowid,)).fetchone()))
    finally:
        c.close()


@jr_bp.route("/api/journal/exchanges/<int:eid>", methods=["PATCH"])
def patch_exchange(eid):
    d = request.get_json(force=True) or {}
    c = conn()
    try:
        if not c.execute("SELECT 1 FROM exchanges WHERE id=?", (eid,)).fetchone():
            return jsonify({"error": "not found"}), 404
        v, err = clean_exchange(d, partial=True)
        if err:
            return jsonify({"error": err}), 400
        if "name" in v and c.execute("SELECT 1 FROM exchanges WHERE name=? AND id!=?", (v["name"], eid)).fetchone():
            return jsonify({"error": "an exchange with this name already exists"}), 409
        with c:
            if v:
                c.execute(f"UPDATE exchanges SET {','.join(k + '=?' for k in v)} WHERE id=?", list(v.values()) + [eid])
            if d.get("is_default"):
                c.execute("UPDATE exchanges SET is_default=(id=?)", (eid,))
        return jsonify(exch_out(c.execute("SELECT * FROM exchanges WHERE id=?", (eid,)).fetchone()))
    finally:
        c.close()


@jr_bp.route("/api/journal/exchanges/<int:eid>", methods=["DELETE"])
def delete_exchange(eid):
    c = conn()
    try:
        if c.execute("SELECT COUNT(*) FROM exchanges").fetchone()[0] <= 1:
            return jsonify({"error": "at least one exchange must stay"}), 400
        with c:
            was_default = c.execute("SELECT is_default FROM exchanges WHERE id=?", (eid,)).fetchone()
            c.execute("DELETE FROM exchanges WHERE id=?", (eid,))
            if was_default and was_default[0]:
                c.execute("UPDATE exchanges SET is_default=1 WHERE id=(SELECT MIN(id) FROM exchanges)")
    finally:
        c.close()
    return jsonify({"deleted": eid})


@jr_bp.route("/api/journal/exchanges/<int:eid>/reset", methods=["POST"])
def reset_exchange(eid):
    """Back to the built-in Bitunix numbers (fees, safety buffer, tier table) - keeps the name."""
    c = conn()
    try:
        if not c.execute("SELECT 1 FROM exchanges WHERE id=?", (eid,)).fetchone():
            return jsonify({"error": "not found"}), 404
        with c:
            c.execute("UPDATE exchanges SET fee_open=0.0005, fee_close=0.0005, safety_pct=0.5, tiers=? WHERE id=?",
                      (json.dumps(default_tiers()), eid))
        return jsonify(exch_out(c.execute("SELECT * FROM exchanges WHERE id=?", (eid,)).fetchone()))
    finally:
        c.close()


# ------------------------------------------------------------------ screenshots (chart image at entry / exit, transfer proof)
SHOT_RE = re.compile(r"^data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=\s]+)$")


def save_shot(name_base, data):
    """(filename, error): stores a data-URL image in journal_shots/."""
    m = SHOT_RE.match(data or "")
    if not m:
        return None, "send a data:image/jpeg|png|webp;base64,... URL"
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except ValueError:
        return None, "bad base64"
    if len(raw) > MAX_SHOT_BYTES:
        return None, f"image too large ({len(raw) // 1000} KB, max {MAX_SHOT_BYTES // 1000} KB)"
    SHOT_DIR.mkdir(exist_ok=True)
    name = f"{name_base}.{'jpg' if m.group(1) == 'jpeg' else m.group(1)}"
    (SHOT_DIR / name).write_bytes(raw)
    return name, None


@jr_bp.route("/api/journal/positions/<int:pid>/shot", methods=["POST"])
def position_shot(pid):
    d = request.get_json(force=True) or {}
    kind = d.get("kind")
    if kind not in ("entry", "exit"):
        return jsonify({"error": "kind must be entry or exit"}), 400
    name, err = save_shot(f"p{pid}_{kind}", d.get("data"))
    if err:
        return jsonify({"error": err}), 400
    c = conn()
    try:
        with c:
            n = c.execute(f"UPDATE positions SET shot_{kind}=? WHERE id=?", (name, pid)).rowcount
    finally:
        c.close()
    return (jsonify({"file": name, "url": f"/api/journal/shots/{name}"}) if n else (jsonify({"error": "unknown position"}), 404))


@jr_bp.route("/api/journal/transactions/<int:tid>/shot", methods=["POST"])
def transaction_shot(tid):
    d = request.get_json(force=True) or {}
    name, err = save_shot(f"t{tid}", d.get("data"))
    if err:
        return jsonify({"error": err}), 400
    c = conn()
    try:
        with c:
            n = c.execute("UPDATE transactions SET shot=? WHERE id=?", (name, tid)).rowcount
    finally:
        c.close()
    return (jsonify({"file": name, "url": f"/api/journal/shots/{name}"}) if n else (jsonify({"error": "unknown transaction"}), 404))


@jr_bp.route("/api/journal/shots/<name>")
def get_shot(name):
    if not re.match(r"^[A-Za-z0-9_.-]+$", name) or ".." in name:
        return jsonify({"error": "bad name"}), 400
    return send_from_directory(SHOT_DIR, name)


@jr_bp.route("/journal")
def journal_page():
    folder = TEMPLATES if (TEMPLATES / "journal.html").exists() else HERE
    return send_from_directory(folder, "journal.html")


init_db()
_c = conn()
with _c:
    ensure_exchanges(_c)
_c.close()
