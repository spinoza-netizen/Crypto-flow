# -*- coding: utf-8 -*-
"""Run in the project folder:  python add_section30.py
Adds section 30 (AASC candle tags a/b/c/d, text taken from AI_CONTEXT_section30.md) to AI_CONTEXT.md, a revision-20 row in the
revision log, and a file-map row for strategy_tags.py. Makes AI_CONTEXT.md.bak first. Safe to run once: it stops if section 30 is already there."""
import shutil, sys

PATH = sys.argv[1] if len(sys.argv) > 1 else "AI_CONTEXT.md"
SEC = sys.argv[2] if len(sys.argv) > 2 else "AI_CONTEXT_section30.md"
t = open(PATH, encoding="utf-8").read()
sec = open(SEC, encoding="utf-8").read().strip("\n")
if "## 30. AASC candle tags" in t:
    sys.exit("AI_CONTEXT.md already contains section 30 - nothing to do.")
shutil.copyfile(PATH, PATH + ".bak")
notes = []

# 1) the section itself: before the Git Handoff part (same anchor as update_ai_context.py), otherwise at the end of the file
anchor = "\n---\n\n## Git Handoff"
if t.count(anchor) == 1:
    t = t.replace(anchor, "\n" + sec + "\n" + anchor)
else:
    t = t.rstrip("\n") + "\n\n" + sec + "\n"
    notes.append("'Git Handoff' anchor not found exactly once - section 30 was appended at the end of the file.")

# 2) revision-log row (after the row of revision 19)
row19 = next((l for l in t.splitlines() if l.startswith("| 19 |")), None)
if row19 and "| 20 |" not in t:
    t = t.replace(row19, row19 + "\n| 20 | 2026-12-07 | §30 | AASC candle tags a / b / c / d (double-click a triangle, pick missed candles), `strategy_tags.py`, counter + export of an AI review file |", 1)
else:
    notes.append("revision-log row of revision 19 not found - add the revision 20 row by hand.")

# 3) file-map row for the new module (after the aasc_alerts.py row)
fm = next((l for l in t.splitlines() if l.startswith("| `aasc_alerts.py`")), None)
if fm and "| `strategy_tags.py`, `test_strategy_tags.py` |" not in t:
    t = t.replace(fm, fm + "\n| `strategy_tags.py`, `test_strategy_tags.py` | **(rev 20)** AASC candle tags a / b / c / d: blueprint `tg_bp` (register in `main.py`), table `tags` + `strategy_tags/<setup>_tags.jsonl`, counter, Markdown export for an AI review. See §30. |", 1)
else:
    notes.append("file-map row of aasc_alerts.py not found - add the strategy_tags.py row by hand.")

# 4) header line
old_h = "(last updated 2026-12-03, revision 19;"
if old_h in t:
    t = t.replace(old_h, "(last updated 2026-12-07, revision 20;", 1)

open(PATH, "w", encoding="utf-8").write(t)
print("AI_CONTEXT.md updated (backup: " + PATH + ".bak): section 30 added.")
for n in notes:
    print("NOTE:", n)
