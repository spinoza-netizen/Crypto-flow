# -*- coding: utf-8 -*-
"""
add_section.py - the ONLY way to change the project memory (AI_CONTEXT.md).

SINGLE-FILE RULE: AI_CONTEXT.md is the only context / documentation file. Nobody
(owner or Claude) creates AI_CONTEXT_*.md, *_section*.md, *.bak or any other side file.
New knowledge = a new numbered section added with this script.

Run in the project folder:

  python add_section.py DRAFT.md                 add the draft as the next section
  python add_section.py DRAFT.md --dry-run       show what would change, write nothing
  python add_section.py DRAFT.md --summary "text for the revision log row"
  python add_section.py DRAFT.md --file-row "| `x.py` | **(rev N)** what it does |"   (repeatable)
  python add_section.py DRAFT.md --delete-source delete the draft after a successful add
  python add_section.py -                        read the draft from stdin (Windows: prefer a file, PowerShell pipes break UTF-8)
  python add_section.py check                    validate AI_CONTEXT.md + look for stray AI_CONTEXT* files (exit 1 = problem)
  python add_section.py rule                     one-time: write the single-file rule into AI_CONTEXT.md
  python add_section.py hook                     one-time: git pre-commit hook that runs "check"

The draft's FIRST line must be:   ## N. Title (revision R, YYYY-MM-DD)
  N = last section number + 1, R = last revision + 1. Use ### for sub-headings (one "##" section per run).
The script also adds the revision-log row, the file-map rows (optional) and the "last updated" date in the header.
It makes a rolling backup in .ai_context_backup/ (added to .gitignore) and refuses to run twice for the same section.
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

MAIN_DEFAULT = "AI_CONTEXT.md"
BACKUP_DIR = ".ai_context_backup"
CMDS = ("check", "rule", "hook")
SKIP_DIRS = {".git", "__pycache__", "node_modules", "venv", ".venv", BACKUP_DIR}

HEAD_RE = re.compile(r"^##\s+(\d+)\.\s+(.+?)\s+\(revision\s+(\d+),\s*(\d{4}-\d{2}-\d{2})\)\s*$")
SEC_RE = re.compile(r"^## (\d+)\.\s", re.M)
LAST_UPDATED_RE = re.compile(r"\(last updated (\d{4}-\d{2}-\d{2}), revision (\d+);")
LOG_HEAD = "| Rev | Date | Sections | What changed |"
GIT_RE = re.compile(r"\n---[ \t]*\n+(?=## Git Handoff)")

RULE_MARK = "SINGLE-FILE RULE"
RULE_ANCHOR = "10. Documentation steps: no functional changes."
RULE_BANNER = (
    "> **SINGLE-FILE RULE:** this is the ONLY memory / documentation file. Do not create or edit any other context "
    "file (`AI_CONTEXT_*.md`, section drafts, `*.bak`, notes). New knowledge = a new numbered section added with "
    "`python add_section.py <draft>`; a correction = edit the old section here and mark replaced statements "
    "`[SUPERSEDED by §N]`. Draft heading format: `## N. Title (revision R, YYYY-MM-DD)`. Details: §9, rule 11."
)
RULE_ITEM = (
    "11. **SINGLE-FILE RULE.** `AI_CONTEXT.md` is the only file where project knowledge, decisions, revision history "
    "and handoff notes may be written - no `AI_CONTEXT_*.md`, `*_section*.md`, `*.bak`, `NOTES.md` or any other side "
    "file, by anyone (owner or Claude). A Claude that cannot touch the repository delivers its new text as ONE section "
    "draft whose first line is `## N. Title (revision R, YYYY-MM-DD)` (N = last section + 1, R = last revision + 1, "
    "sub-headings with `###`), plus optional file-map rows. The owner adds it with `python add_section.py <draft>` "
    "(`--summary`, `--file-row`, `--dry-run`), which also writes the revision-log row and the header date. The draft "
    "is a throw-away and is never committed (`--delete-source`). Fixing an older section = edit it in place in "
    "`AI_CONTEXT.md`. `python add_section.py check` (also run by the git pre-commit hook, `python add_section.py hook`) "
    "fails when a stray `AI_CONTEXT*` file is tracked or the numbering is broken."
)


def die(msg):
    print("ERROR: " + msg, file=sys.stderr)
    sys.exit(1)


# ------------------------------------------------------------------ file helpers
def read_main(path):
    raw = path.read_bytes().decode("utf-8-sig")
    return raw.replace("\r\n", "\n"), "\r\n" in raw


def save(path, root, text, crlf):
    """rolling backup + atomic write, original line endings kept (no noisy git diffs)"""
    bdir = root / BACKUP_DIR
    bdir.mkdir(exist_ok=True)
    shutil.copyfile(path, bdir / (path.name + ".bak"))
    if crlf:
        text = text.replace("\n", "\r\n")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def ensure_ignored(root):
    gi = root / ".gitignore"
    line = BACKUP_DIR + "/"
    cur = gi.read_text(encoding="utf-8") if gi.exists() else ""
    if line in cur.splitlines():
        return False
    with gi.open("a", encoding="utf-8", newline="") as f:
        if cur and not cur.endswith("\n"):
            f.write("\n")
        f.write(line + "\n")
    return True


# ------------------------------------------------------------------ parsing
def parse_log(lines):
    """revision-log table -> (header index, last row index, [cells of each row]) or None"""
    h = next((i for i, l in enumerate(lines) if l.strip() == LOG_HEAD), None)
    if h is None:
        return None
    rows, last, i = [], h, h + 1
    while i < len(lines) and lines[i].startswith("|"):
        last = i
        rows.append([c.strip() for c in re.split(r"(?<!\\)\|", lines[i].strip().strip("|"))])
        i += 1
    return h, last, rows


def log_revs(rows):
    out = []
    for r in rows:
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", r[0])
        if m:
            out.append(int(m.group(2) or m.group(1)))
    return out


def add_file_row(lines, row):
    row = row.strip()
    if not (row.startswith("|") and row.endswith("|")):
        die("--file-row must be a complete markdown table row: | `file.py` | description |")
    if row in lines:
        return "file-map row already present - skipped"
    s = next((i for i, l in enumerate(lines) if l.startswith("## 2. File map")), None)
    if s is None:
        return "'## 2. File map' not found - add the file row by hand"
    last = None
    for i in range(s + 1, len(lines)):
        if lines[i].startswith("|"):
            last = i
        elif last is not None or lines[i].startswith("## "):
            break
    if last is None:
        return "file-map table not found - add the file row by hand"
    lines.insert(last + 1, row)
    return None


# ------------------------------------------------------------------ stray files
def git_tracked(root):
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=str(root), capture_output=True, check=True).stdout
        return [p for p in out.decode("utf-8", "replace").split("\0") if p]
    except Exception:
        return None


def is_stray(rel, main_rel):
    return rel.rsplit("/", 1)[-1].upper().startswith("AI_CONTEXT") and rel != main_rel


def working_strays(root, main_rel):
    out = []
    for d, dirs, files in os.walk(str(root)):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            rel = Path(d, f).relative_to(root).as_posix()
            if is_stray(rel, main_rel):
                out.append(rel)
    return sorted(out)


# ------------------------------------------------------------------ validation (used by "check")
def validate(t):
    errs = []
    nums = [int(x) for x in SEC_RE.findall(t)]
    if not nums:
        return ["no numbered sections found"]
    dup = sorted({n for n in nums if nums.count(n) > 1})
    if dup:
        errs.append("duplicate section numbers: " + ", ".join(map(str, dup)))
    gaps = sorted(set(range(1, max(nums) + 1)) - set(nums))
    if gaps:
        errs.append("missing section numbers: " + ", ".join(map(str, gaps)))
    lines = t.split("\n")
    log = parse_log(lines)
    if log is None:
        return errs + ["revision-log table not found (header line: %s)" % LOG_HEAD]
    rows = [r for r in log[2] if re.fullmatch(r"\d+(\s*-\s*\d+)?", r[0])]
    revs = log_revs(rows)
    hm = LAST_UPDATED_RE.search(lines[0]) if lines else None
    if not hm:
        errs.append("title line has no '(last updated YYYY-MM-DD, revision N;' part")
    elif revs and int(hm.group(2)) != max(revs):
        errs.append("title says revision %s but the revision log ends at %s" % (hm.group(2), max(revs)))
    legacy_max = 0
    for r in rows:
        secs = [int(x) for x in re.findall(r"§(\d+)", r[2] if len(r) > 2 else "")]
        for n in secs:
            if n not in nums:
                errs.append("revision log mentions §%d but no such section exists" % n)
        if "-" in r[0] and secs:
            legacy_max = max(legacy_max, max(secs))
    for l in lines:
        m = re.match(r"^## (\d+)\.\s", l)
        if not m or int(m.group(1)) <= legacy_max:
            continue
        h = HEAD_RE.match(l)
        if not h:
            errs.append("heading of §%s must end with '(revision R, YYYY-MM-DD)': %s" % (m.group(1), l[:80]))
            continue
        n, _, rev, date = int(h.group(1)), h.group(2), h.group(3), h.group(4)
        try:
            datetime.date.fromisoformat(date)
        except ValueError:
            errs.append("§%d has an invalid date %s" % (n, date))
        if not any(r[0] == rev and ("§%d" % n) in (r[2] if len(r) > 2 else "") for r in rows):
            errs.append("§%d (revision %s) has no row in the revision log" % (n, rev))
    return errs


# ------------------------------------------------------------------ commands
def cmd_add(a, main, root, t, crlf):
    if a.source == "-":
        try:
            sys.stdin.reconfigure(encoding="utf-8")
        except Exception:
            pass
        sec = sys.stdin.read()
    else:
        p = Path(a.source)
        if not p.exists():
            die("draft file not found: " + a.source)
        sec = p.read_bytes().decode("utf-8-sig")
    sec = sec.replace("\r\n", "\n").strip("\n")
    first = sec.split("\n", 1)[0]
    m = HEAD_RE.match(first)
    if not m:
        die("the first line of the draft must be   ## N. Title (revision R, YYYY-MM-DD)\n       found: " + first[:100] +
            "\n       (a draft holding a revision log or several '##' sections is not accepted - one section per run)")
    n, title, rev, date = int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        die("invalid date in the heading: " + date)
    extra = [l for l in sec.split("\n")[1:] if l.startswith("## ")]
    if extra:
        die("the draft contains more '##' headings (%s). One section per run; use ### for sub-headings." % extra[0][:60])

    nums = [int(x) for x in SEC_RE.findall(t)]
    if n in nums:
        die("§%d already exists in %s - nothing done. To correct it, edit it in place." % (n, main.name))
    if nums and n != max(nums) + 1:
        die("the next section must be §%d, the draft says §%d. Fix the heading (or add the missing sections first)." % (max(nums) + 1, n))
    lines = t.split("\n")
    log = parse_log(lines)
    if log is None:
        die("revision-log table not found in %s (expected the header line: %s)" % (main.name, LOG_HEAD))
    maxrev = max(log_revs(log[2]), default=0)
    if rev != maxrev + 1:
        die("the next revision must be %d, the draft says %d. Fix the heading." % (maxrev + 1, rev))

    notes = []
    summary = (a.summary or title).replace("|", "\\|").replace("\n", " ").strip()
    lines.insert(log[1] + 1, "| %d | %s | §%d | %s |" % (rev, date, n, summary))
    for fr in a.file_row or []:
        msg = add_file_row(lines, fr)
        if msg:
            notes.append(msg)
    t2 = "\n".join(lines)
    t2 = LAST_UPDATED_RE.sub("(last updated %s, revision %d;" % (date, rev), t2, count=1)
    ms = list(GIT_RE.finditer(t2))
    if len(ms) == 1:
        s = ms[0].start()
        t2 = t2[:s].rstrip("\n") + "\n\n" + sec + "\n" + t2[s:]
    else:
        t2 = t2.rstrip("\n") + "\n\n" + sec + "\n"
        notes.append("'Git Handoff' anchor not found exactly once - the section was appended at the end of the file")

    print("§%d  \"%s\"  (revision %d, %s)" % (n, title, rev, date))
    print("  revision-log row : | %d | %s | §%d | %s |" % (rev, date, n, summary))
    print("  section lines    : %d" % (sec.count("\n") + 1))
    if a.dry_run:
        print("DRY RUN - nothing written.")
    else:
        save(main, root, t2, crlf)
        if ensure_ignored(root):
            print("  .gitignore       : added '%s/' (backup folder)" % BACKUP_DIR)
        print("%s updated (backup: %s/%s.bak)." % (main.name, BACKUP_DIR, main.name))
        if a.delete_source and a.source != "-":
            Path(a.source).unlink()
            print("draft deleted: " + a.source)
    for x in notes:
        print("NOTE:", x)
    main_rel = main.relative_to(root).as_posix()
    strays = working_strays(root, main_rel)
    if strays:
        print("\nWARNING - files that break the single-file rule (delete them: git rm <file>):")
        for s in strays:
            print("  " + s)
    if not a.dry_run and not a.delete_source and a.source != "-" and Path(a.source).resolve().parent == root:
        print("\nTip: the draft '%s' is inside the repository - delete it, it is already part of %s." % (a.source, main.name))


def cmd_check(main, root, t):
    errs = validate(t)
    main_rel = main.relative_to(root).as_posix()
    tracked = git_tracked(root)
    if tracked is None:
        errs += ["stray file: " + s for s in working_strays(root, main_rel)]
        warn = []
    else:
        errs += ["stray file tracked by git: " + p for p in tracked if is_stray(p, main_rel)]
        warn = [s for s in working_strays(root, main_rel) if s not in tracked]
    for w in warn:
        print("WARNING: untracked stray file (do not commit it): " + w)
    if errs:
        print("CHECK FAILED:")
        for e in errs:
            print("  - " + e)
        print("Single-file rule: only %s may hold project memory. See section 9, rule 11." % main.name)
        return 1
    print("check OK: %s is consistent, no stray AI_CONTEXT files are tracked." % main.name)
    return 0


def cmd_rule(a, main, root, t, crlf):
    if RULE_MARK in t:
        print("The single-file rule is already in %s - nothing to do." % main.name)
        return
    if t.count(RULE_ANCHOR) != 1:
        die("anchor '%s' (section 9, last explicit owner rule) found %d times - add the rule by hand:\n%s"
            % (RULE_ANCHOR, t.count(RULE_ANCHOR), RULE_ITEM))
    t = t.replace(RULE_ANCHOR, RULE_ANCHOR + "\n" + RULE_ITEM)
    head, _, rest = t.partition("\n")
    t = head + "\n\n" + RULE_BANNER + "\n" + rest
    if a.dry_run:
        print("DRY RUN - the rule would be added to the top of the file and to section 9 (rule 11).")
        return
    save(main, root, t, crlf)
    if ensure_ignored(root):
        print(".gitignore: added '%s/'" % BACKUP_DIR)
    print("Rule written: banner at the top + section 9, rule 11.")


def cmd_hook(root):
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(root), capture_output=True, check=True)
        top = Path(top.stdout.decode().strip())
    except Exception:
        die("this folder is not a git repository")
    script = os.path.relpath(str(Path(__file__).resolve()), str(top)).replace("\\", "/")
    hook = top / ".git" / "hooks" / "pre-commit"
    body = ("#!/bin/sh\n# installed by add_section.py - blocks commits that break the single-file rule\n"
            "PY=$(command -v python || command -v python3 || command -v py)\n"
            "[ -z \"$PY\" ] && exit 0\n\"$PY\" \"%s\" check || exit 1\n" % script)
    if hook.exists() and "add_section.py" not in hook.read_text(encoding="utf-8", errors="replace"):
        die("a different pre-commit hook already exists (%s). Add this line to it by hand:\n  python %s check || exit 1" % (hook, script))
    hook.write_bytes(body.encode("utf-8"))
    try:
        hook.chmod(0o755)
    except Exception:
        pass
    print("pre-commit hook installed: %s\nA commit now fails when a stray AI_CONTEXT* file is tracked or the numbering is broken." % hook)


def main_():
    ap = argparse.ArgumentParser(description="Add a section to AI_CONTEXT.md (the single project-memory file).")
    ap.add_argument("source", nargs="?", help="draft file, '-' for stdin, or one of: check | rule | hook")
    ap.add_argument("--main", default=MAIN_DEFAULT, help="path of AI_CONTEXT.md (default: ./AI_CONTEXT.md)")
    ap.add_argument("--summary", help="text of the revision-log row (default: the section title)")
    ap.add_argument("--file-row", action="append", help="full markdown row to add to the file map (repeatable)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delete-source", action="store_true", help="delete the draft after a successful add")
    a = ap.parse_args()
    if not a.source:
        ap.print_help()
        sys.exit(2)
    main = Path(a.main).resolve()
    if not main.exists():
        die("%s not found - run this in the project folder or pass --main" % a.main)
    root = main.parent
    t, crlf = read_main(main)
    if a.source == "check":
        sys.exit(cmd_check(main, root, t))
    elif a.source == "rule":
        cmd_rule(a, main, root, t, crlf)
    elif a.source == "hook":
        cmd_hook(root)
    else:
        cmd_add(a, main, root, t, crlf)


if __name__ == "__main__":
    main_()
