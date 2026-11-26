#!/usr/bin/env python3
"""Nightly palace audit prep — emits findings for the audit agent to fix.

Every check here is deterministic (no LLM): the audit agent acts on findings,
it does not decide whether they exist.

Usage:
  python3 audit_prep.py                 findings report (the nightly cron reads this)
  python3 audit_prep.py --dedupe        list exact-duplicate notes that would be removed
  python3 audit_prep.py --dedupe --apply   remove them (commit the palace first)
  python3 audit_prep.py --self-test
"""
import hashlib
import os
import re
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
MEMO = HERMES / "memory-palace"
PLAYBOOKS = HERMES / "playbooks"
STALE_DAYS = 90
CORE_FULL_PCT = 90          # flag MEMORY.md / USER.md above this share of their char limit
UNROUTED_WING = "wing_general"
LIST_MAX = 20

# Lines that differ between two captures of the same fact; ignored for identity.
VOLATILE = re.compile(r"^(?:(?:DATE|SOURCE|CONFIDENCE|QUOTE|QUOTE_CHECK):|\*\*(?:Date|Source):\*\*).*$", re.M)
DATE = re.compile(r"^(?:DATE:|\*\*Date:\*\*)\s*(\d{4}-\d{2}-\d{2})", re.M)
SUMMARY = re.compile(r"^SUMMARY:\s*(.+)$", re.M)
LISTS = re.compile(r"^(PEOPLE|PROJECTS):\s*(.*)$", re.M)  # capture order varies; compare as sets


def _notes(memo: Path):
    yield from memo.rglob("closets/*.md")
    yield from memo.rglob("drawers/*.md")


def content_key(text: str) -> str:
    """Identity of a note: its text minus capture date/source/confidence, whitespace-normalized."""
    text = LISTS.sub(lambda m: f"{m.group(1)}: {', '.join(sorted(s.strip() for s in m.group(2).split(',')))}",
                     VOLATILE.sub("", text))
    return hashlib.sha1(" ".join(text.split()).encode()).hexdigest()


def _age_key(p: Path, text: str):
    m = DATE.search(text)
    return (m.group(1) if m else "9999-99-99", str(p))


def duplicate_groups(memo: Path = MEMO) -> list:
    """Groups of notes with identical content (same kind: closet or drawer), oldest first."""
    groups = defaultdict(list)
    for p in _notes(memo):
        text = p.read_text(errors="ignore")
        groups[(p.parent.name, content_key(text))].append((_age_key(p, text), p))
    return [[p for _, p in sorted(g)] for g in groups.values() if len(g) > 1]


def same_summary_groups(memo: Path = MEMO) -> list:
    """Closets whose SUMMARY lines match but bodies differ: near-duplicates for the agent to merge."""
    groups = defaultdict(list)
    for p in memo.rglob("closets/*.md"):
        m = SUMMARY.search(p.read_text(errors="ignore"))
        if m:
            groups[" ".join(m.group(1).split())[:200]].append(p)
    return [sorted(g) for g in groups.values() if len(g) > 1]


def unsupported_quotes(memo: Path = MEMO) -> list:
    """Closets whose capture-time quote was not found verbatim in the chat (QUOTE_CHECK line)."""
    out = []
    for p in sorted(memo.rglob("closets/*.md")):
        text = p.read_text(errors="ignore")
        if "\nQUOTE_CHECK:" in text:
            src = re.search(r"^SOURCE:\s*(\S+)", text, re.M)
            out.append(f"- {p} ({src.group(1) if src else 'no source'})")
    return out


def _char_limit(config: Path, key: str, default: int) -> int:
    m = re.search(rf"^\s*{key}:\s*(\d+)", config.read_text(), re.M) if config.exists() else None
    return int(m.group(1)) if m else default


def core_memory_findings(hermes: Path = HERMES) -> list:
    """Core memory files near or over their char limit — at the limit the memory tool stops saving."""
    out = []
    for home in [hermes, *sorted((hermes / "profiles").glob("*"))]:
        cfg = home / "config.yaml"
        for name, key, default in (("MEMORY.md", "memory_char_limit", 2200),
                                   ("USER.md", "user_char_limit", 1375)):
            f = home / "memories" / name
            if not f.exists():
                continue
            size, limit = len(f.read_text()), _char_limit(cfg, key, default)
            if size * 100 >= limit * CORE_FULL_PCT:
                out.append(f"- {f}: {size}/{limit} chars ({size * 100 // limit}%)")
    return out


def dedupe(memo: Path = MEMO, apply: bool = False) -> list:
    """Exact duplicates to drop, keeping the oldest of each group. Deletes only with apply=True."""
    drop = [p for g in duplicate_groups(memo) for p in g[1:]]
    if apply:
        for p in drop:
            p.unlink()
    return drop


def _section(lines: list, title: str, items: list):
    lines.append(f"\n### {title} ({len(items)})")
    lines.extend(items[:LIST_MAX])
    if len(items) > LIST_MAX:
        lines.append(f"- … {len(items) - LIST_MAX} more")


def report() -> str:
    lines = ["## Palace audit findings"]
    contra = MEMO / "contradictions.md"
    unresolved = [line for line in contra.read_text().splitlines()
                  if line.strip().endswith("unresolved")] if contra.exists() else []
    _section(lines, "Unresolved contradictions", unresolved)
    cutoff = datetime.now() - timedelta(days=STALE_DAYS)
    stale = []
    for p in PLAYBOOKS.glob("*.md"):
        m = re.search(r"\*\*Last verified:\*\*\s*(\d{4}-\d{2}-\d{2})", p.read_text())
        if m and datetime.strptime(m.group(1), "%Y-%m-%d") < cutoff:
            stale.append(f"- {p} (last verified {m.group(1)})")
    _section(lines, "Stale playbooks", stale)
    _section(lines, "Core memory near/over char limit", core_memory_findings())
    dupes = duplicate_groups()
    _section(lines, "Exact-duplicate notes (run audit_prep.py --dedupe --apply after a snapshot)",
             [f"- keep {g[0]} drop {len(g) - 1}: {', '.join(str(p) for p in g[1:3])}"
              for g in dupes])
    _section(lines, "Facts whose quote is not in the source chat (verify against SOURCE)",
             unsupported_quotes())
    _section(lines, "Same-summary closets (merge, keep the newest facts)",
             [f"- {' <~> '.join(str(p) for p in g[:3])}" for g in same_summary_groups()])
    wings_dir = MEMO / "wings"
    empty = [f"- {w}" for w in (sorted(wings_dir.iterdir()) if wings_dir.exists() else [])
             if w.is_dir() and not any(w.rglob("*.md"))]
    _section(lines, "Empty wings", empty)
    unrouted = sum(1 for _ in (wings_dir / UNROUTED_WING).rglob("*.md")) if wings_dir.exists() else 0
    lines.append(f"\n### Unrouted notes in {UNROUTED_WING}: {unrouted}")
    return "\n".join(lines)


def _self_test():
    with tempfile.TemporaryDirectory() as tmp:
        memo = Path(tmp)
        room = memo / "wings/wing_x/rooms/ssh/closets"
        room.mkdir(parents=True)
        body = "TOPIC: ssh\nTYPE: events\nSUMMARY: Woo order -> n8n -> Moodle enrol\nPEOPLE: -\n"
        (room / "closet_0001.md").write_text(f"DATE: 2026-07-13\n{body}CONFIDENCE: 4\nSOURCE: session:1\n")
        (room / "closet_0002.md").write_text(f"DATE: 2026-07-17\n{body}CONFIDENCE: 3\nSOURCE: session:9\n")
        (room / "closet_0004.md").write_text(f"DATE: 2026-07-19\n{body}PROJECTS: b, a\n")
        (room / "closet_0005.md").write_text(f"DATE: 2026-07-20\n{body}PROJECTS: a, b\n")
        (room / "closet_0003.md").write_text("DATE: 2026-07-18\nTOPIC: ssh\nSUMMARY: Woo order -> n8n -> Moodle enrol\nPEOPLE: Regard\n"
                                             "SOURCE: session:5-9\nQUOTE: \"made up\"\nQUOTE_CHECK: not found in source\n")
        groups = duplicate_groups(memo)
        assert sorted([p.name for p in g] for g in groups) == [
            ["closet_0001.md", "closet_0002.md"], ["closet_0004.md", "closet_0005.md"]], groups
        assert len(same_summary_groups(memo)[0]) == 5
        flagged = unsupported_quotes(memo)
        assert len(flagged) == 1 and "closet_0003.md (session:5-9)" in flagged[0], flagged
        assert sorted(p.name for p in dedupe(memo)) == ["closet_0002.md", "closet_0005.md"]
        assert (room / "closet_0002.md").exists()
        dedupe(memo, apply=True)
        assert sorted(p.name for p in room.iterdir()) == ["closet_0001.md", "closet_0003.md", "closet_0004.md"]

        home = memo / "hermes"
        (home / "memories").mkdir(parents=True)
        (home / "config.yaml").write_text("memory:\n  memory_char_limit: 100\n  user_char_limit: 100\n")
        (home / "memories/MEMORY.md").write_text("x" * 95)
        (home / "memories/USER.md").write_text("x" * 10)
        found = core_memory_findings(home)
        assert len(found) == 1 and "MEMORY.md: 95/100" in found[0], found
    r = report()
    assert "Unresolved contradictions" in r and "Exact-duplicate notes" in r and "quote is not" in r
    print("self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        _self_test()
    elif "--dedupe" in sys.argv:
        apply = "--apply" in sys.argv
        dropped = dedupe(apply=apply)
        for p in dropped:
            print(p)
        print(f"{'removed' if apply else 'would remove'} {len(dropped)} exact-duplicate notes",
              file=sys.stderr)
    else:
        print(report())
