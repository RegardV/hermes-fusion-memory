#!/usr/bin/env python3
"""pre_llm_call shell hook — inject relevant memory + playbook before a task.

Reads the hook payload from stdin, token-scores the user message against
memory-palace closets and ~/.hermes/playbooks/, and prints
{"context": "..."} for Hermes to append to the turn. Silent (no output)
when nothing relevant is found.

Self-check: python3 recall_hook.py --self-test
"""

import json
import re
import sys
from pathlib import Path

MEMO_DIR = Path("/home/regard/.hermes/memory-palace")
PLAYBOOKS = Path("/home/regard/.hermes/playbooks")

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "to", "of", "in", "on", "for",
    "and", "or", "it", "this", "that", "with", "can", "we", "you", "i",
    "do", "how", "what", "please", "ok", "about", "at", "be", "as", "my",
}

ALIASES_FILE = Path("/home/regard/.hermes/scripts/recall_aliases.json")
try:
    ALIASES = json.loads(ALIASES_FILE.read_text())
except (OSError, json.JSONDecodeError):
    ALIASES = {}

MAX_CONTEXT = 1800  # chars injected per turn, keep the tax small
MIN_MSG_LEN = 20    # skip smalltalk


def tokens(text: str) -> set:
    base = {t.rstrip("s") or t
            for t in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", text.lower())
            if t not in STOPWORDS}
    for t in list(base):
        base.update(ALIASES.get(t, ()))
    return base


def score_file(path: Path, toks: set) -> tuple:
    """Return (score, snippet). Filename hits weigh 3x."""
    try:
        text = path.read_text(errors="ignore")
    except OSError:
        return 0, ""
    low = text.lower()
    name = path.stem.lower()
    score = sum(3 for t in toks if t in name) + sum(1 for t in toks if t in low)
    if not score:
        return 0, ""
    lines = [l.strip() for l in text.splitlines()
             if l.strip() and any(t in l.lower() for t in toks)]
    return score, " | ".join(lines[:2])[:200]


def recall(message: str) -> str:
    toks = tokens(message)
    if not toks:
        return ""
    parts = []

    # Playbooks first — an exact working recipe beats raw memory.
    pb_hits = sorted(
        ((s, p) for p in PLAYBOOKS.glob("*.md") if p.name != "README.md"
         for s, _ in [score_file(p, toks)] if s >= 3),
        reverse=True)
    if pb_hits:
        best = pb_hits[0][1]
        parts.append(f"[recall] Playbook exists: {best} — read it and follow "
                     "it; amend it with anything new you learn before finishing.")
    else:
        parts.append("[recall] No playbook matched this request. If this task is "
                     "a repeatable procedure: first `ls ~/.hermes/playbooks/` and "
                     "check whether an existing playbook already covers it under a "
                     "different name — amend that one if so; only otherwise write "
                     "a new ~/.hermes/playbooks/<slug>.md (format in README.md).")

    # Memory-palace closets: top 3.
    mem_hits = sorted(
        ((s, p, snip) for p in MEMO_DIR.rglob("closets/*.md")
         for s, snip in [score_file(p, toks)] if s >= 3),
        key=lambda x: -x[0])[:3]
    for s, p, snip in mem_hits:
        parts.append(f"[recall] {p}: {snip}")

    if not mem_hits and not pb_hits:
        return ""
    return "\n".join(parts)[:MAX_CONTEXT]


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return
    msg = payload.get("user_message") or payload.get("extra", {}).get("user_message", "")
    if not isinstance(msg, str) or len(msg) < MIN_MSG_LEN:
        return
    ctx = recall(msg)
    if ctx:
        print(json.dumps({"context": ctx}))


def self_test():
    assert "playbook" in tokens("How do we build playbooks?")
    assert "the" not in tokens("the quick fox")
    out = recall("moodle cache warm-up on sg1 hermesforge")
    assert out == "" or "[recall]" in out
    short = recall("ok")
    assert short == ""
    assert "innercanvas" in tokens("push the icc site live"), "alias expansion"
    assert "deploy" in tokens("push the icc site live"), "synonym expansion"
    print("self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        main()
