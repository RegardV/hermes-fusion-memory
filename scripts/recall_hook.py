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
import sqlite3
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
KG_DB = MEMO_DIR / "kg.db"
MAX_GRAPH_CHARS = 400  # sub-budget for graph edges inside MAX_CONTEXT
MAX_EDGES = 5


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


def graph_edges(toks: set) -> list:
    """1-hop open edges whose subject matches a query token.

    This is what makes recall graph-grounded rather than similarity-only:
    closets answer "what did we write about this", edges answer "what is this
    connected to". Degrades silently — same contract as the vector path.
    """
    if not KG_DB.exists() or not toks:
        return []
    try:
        conn = sqlite3.connect(f"file:{KG_DB}?mode=ro", uri=True)
        try:
            aliases = dict(conn.execute(
                "SELECT alias, canonical FROM entity_aliases"))
        except sqlite3.Error:
            aliases = {}  # pre-migration palace
        wanted = set(toks) | {aliases[t] for t in toks if t in aliases}
        scored = []
        for s, p, o in conn.execute(
                "SELECT subject, predicate, object FROM triples "
                "WHERE valid_until IS NULL"):
            # Word-set intersection, not substring: substring matching let the
            # query token "use" hit the subject "User" and outrank "Qwen LLM".
            hits = len(wanted & tokens(s))
            if hits:
                scored.append((hits, f"[graph] {s} -[{p}]-> {o}"))
        conn.close()
    except sqlite3.Error:
        return []
    out, used = [], 0
    for _h, line in sorted(scored, key=lambda x: -x[0]):
        if line in out:
            continue
        if used + len(line) > MAX_GRAPH_CHARS or len(out) >= MAX_EDGES:
            break
        out.append(line)
        used += len(line)
    return out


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

    edges = graph_edges(toks)
    parts.extend(edges)

    if not mem_hits and not pb_hits and not edges:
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
    # Content-agnostic: a shipped plugin must not assert against whatever
    # happens to be in this install's palace.
    out = recall("cache warm-up on the staging host")
    assert out == "" or "[recall]" in out
    short = recall("ok")
    assert short == ""
    assert "palace" in tokens("search my memory store"), "alias expansion (json)"
    assert "deploy" in tokens("push the site live"), "synonym expansion"

    # Graph expansion: budgets hold, unknown entities yield nothing, and a
    # missing/legacy kg.db degrades silently rather than raising.
    assert graph_edges(set()) == []
    assert graph_edges({"zzzznotarealentity"}) == []
    # Substring bleed regression: "use" must not match the subject "User".
    assert not any("] User " in e for e in graph_edges({"use"})), "substring bleed"
    edges = graph_edges(tokens("which port does the media container run on"))
    assert all(e.startswith("[graph] ") for e in edges), edges
    assert len(edges) <= MAX_EDGES, edges
    assert sum(len(e) for e in edges) <= MAX_GRAPH_CHARS, edges
    if _embed_ok():
        # Vector path must return a well-formed result or nothing — asserting a
        # hit would depend on this install's palace contents.
        hybrid = recall("theme styling loads slowly after purging the cache")
        assert hybrid == "" or "[recall]" in hybrid, "vector path malformed"
    print("self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        main()
