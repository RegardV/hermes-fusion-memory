#!/usr/bin/env python3
"""Incremental embedding index over palace closets + playbooks.
update() embeds new/changed files (content-hash keyed); search() is
brute-force cosine — fine at ~1k files. ponytail: move to a vector lib
only if the palace grows past ~50k files.
Self-check: python3 embed_index.py --self-test  (needs Ollama up)
"""
import hashlib
import json
import math
import os
import sqlite3
import sys
import urllib.request
from pathlib import Path

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
MEMO = HERMES / "memory-palace"
PLAYBOOKS = HERMES / "playbooks"
DB = MEMO / "embed.db"
OLLAMA = "http://localhost:11434/api/embeddings"
MODEL = "nomic-embed-text"

_CACHE = {"mtime": None, "rows": []}  # rows: [(path, vec, norm), ...]


def embed(text: str, timeout: int = 20):
    """Return a 768-float vector, or None if Ollama is unreachable."""
    body = json.dumps({"model": MODEL, "prompt": text[:2000]}).encode()
    req = urllib.request.Request(OLLAMA, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)["embedding"]
    except Exception:
        return None


def _conn():
    conn = sqlite3.connect(str(DB))
    conn.execute("CREATE TABLE IF NOT EXISTS embeddings "
                 "(path TEXT PRIMARY KEY, hash TEXT, vec TEXT)")
    return conn


def _files():
    yield from MEMO.rglob("closets/*.md")
    yield from (p for p in PLAYBOOKS.glob("*.md") if p.name != "README.md")


def update() -> int:
    """Embed new/changed files. Returns count embedded. Safe to rerun."""
    conn = _conn()
    known = dict(conn.execute("SELECT path, hash FROM embeddings"))
    done = 0
    for p in _files():
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        h = hashlib.sha256(text.encode()).hexdigest()
        if known.get(str(p)) == h:
            continue
        vec = embed(text)
        if vec is None:
            break  # Ollama down — stop, retry next run
        conn.execute("INSERT OR REPLACE INTO embeddings VALUES (?,?,?)",
                     (str(p), h, json.dumps(vec)))
        done += 1
    stale = set(known) - {str(p) for p in _files()}
    for s in stale:
        conn.execute("DELETE FROM embeddings WHERE path = ?", (s,))
    conn.commit()
    conn.close()
    return done


def _rows():
    """Cached (path, vec, norm) rows, reloaded when embed.db's mtime changes."""
    try:
        mtime = DB.stat().st_mtime
    except OSError:
        return []
    if _CACHE["mtime"] != mtime:
        conn = _conn()
        rows = []
        for path, _h, vec_json in conn.execute("SELECT * FROM embeddings"):
            v = json.loads(vec_json)
            rows.append((path, v, math.sqrt(sum(x * x for x in v))))
        conn.close()
        _CACHE["mtime"] = mtime
        _CACHE["rows"] = rows
    return _CACHE["rows"]


def search(query_vec, top_k: int = 3):
    """Brute-force cosine over the index -> [(score, path)] best-first."""
    if not query_vec or not DB.exists():
        return []
    qn = math.sqrt(sum(x * x for x in query_vec))
    hits = []
    for path, v, vn in _rows():
        dot = sum(a * b for a, b in zip(query_vec, v))
        if qn and vn:
            hits.append((dot / (qn * vn), path))
    return sorted(hits, reverse=True)[:top_k]


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        v = embed("moodle cache warm-up")
        assert v and len(v) == 768, "ollama embedding contract"
        n = update()
        top = search(v)
        assert top and top[0][0] > 0.3, f"search returned {top[:1]}"
        print(f"self-test OK ({n} embedded this run)")
    else:
        print(f"embedded {update()} new/changed files")
