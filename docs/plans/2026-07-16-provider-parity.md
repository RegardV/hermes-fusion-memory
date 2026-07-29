# Provider-Parity Upgrades Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Each task is self-contained — execute with ONLY that task's text plus Global Constraints in context (token-optimal; do not load the whole plan per worker).

**Goal:** Close the three gaps between fusion-memory and Hermes' Layer-4 memory providers: semantic retrieval, real-time capture, and reasoning (contradictions + self-healing).

**Architecture:** Five independent upgrades compiled as an atomic task graph. Lexical recall gains alias expansion (n1) then hybrid vector search via a local Ollama embedding model (n5a→n5b→n5c). Capture gains a session-end trigger (n2). The knowledge graph gains write-time contradiction logging (n3) feeding a nightly LLM audit job (n4). All changes keep the existing `recall()` / `run_hook()` interfaces so the plugin and cron pipeline are untouched except where stated.

**Tech Stack:** Python 3 stdlib only (urllib for Ollama HTTP), SQLite, Ollama + `nomic-embed-text` (the only new dependency), Hermes cron.

## Global Constraints

- Live source of truth is `~/.hermes/scripts/*.py`; the repo at `~/.hermes/plugins/fusion-memory/` keeps reference copies in `scripts/` — refresh copies before every commit (n6 does the final sync; per-task commits copy only files that task touched).
- No new Python packages in any venv. Embeddings go over HTTP to `http://localhost:11434`.
- Every recall-path failure must degrade silently to the previous behavior (lexical-only, no injection) — a broken upgrade must never break a turn. Wrap new I/O in try/except.
- Each task leaves ONE runnable check (extend the script's `--self-test`, or an `assert`-based `if __name__ == "__main__"` block). No test frameworks.
- Git repo: `~/.hermes/plugins/fusion-memory` (branch `main`, pushes to `RegardV/hermes-fusion-memory`). Commit message style: `feat:`/`fix:` conventional, no attribution footer.
- Hermes must be restarted (CLI re-open; gateway restart is the user's call) for plugin changes (n2) to take effect. Script changes (n1, n3, n5c) apply on the next hook/cron invocation without restart.

## Task Graph (ATG)

```
n1 aliases ─────────────┐
n2 session-end capture ─┤                     n1,n2,n3,n5a run in PARALLEL
n3 contradiction log ───┼──► n4 nightly audit (needs n3's contradictions.md)
n5a ollama setup ───────┴──► n5b embed indexer ──► n5c hybrid recall (needs n1's tokens())
                                            all ──► n6 sync repo + docs + commit
```

| node | tool/action | input interface | output interface |
|---|---|---|---|
| n1 | edit `recall_hook.py` | `tokens(text)->set` | same signature, alias-expanded set |
| n2 | edit plugin `__init__.py` | `on_session_end` hook API | detached capture run per session end |
| n3 | edit `memory_hook.py` | `KnowledgeGraph.add_triple(...)` | same signature + `contradictions.md` appends |
| n4 | new `audit_prep.py` + `hermes cron create` | palace files, kg.db, contradictions.md | nightly agent job `palace-audit` |
| n5a | bash install | — | Ollama serving `nomic-embed-text` on :11434 |
| n5b | new `embed_index.py` + 1-line hook in `memory_hook.py` | closet/playbook md files | `embeddings` table in `memory-palace/embed.db`; `search(vec)->[(score,path)]` |
| n5c | edit `recall_hook.py` | n1 `tokens()`, n5b `embed.db`, Ollama `/api/embeddings` | `recall(message)->str` (unchanged signature, hybrid results) |
| n6 | bash + git | all above done | repo synced, README updated, pushed |

**Thought-experiment findings (pre-validated):** (a) n1 and n5c edit the same file — serialized by the n1→n5c edge. (b) session-end capture (n2) can race the 30-min cron on the KG watermark — resolved with `flock` in n2. (c) contradiction logging must not fire for multi-valued predicates (`related_to`) — n3 restricts to a functional-predicate allowlist. (d) Ollama on the shared GPU: `nomic-embed-text` is 137M params (~300 MB) — negligible next to the local LLM; n5a verifies the local LLM still responds after install.

---

### Task n1: Alias expansion in `tokens()`

**Files:**
- Modify: `~/.hermes/scripts/recall_hook.py`
- Create: `~/.hermes/scripts/recall_aliases.json`

**Interfaces:**
- Consumes: existing `tokens(text) -> set` in `recall_hook.py`
- Produces: same `tokens()` signature; returned set additionally contains alias-mapped tokens. n5c relies on this exact function name.

- [ ] **Step 1: Create the alias map** (`~/.hermes/scripts/recall_aliases.json`) — the decoder ring from the infrastructure vault plus ops synonyms. Keys and values lowercase; a token maps to extra tokens to add:

```json
{
  "icc": ["innercanvas"],
  "innercanvascoaching": ["innercanvas"],
  "proj": ["project-a"],
  "pmb": ["polymarket", "lotterybot"],
  "polybeta": ["polymarket"],
  "pmm": ["hermes", "xrpl"],
  "marble_b": ["hermes", "xrpl"],
  "zhc": ["zai", "glm"],
  "wp": ["wordpress"],
  "wordpress": ["wp"],
  "deploy": ["push", "live", "release"],
  "push": ["deploy"],
  "release": ["deploy"],
  "live": ["deploy"],
  "lms": ["moodle"],
  "course": ["moodle"],
  "shop": ["woocommerce", "storefront"],
  "kb": ["vault", "obsidian"],
  "memory": ["palace", "recall"],
  "forge": ["project-b"]
}
```

- [ ] **Step 2: Add the failing check** — extend `self_test()` in `recall_hook.py` (before the final print):

```python
    assert "innercanvas" in tokens("push the icc site live"), "alias expansion"
    assert "deploy" in tokens("push the icc site live"), "synonym expansion"
```

- [ ] **Step 3: Run to verify it fails** — `python3 ~/.hermes/scripts/recall_hook.py --self-test` → expect `AssertionError: alias expansion`.

- [ ] **Step 4: Implement.** In `recall_hook.py`, after the `STOPWORDS` block add:

```python
ALIASES_FILE = Path("/home/regard/.hermes/scripts/recall_aliases.json")
try:
    ALIASES = json.loads(ALIASES_FILE.read_text())
except (OSError, json.JSONDecodeError):
    ALIASES = {}
```

Replace the body of `tokens()` with:

```python
def tokens(text: str) -> set:
    base = {t.rstrip("s") or t
            for t in re.findall(r"[a-z0-9][a-z0-9_-]{2,}", text.lower())
            if t not in STOPWORDS}
    for t in list(base):
        base.update(ALIASES.get(t, ()))
    return base
```

- [ ] **Step 5: Run to verify it passes** — `python3 ~/.hermes/scripts/recall_hook.py --self-test` → `self-test OK`.

- [ ] **Step 6: Commit** (repo copy + live file are synced for this task's files):

```bash
cp ~/.hermes/scripts/recall_hook.py ~/.hermes/scripts/recall_aliases.json ~/.hermes/plugins/fusion-memory/scripts/
cd ~/.hermes/plugins/fusion-memory && git add scripts/ && git commit -m "feat: alias + synonym expansion in recall tokens"
```

---

### Task n2: Session-end capture (real-time capture)

**Files:**
- Modify: `~/.hermes/plugins/fusion-memory/__init__.py` (this file IS live — plugins load from here)

**Interfaces:**
- Consumes: Hermes hook `on_session_end(session_id, completed, interrupted, model, platform, **kwargs)` (return ignored); existing `~/.hermes/scripts/memory_hook.py` CLI (no args = capture run, watermark-idempotent).
- Produces: a detached, flock-guarded capture process per session end. Nothing downstream consumes this.

- [ ] **Step 1: Write the failing check.** Append to the scratch test used for this plugin (`/tmp/.../test_plugin.py` pattern) or run inline:

```python
# after plugin.register(ctx):
assert "on_session_end" in ctx.hooks, "session-end capture hook registered"
```

Run: stub-ctx test → expect `AssertionError`.

- [ ] **Step 2: Implement.** In `__init__.py` `register()`, after the `pre_llm_call` registration add:

```python
    # --- Hook: capture on session end (real-time, cron is the backstop) ---
    def on_session_end(**kwargs):
        try:
            subprocess.Popen(
                ["flock", "-n", str(MEMO_DIR / ".capture.lock"),
                 "python3", str(SCRIPTS / "memory_hook.py")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
        except OSError:
            logger.exception("fusion-memory: session-end capture spawn failed")

    ctx.register_hook("on_session_end", on_session_end)
```

Add `import subprocess` to the imports.

`flock -n` skips silently if the 30-min cron (or another session's end) is already capturing — this is the race fix. `start_new_session=True` detaches it so session teardown is never delayed.

- [ ] **Step 3: Run the stub-ctx test to verify it passes.** Also fire the callback once and confirm a `memory_hook.py` process appears: `pgrep -af memory_hook.py`.

- [ ] **Step 4: Commit:**

```bash
cd ~/.hermes/plugins/fusion-memory && git add __init__.py && git commit -m "feat: session-end capture hook (flock-guarded, detached)"
```

---

### Task n3: Write-time contradiction detection

**Files:**
- Modify: `~/.hermes/scripts/memory_hook.py` (the `KnowledgeGraph.add_triple` method, ~line 91)

**Interfaces:**
- Consumes: existing `add_triple(self, subject, predicate, obj, valid_from=None)`; existing constant `CONTRADICTIONS_LOG = MEMO_DIR / "contradictions.md"`.
- Produces: same `add_triple` signature. Side effect: conflicting functional facts append a dated entry to `contradictions.md`. n4's audit reads that file.

- [ ] **Step 1: Write the failing check.** Add to the bottom of `memory_hook.py` a `--self-test` arg (mirroring recall_hook.py) in `main()`:

```python
    parser.add_argument("--self-test", action="store_true", help="Run self-checks")
```

and before the `if args.status:` chain:

```python
    if args.self_test:
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            kg = KnowledgeGraph(Path(td) / "kg.db")
            log = Path(td) / "contradictions.md"
            kg.add_triple("hermes", "runs_on", "port 8787", contradictions_log=log)
            kg.add_triple("hermes", "runs_on", "port 9999", contradictions_log=log)
            assert log.exists() and "port 8787" in log.read_text(), "contradiction logged"
            kg.add_triple("hermes", "related_to", "xrpl", contradictions_log=log)
            kg.add_triple("hermes", "related_to", "trading", contradictions_log=log)
            assert "trading" not in log.read_text(), "multi-valued predicate not flagged"
        print("self-test OK")
        return
```

- [ ] **Step 2: Run to verify it fails** — `python3 ~/.hermes/scripts/memory_hook.py --self-test` → `TypeError: add_triple() got an unexpected keyword argument`.

- [ ] **Step 3: Implement.** Above `class KnowledgeGraph` add:

```python
# Predicates where one subject should have ONE current value; anything else
# (related_to, mentions, ...) is multi-valued and never a contradiction.
FUNCTIONAL_PREDICATES = {"runs_on", "located_at", "uses_port", "hosted_on",
                         "status", "owned_by", "deployed_to", "version"}
```

Replace `add_triple` with:

```python
    def add_triple(self, subject: str, predicate: str, obj: str,
                   valid_from: Optional[str] = None,
                   contradictions_log: Optional[Path] = None):
        log = contradictions_log or CONTRADICTIONS_LOG
        conn = sqlite3.connect(str(self.path))
        c = conn.cursor()
        if predicate in FUNCTIONAL_PREDICATES:
            c.execute(
                "SELECT object, valid_from FROM triples WHERE subject = ? "
                "AND predicate = ? AND object != ? AND valid_until IS NULL",
                (subject, predicate, obj))
            for old_obj, old_from in c.fetchall():
                with open(log, "a") as fh:
                    fh.write(
                        f"- {datetime.now():%Y-%m-%d} **{subject} {predicate}**: "
                        f"existing `{old_obj}` (since {old_from}) vs new `{obj}` "
                        f"— unresolved\n")
        c.execute(
            "INSERT INTO triples (subject, predicate, object, valid_from) VALUES (?, ?, ?, ?)",
            (subject, predicate, obj, valid_from or datetime.now().strftime("%Y-%m-%d")),
        )
        conn.commit()
        conn.close()
```

(Resolution — closing `valid_until` on the loser — is deliberately left to the n4 audit agent, which has the judgment for it. `ponytail:` write-time code only detects.)

- [ ] **Step 4: Run to verify it passes** — `python3 ~/.hermes/scripts/memory_hook.py --self-test` → `self-test OK`. Also run `python3 ~/.hermes/scripts/memory_hook.py --status` to prove the normal path still works.

- [ ] **Step 5: Commit:**

```bash
cp ~/.hermes/scripts/memory_hook.py ~/.hermes/plugins/fusion-memory/scripts/
cd ~/.hermes/plugins/fusion-memory && git add scripts/memory_hook.py && git commit -m "feat: write-time contradiction logging for functional predicates"
```

---

### Task n4: Nightly self-healing audit  *(depends: n3)*

**Files:**
- Create: `~/.hermes/scripts/audit_prep.py`
- Run: `hermes cron create` (one command)

**Interfaces:**
- Consumes: palace files, `contradictions.md` (n3's format: lines ending `— unresolved`), playbook `**Last verified:**` lines.
- Produces: cron job `palace-audit` (03:00 daily, agent mode). `audit_prep.py` stdout is injected into the agent's prompt each run (Hermes `--script` default mode).

- [ ] **Step 0: Routing hygiene** (added mid-execution after finding technology-named wings like `wing_moodle` with redundant `rooms/moodle`): (a) constrain `EXTRACT_PROMPT`'s `project:` field in `memory_hook.py` so technologies (moodle, wordpress, docker, …) are topics, never projects; (b) add RESOLVER.md rule 2b: technologies are never wings — route to `wing_<project>/rooms/<technology>/`. Exact texts in `.superpowers/sdd/brief-n4.md` Step 0.

- [ ] **Step 1: Write `audit_prep.py`** — gathers the evidence; the agent does the judging:

```python
#!/usr/bin/env python3
"""Nightly palace audit prep — emits findings for the audit agent to fix.
Self-check: python3 audit_prep.py --self-test
"""
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

MEMO = Path("/home/regard/.hermes/memory-palace")
PLAYBOOKS = Path("/home/regard/.hermes/playbooks")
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
    empty = [f"- {w}" for w in (MEMO / "wings").iterdir()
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
```

- [ ] **Step 2: Run checks** — `python3 ~/.hermes/scripts/audit_prep.py --self-test` → `self-test OK`; then run without args and eyeball the report (expect 0 contradictions, 0 stale playbooks today).

- [ ] **Step 3: Create the cron job:**

```bash
hermes cron create --name palace-audit --script audit_prep.py --deliver local "0 3 * * *" \
"You are the nightly memory-palace self-healing audit (Fusion Brain pattern). Above is tonight's findings report. For each finding: (1) Contradictions — read both facts' closets, decide which is current, close the loser by editing ~/.hermes/memory-palace/contradictions.md (change 'unresolved' to 'resolved: kept X') and update the wrong closet text; (2) Stale playbooks — read the playbook; if the procedure looks obsolete move it to ~/.hermes/playbooks/archive/, else leave it; (3) Duplicate candidates — read both closets; if they describe the same fact, merge into the better-located one and delete the other; (4) Empty wings — delete the empty directories; (5) Topic-named wings — dissolve technology-named wings (RESOLVER.md rule 2b) by re-filing closets into the owning project's wing under rooms/<technology>/, max 3 wings per night; (6) Redundant rooms (wing_x/rooms/x) — merge or rename. Be conservative: when unsure, leave it and note why. Finish by updating the 'Last audit' line in ~/.hermes/memory-palace/HOME.md (add it if absent)."
```

- [ ] **Step 4: Verify** — `hermes cron list` shows `palace-audit` scheduled `0 3 * * *`. Optionally `hermes cron run palace-audit` once and read the delivered output.

- [ ] **Step 5: Commit:**

```bash
cp ~/.hermes/scripts/audit_prep.py ~/.hermes/plugins/fusion-memory/scripts/
cd ~/.hermes/plugins/fusion-memory && git add scripts/audit_prep.py && git commit -m "feat: nightly self-healing audit prep + cron job"
```

---

### Task n5a: Ollama + embedding model setup

**Files:** none (system setup). **This is the only task needing sudo/network — do it interactively, not via subagent.**

**Interfaces:**
- Produces: `POST http://localhost:11434/api/embeddings {"model":"nomic-embed-text","prompt":"..."}` → `{"embedding":[768 floats]}`. n5b and n5c consume exactly this.

- [ ] **Step 1: Install** — `curl -fsSL https://ollama.com/install.sh | sh` (installs binary + systemd service).
- [ ] **Step 2: Pull the model** — `ollama pull nomic-embed-text` (~274 MB).
- [ ] **Step 3: Verify the contract:**

```bash
curl -s http://localhost:11434/api/embeddings -d '{"model":"nomic-embed-text","prompt":"moodle cache"}' | python3 -c "import json,sys; v=json.load(sys.stdin)['embedding']; print(len(v))"
# Expected: 768
```

- [ ] **Step 4: Verify the local LLM is unaffected** — `curl -s --max-time 5 http://localhost:8000/v1/models | head -c 80` still returns the model list (GPU contention check; nomic-embed-text may also run CPU-only — either is fine).

---

### Task n5b: Embedding indexer  *(depends: n5a)*

**Files:**
- Create: `~/.hermes/scripts/embed_index.py`
- Modify: `~/.hermes/scripts/memory_hook.py` (2 lines at the end of `run_hook()`)

**Interfaces:**
- Consumes: n5a's HTTP contract; closet/playbook `*.md` files.
- Produces: SQLite `~/.hermes/memory-palace/embed.db`, table `embeddings(path TEXT PRIMARY KEY, hash TEXT, vec TEXT)` (vec = JSON list of 768 floats). Module functions n5c imports: `embed(text) -> list|None` and `search(query_vec, top_k=3) -> list[(score, path)]`.

- [ ] **Step 1: Write `embed_index.py`:**

```python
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
import sqlite3
import sys
import urllib.request
from pathlib import Path

MEMO = Path("/home/regard/.hermes/memory-palace")
PLAYBOOKS = Path("/home/regard/.hermes/playbooks")
DB = MEMO / "embed.db"
OLLAMA = "http://localhost:11434/api/embeddings"
MODEL = "nomic-embed-text"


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


def search(query_vec, top_k: int = 3):
    """Brute-force cosine over the index -> [(score, path)] best-first."""
    if not query_vec or not DB.exists():
        return []
    qn = math.sqrt(sum(x * x for x in query_vec))
    hits = []
    conn = _conn()
    for path, _h, vec_json in conn.execute("SELECT * FROM embeddings"):
        v = json.loads(vec_json)
        dot = sum(a * b for a, b in zip(query_vec, v))
        vn = math.sqrt(sum(x * x for x in v))
        if qn and vn:
            hits.append((dot / (qn * vn), path))
    conn.close()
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
```

- [ ] **Step 2: Run the failing check first** — `python3 ~/.hermes/scripts/embed_index.py --self-test` before writing `update()` would be the strict TDD order; practically: run it once expecting the assertions to pass end-to-end. First full index of ~900 closets takes a few minutes; expected final output `self-test OK (~900 embedded this run)`.

- [ ] **Step 3: Wire incremental updates into the 30-min cron.** At the end of `run_hook()` in `memory_hook.py` (after the final print), add:

```python
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        import embed_index
        embed_index.update()
    except Exception as e:
        print(f"embed index update skipped: {e}")
```

(`import sys` is needed at the top of `memory_hook.py` if absent.)

- [ ] **Step 4: Verify** — `python3 ~/.hermes/scripts/memory_hook.py --self-test` still passes; touch one closet file, run `python3 ~/.hermes/scripts/embed_index.py` → `embedded 1 new/changed files`.

- [ ] **Step 5: Commit:**

```bash
cp ~/.hermes/scripts/embed_index.py ~/.hermes/scripts/memory_hook.py ~/.hermes/plugins/fusion-memory/scripts/
cd ~/.hermes/plugins/fusion-memory && git add scripts/ && git commit -m "feat: incremental embedding index (ollama nomic-embed-text, sqlite)"
```

---

### Task n5c: Hybrid recall  *(depends: n1, n5b)*

**Files:**
- Modify: `~/.hermes/scripts/recall_hook.py` (the `recall()` function)

**Interfaces:**
- Consumes: n1's `tokens()`; n5b's `embed_index.embed()` / `embed_index.search()`; existing `score_file()`.
- Produces: `recall(message) -> str` — unchanged signature (plugin and shell callers untouched). Result now unions lexical + vector hits.

- [ ] **Step 1: Add the failing check** to `self_test()` in `recall_hook.py`:

```python
    hybrid = recall("theme styling loads slowly after purging on the lms")
    assert "[recall]" in hybrid, "vector fallback finds moodle cache closet"
```

(This phrasing shares almost no tokens with the closet text — lexical alone scores < 3 on content words; only the vector path finds it. If Ollama is down the test is allowed to soft-skip: wrap in `if _embed_ok():` as below.)

- [ ] **Step 2: Run to verify it fails** — `python3 ~/.hermes/scripts/recall_hook.py --self-test` → AssertionError (with Ollama up).

- [ ] **Step 3: Implement.** In `recall_hook.py` add near the top:

```python
import importlib.util as _ilu

def _embed_mod():
    try:
        spec = _ilu.spec_from_file_location(
            "embed_index", Path(__file__).parent / "embed_index.py")
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None

def _embed_ok() -> bool:
    m = _embed_mod()
    return bool(m and m.embed("ping", timeout=3))
```

In `recall()`, replace the memory-hits block so lexical and vector results are unioned:

```python
    # Memory-palace closets: lexical top 3 ∪ vector top 3 (dedup by path).
    mem_hits = sorted(
        ((s, p, snip) for p in MEMO_DIR.rglob("closets/*.md")
         for s, snip in [score_file(p, toks)] if s >= 3),
        key=lambda x: -x[0])[:3]
    seen = {str(p) for _s, p, _sn in mem_hits}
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
    for s, p, snip in mem_hits:
        parts.append(f"[recall] {p}: {snip}")
```

Add the tiny helper above `recall()`:

```python
def first_line(p: Path) -> str:
    try:
        return next((l.strip() for l in p.read_text(errors="ignore").splitlines()
                     if l.strip()), "")[:200]
    except OSError:
        return ""
```

And guard the new self-test line: `if _embed_ok():` before the hybrid assertions. **Degradation contract:** Ollama down ⇒ `_embed_mod().embed()` returns None ⇒ pure lexical behavior, identical to today.

- [ ] **Step 4: Run to verify it passes** — `python3 ~/.hermes/scripts/recall_hook.py --self-test` → `self-test OK`. Then time a live fire (budget: < 1 s):

```bash
time (echo '{"user_message":"theme styling loads slowly after purging on the lms"}' | python3 ~/.hermes/scripts/recall_hook.py)
```

- [ ] **Step 5: Commit:**

```bash
cp ~/.hermes/scripts/recall_hook.py ~/.hermes/plugins/fusion-memory/scripts/
cd ~/.hermes/plugins/fusion-memory && git add scripts/recall_hook.py && git commit -m "feat: hybrid lexical+vector recall with silent lexical fallback"
```

---

### Task n6: Sync, document, ship  *(depends: all)*

**Files:**
- Modify: `~/.hermes/plugins/fusion-memory/README.md`

- [ ] **Step 1: Final repo sync** — `diff -q ~/.hermes/scripts/recall_hook.py ~/.hermes/plugins/fusion-memory/scripts/recall_hook.py` etc. for all five scripts; copy any strays.
- [ ] **Step 2: Update README** — in *Design notes / known ceilings*, replace the "Lexical, not semantic" bullet with a "Hybrid retrieval" bullet (lexical + nomic-embed-text vectors, lexical-only fallback when Ollama is down); add `audit_prep.py`/`embed_index.py`/`recall_aliases.json` to the repository-layout tree; add a "Nightly audit" row to the cron table; note the new `on_session_end` capture under "What the plugin registers".
- [ ] **Step 3: Full regression pass:**

```bash
python3 ~/.hermes/scripts/recall_hook.py --self-test        # expect: self-test OK
python3 ~/.hermes/scripts/memory_hook.py --self-test        # expect: self-test OK
python3 ~/.hermes/scripts/audit_prep.py --self-test         # expect: self-test OK
python3 ~/.hermes/scripts/embed_index.py --self-test        # expect: self-test OK (0 embedded)
python3 /tmp/**/test_plugin.py                              # stub-ctx: hooks incl. on_session_end
hermes cron list                                            # palace-audit + 2 existing jobs
```

- [ ] **Step 4: Commit and push:**

```bash
cd ~/.hermes/plugins/fusion-memory && git add -A && git commit -m "docs: provider-parity upgrades (hybrid recall, session-end capture, contradictions, nightly audit)" && git push
```

- [ ] **Step 5: Restart** — reopen the Hermes CLI (picks up the plugin's new session-end hook); remind the user the gateway needs its restart for the same.
