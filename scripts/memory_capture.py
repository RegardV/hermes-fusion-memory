#!/usr/bin/env python3
"""Capture decisions, preferences, and facts from recent session messages.

Writes one JSON file per run into ~/.hermes/memory-palace/captures/.
Extracts entities (people, projects, topics) and relationships.
"""

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
CAPTURES_DIR = HERMES / "memory-palace" / "captures"
SESSIONS_DB = HERMES / "state.db"

# ── Classification ──────────────────────────────────────────

DECISION_KW = ["we decided", "we chose", "we agreed", "the decision",
               "let's go with", "going with"]
PREF_KW = ["prefer", "dislike", "always", "never", "habit", "i'd rather"]
EVENT_KW = ["happened", "deployed", "launched", "released", "debugged",
            "shipped", "rolled out"]
DISC_KW = ["found out", "discovered", "turns out", "learned",
           "it seems", "realized"]
ADVICE_KW = ["suggest", "recommend", "should", "would be better", "better to"]

def classify(text: str) -> str | None:
    """Return category or None."""
    t = text.lower()
    if any(k in t for k in DECISION_KW):
        return "decision"
    if any(k in t for k in PREF_KW) and not any(k in t for k in DECISION_KW):
        return "preference"
    if any(k in t for k in EVENT_KW):
        return "event"
    if any(k in t for k in DISC_KW):
        return "discovery"
    if any(k in t for k in ADVICE_KW):
        return "advice"
    return None

# ── Entity extraction ──────────────────────────────────────

# Family members
PEOPLE = {"regard", "lize", "luane", "zoe"}

# Known projects
PROJECTS = {"founders", "ccp", "citychangers", "inkpyrus", "moodle",
            "mempalace", "fusion", "hermes", "ponytail", "opencut"}

# Common topics
TOPICS = {"auth", "graphql", "ci-pipeline", "database", "deployment",
          "testing", "api", "frontend", "backend", "infrastructure",
          "security", "billing", "analytics", "docker", "kubernetes",
          "memory", "memory-palace", "knowledge-graph", "narration"}

def extract_entities(text: str) -> dict:
    """Extract people, projects, topics from text."""
    words = re.findall(r"\b[a-zA-Z]+\b", text.lower())
    people = {w.capitalize() for w in words if w in PEOPLE}
    projects = {w for w in words if w in PROJECTS}
    topics = {w for w in words if w in TOPICS}
    # Compound topics
    for m in re.finditer(r"\b[a-z]+-[a-z]+\b", text.lower()):
        if m.group() in TOPICS or any(p in TOPICS for p in m.group().split("-")):
            topics.add(m.group())
    return {"people": list(people), "projects": list(projects), "topics": list(topics)}

def compress(text: str, max_len: int = 300) -> str:
    """Strip whitespace, truncate if needed."""
    s = " ".join(text.split())
    if len(s) > max_len:
        s = s[:max_len] + "..."
    return s

# ── Read sessions ──────────────────────────────────────────

def get_messages(limit: int = 50) -> list[str]:
    """Recent user+assistant messages from state.db."""
    if not SESSIONS_DB.exists():
        return []
    conn = sqlite3.connect(str(SESSIONS_DB))
    c = conn.cursor()
    c.execute("""
        SELECT content FROM messages
        WHERE role IN ('user', 'assistant')
        ORDER BY id DESC
        LIMIT ?
    """, (limit,))
    rows = [r[0] for r in c.fetchall()]
    conn.close()
    return rows

# ── Main ───────────────────────────────────────────────────

def capture(dry_run: bool = False) -> list[dict]:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)

    messages = get_messages()
    if not messages:
        print("No messages found.")
        return []

    messages.reverse()

    entries = []
    for msg in messages:
        cat = classify(msg)
        if cat:
            entities = extract_entities(msg)
            entries.append({
                "type": cat,
                "summary": compress(msg),
                "verbatim": msg.strip(),
                "entities": entities,
            })

    if not entries:
        print("No classifiable entries found.")
        return []

    payload = {
        "ts": datetime.now().isoformat(),
        "count": len(entries),
        "entries": entries,
    }

    if not dry_run:
        path = CAPTURES_DIR / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        path.write_text(json.dumps(payload, indent=2))
        print(f"Captured {len(entries)} entries -> {path}")
    else:
        print(f"[dry-run] Would capture {len(entries)} entries:")
        for e in entries:
            print(f"  [{e['type']}] {e['summary'][:100]}")

    return entries

def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--status", action="store_true")
    p.add_argument("--search", type=str)
    args = p.parse_args()

    if args.status:
        files = sorted(CAPTURES_DIR.glob("*.json")) if CAPTURES_DIR.exists() else []
        total = sum(json.loads(f.read_text())["count"] for f in files)
        print(f"Captures: {len(files)} files, {total} entries")
        return

    if args.search:
        q = args.search.lower()
        found = 0
        for f in CAPTURES_DIR.glob("*.json"):
            data = json.loads(f.read_text())
            for e in data["entries"]:
                if q in e["summary"].lower():
                    found += 1
                    print(f"[{f.name}] [{e['type']}] {e['summary'][:120]}")
        print(f"Found {found} match(es)")
        return

    capture(dry_run=args.dry_run)

if __name__ == "__main__":
    main()
