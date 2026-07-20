#!/usr/bin/env python3
"""Nightly palace audit prep — emits findings for the audit agent to fix.
Self-check: python3 audit_prep.py --self-test
"""
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
MEMO = HERMES / "memory-palace"
PLAYBOOKS = HERMES / "playbooks"
STALE_DAYS = 90


def first_lines(p: Path, n: int = 3) -> str:
    try:
        return " / ".join(l.strip() for l in p.read_text().splitlines()[:n] if l.strip())
    except OSError:
        return ""


def duplicate_candidates() -> list:
    """Closet pairs whose first-line summaries share >=6 significant words.
    ponytail: O(n^2) word-overlap; swap for embed.db cosine if it gets slow."""
    closets = [(p, set(re.findall(r"[a-z]{4,}", first_lines(p, 2).lower())))
               for p in MEMO.rglob("closets/*.md")]
    out = []
    for i, (p1, w1) in enumerate(closets):
        for p2, w2 in closets[i + 1:]:
            if len(w1 & w2) >= 6:
                out.append(f"{p1} <~> {p2}")
    return out[:20]


def report() -> str:
    lines = ["## Palace audit findings", ""]
    contra = MEMO / "contradictions.md"
    unresolved = [l for l in contra.read_text().splitlines()
                  if l.strip().endswith("unresolved")] if contra.exists() else []
    lines.append(f"### Unresolved contradictions ({len(unresolved)})")
    lines.extend(unresolved[:20])
    cutoff = datetime.now() - timedelta(days=STALE_DAYS)
    stale = []
    for p in PLAYBOOKS.glob("*.md"):
        m = re.search(r"\*\*Last verified:\*\*\s*(\d{4}-\d{2}-\d{2})", p.read_text())
        if m and datetime.strptime(m.group(1), "%Y-%m-%d") < cutoff:
            stale.append(f"- {p} (last verified {m.group(1)})")
    lines.append(f"\n### Stale playbooks ({len(stale)})")
    lines.extend(stale)
    dupes = duplicate_candidates()
    lines.append(f"\n### Duplicate-candidate closets ({len(dupes)})")
    lines.extend(f"- {d}" for d in dupes)
    wings_dir = MEMO / "wings"
    empty = [f"- {w}" for w in (sorted(wings_dir.iterdir()) if wings_dir.exists() else [])
             if w.is_dir() and not any(w.rglob("*.md"))]
    lines.append(f"\n### Empty wings ({len(empty)})")
    lines.extend(empty)
    return "\n".join(lines)


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        r = report()
        assert "Unresolved contradictions" in r and "Stale playbooks" in r
        print("self-test OK")
    else:
        print(report())
