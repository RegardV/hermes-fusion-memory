#!/usr/bin/env python3
"""pre_llm_call shell hook — inject relevant memory + playbook before a task.

Reads the hook payload from stdin, token-scores the user message against
memory-palace closets and ~/.hermes/playbooks/, and prints
{"context": "..."} for Hermes to append to the turn. Silent (no output)
when nothing relevant is found.

Self-check: python3 recall_hook.py --self-test
"""

import importlib.util as _ilu
import json
import os
import re
import sys
from pathlib import Path

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
MEMO_DIR = HERMES / "memory-palace"
PLAYBOOKS = HERMES / "playbooks"

STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "to", "of", "in", "on", "for",
    "and", "or", "it", "this", "that", "with", "can", "we", "you", "i",
    "do", "how", "what", "please", "ok", "about", "at", "be", "as", "my",
}

ALIASES_FILE = HERMES / "scripts" / "recall_aliases.json"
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


_EM = None


def _embed_mod():
    global _EM
    if _EM is not None:
        return _EM
    try:
        spec = _ilu.spec_from_file_location(
            "embed_index", Path(__file__).parent / "embed_index.py")
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _EM = mod
        return _EM
    except Exception:
        return None


def _embed_ok() -> bool:
    m = _embed_mod()
    return bool(m and m.embed("ping", timeout=3))


def first_line(p: Path) -> str:
    try:
        return next((l.strip() for l in p.read_text(errors="ignore").splitlines()
                     if l.strip()), "")[:200]
    except OSError:
        return ""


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

    # Memory-palace closets: lexical top 3 ∪ vector top 3 (dedup by path).
    mem_hits = sorted(
        ((s, p, snip) for p in MEMO_DIR.rglob("closets/*.md")
         for s, snip in [score_file(p, toks)] if s >= 3),
        key=lambda x: -x[0])[:3]
    seen = {str(p) for _s, p, _sn in mem_hits}
    try:
        em = _embed_mod()
        if em is not None:
            qv = em.embed(message, timeout=5)
            if qv:
                for score, path in em.search(qv, top_k=3):
                    if score >= 0.55 and path not in seen:
                        p = Path(path)
                        _s, snip = score_file(p, toks)
                        mem_hits.append((score, p, snip or first_line(p)))
                        seen.add(path)
    except Exception:
        pass  # vector path degrades to lexical-only mem_hits already computed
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
    assert "palace" in tokens("search my memory store"), "alias expansion (json)"
    assert "deploy" in tokens("push the site live"), "synonym expansion"
    if _embed_ok():
        hybrid = recall("theme styling loads slowly after purging on the lms")
        assert "[recall]" in hybrid, "vector fallback finds moodle cache closet"
    print("self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        main()
