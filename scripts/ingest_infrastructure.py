#!/usr/bin/env python3
"""Delta ingest: infrastructure vault (central core) -> memory palace.

Stage 2 of the memory pipeline. Stage 1 (~/infrastructure/.sync/run-sync.sh) scans
your machines nightly and git-commits the vault. This consumes the vault's git
deltas: only paragraphs changed since the last ingest, deduped by content hash, so
re-runs and the daily cron can never duplicate.

Design (fixes the old full-reimport that fought the nightly audit):
  - DELTA-scoped: `git diff <last_ingested>..HEAD` -> only files the scan touched.
  - IDEMPOTENT: content-hash manifest -> a paragraph already ingested is skipped,
    even on a manual full run.
  - RULE 2b: technologies are topics (rooms), never project-wings. Tech/infra facts
    with no owning project land in wing_general/rooms/<tech>, not wing_familie.
  - FIRST RUN with no state records a baseline (current HEAD + hashes of all current
    paragraphs) and imports nothing — the palace is assumed already caught up.

State: ~/.hermes/memory-palace/.ingest_state.json (gitignored):
  {"last_commit": "<vault sha>", "hashes": ["<sha256 of each ingested paragraph>", ...]}
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

# ──────────────────────────────────────────────────────────────
# Paths (env-overridable, system-agnostic)
# ──────────────────────────────────────────────────────────────

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
INFRA_VAULT = Path(os.environ.get("INFRA_VAULT", Path.home() / "infrastructure"))
MEMO_DIR = HERMES / "memory-palace"
KG_DB = MEMO_DIR / "kg.db"
STATE_FILE = MEMO_DIR / ".ingest_state.json"

# Index/summary files that are navigation, not content.
SKIP_NAMES = {"Home.md", "Memory Hub.md", "Memory Processing Status.md"}

# ──────────────────────────────────────────────────────────────
# Entity seeds  (rule 2b: technologies live in TOPICS, never PROJECTS)
# ──────────────────────────────────────────────────────────────

# Entity vocabulary is DATA, not code — it lives in ingest_entities.json so the
# script ships system-agnostic and each user supplies their own people/projects.
# Technologies belong in `topics` (they become rooms), never `projects` (rule 2b).
ENTITIES_FILE = Path(os.environ.get(
    "INGEST_ENTITIES", HERMES / "scripts" / "ingest_entities.json"))

DEFAULT_TOPICS = [
    "auth", "graphql", "ci-pipeline", "database", "deployment", "testing",
    "api", "frontend", "backend", "infrastructure", "security", "billing",
    "analytics", "docker", "kubernetes", "memory", "knowledge-graph",
    "moodle", "wordpress", "caddy", "nginx", "ssh", "tunnel", "systemd",
    "wp", "theme", "woocommerce", "enrolment", "certificates", "courses",
    "lms", "ai", "llm", "tts", "stt", "content-pipeline", "estate",
    "domains", "dns",
]

def _load_entities():
    if ENTITIES_FILE.exists():
        d = json.loads(ENTITIES_FILE.read_text())
        return (set(d.get("people", [])), set(d.get("projects", [])),
                set(d.get("topics") or DEFAULT_TOPICS))
    return set(), set(), set(DEFAULT_TOPICS)

PEOPLE, PROJECTS, TOPICS = _load_entities()

# ──────────────────────────────────────────────────────────────
# Data structures
# ──────────────────────────────────────────────────────────────

@dataclass
class Memory:
    topic: str
    hall: str
    wing: str
    room: str
    summary: str
    verbatim: str
    confidence: str = "★★★★"
    source: str = ""  # provenance: vault file this paragraph came from
    entities: dict = field(default_factory=lambda: {"people": [], "projects": [], "topics": []})

# ──────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────

def ensure_dir(path: Path):
    path.mkdir(parents=True, exist_ok=True)

def get_room_path(wing: str, room: str) -> Path:
    return MEMO_DIR / "wings" / wing / "rooms" / room

def get_closet_path(wing: str, room: str) -> Path:
    return get_room_path(wing, room) / "closets"

def get_drawer_path(wing: str, room: str) -> Path:
    return get_room_path(wing, room) / "drawers"

def next_id(dir_path: Path, prefix: str) -> int:
    if not dir_path.exists():
        return 1
    nums = [int(p.stem.split("_")[-1]) for p in dir_path.glob("*.md")
            if p.stem.startswith(prefix)]
    return max(nums, default=0) + 1

def compress(text: str) -> str:
    return " ".join(text.split())

def phash(para: str) -> str:
    """Content hash of a paragraph, whitespace-normalized so trivial reflow
    doesn't count as new."""
    return hashlib.sha256(compress(para).encode("utf-8")).hexdigest()

def detect_entities(text: str) -> dict:
    words = re.findall(r"\b[a-zA-Z]+\b", text.lower())
    people = {w.capitalize() for w in words if w in PEOPLE}
    projects = {w for w in words if w in PROJECTS}
    topics = {w for w in words if w in TOPICS}
    for match in re.finditer(r"\b[a-z]+-[a-z]+\b", text.lower()):
        if match.group() in TOPICS or any(part in TOPICS for part in match.group().split("-")):
            topics.add(match.group())
    return {"people": list(people), "projects": list(projects), "topics": list(topics)}

def classify_text(text: str, entities: dict) -> Optional[str]:
    t = text.lower()
    if any(kw in t for kw in ["we decided", "we chose", "we agreed", "the decision", "let's go with", "going with", "locked in", "confirmed"]):
        return "facts"
    if any(kw in t for kw in ["prefer", "dislike", "always", "never", "habit", "i'd rather"]):
        return "preferences"
    if any(kw in t for kw in ["happened", "deployed", "launched", "released", "debugged", "shipped", "rolled out", "live", "went live", "pushed"]):
        return "events"
    if any(kw in t for kw in ["found out", "discovered", "turns out", "learned", "it seems", "realized", "found"]):
        return "discoveries"
    if any(kw in t for kw in ["suggest", "recommend", "should", "would be better", "better to", "consider"]):
        return "advice"
    return None

def extract_topic(text: str, entities: dict) -> str:
    if entities["topics"]:
        return entities["topics"][0]
    for word in text.split():
        if word.lower() in TOPICS:
            return word.lower()
    return "general"

def pick_wing(entities: dict) -> str:
    """Rule 2b: a real project or a person owns the wing. Everything else in an
    infrastructure vault is tech/estate content -> wing_general (as a room), never a
    wing_<technology> and never wing_familie (this vault has no family content)."""
    if entities["projects"]:
        return "wing_" + entities["projects"][0]
    if entities["people"]:
        return "wing_" + entities["people"][0].lower()
    return "wing_general"

# ──────────────────────────────────────────────────────────────
# Storage
# ──────────────────────────────────────────────────────────────

def write_closet(memory: Memory, wing: str, room: str):
    d = get_closet_path(wing, room)
    ensure_dir(d)
    idx = next_id(d, "closet_")
    (d / f"closet_{idx:04d}.md").write_text(
        f"DATE: {datetime.now().strftime('%Y-%m-%d')}\n"
        f"TOPIC: {memory.topic}\n"
        f"TYPE: {memory.hall}\n"
        f"SUMMARY: {memory.summary}\n"
        f"CONFIDENCE: {memory.confidence}\n"
        f"SOURCE: {memory.source or '-'}\n"
        f"PEOPLE: {', '.join(memory.entities.get('people', [])) or '-'}\n"
        f"PROJECTS: {', '.join(memory.entities.get('projects', [])) or '-'}\n"
    )

def write_drawer(memory: Memory, wing: str, room: str):
    d = get_drawer_path(wing, room)
    ensure_dir(d)
    idx = next_id(d, "drawer_")
    (d / f"drawer_{idx:04d}.md").write_text(
        f"# Verbatim Extract\n\n"
        f"**Date:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"**Topic:** {memory.topic}\n"
        f"**Type:** {memory.hall}\n\n---\n\n{memory.verbatim}\n\n---\n\n"
        f"_Ingested from infrastructure vault_\n"
    )

def _knowledge_graph(kg_path: Path):
    """The one KG implementation — schema, provenance and contradiction
    detection all live in memory_hook.KnowledgeGraph."""
    sys.path.insert(0, str(Path(__file__).parent))
    from memory_hook import KnowledgeGraph
    return KnowledgeGraph(kg_path)


def add_kg_triples(memory: Memory, kg_path: Path, run_id: str = ""):
    """Write only real relations.

    This used to also mint (project, <hall>, summary[:100]) and
    ("general", <hall>, summary[:100]). Those were 81% of the graph (4,187 of
    5,151 rows on 2026-07-29), used a hall name as the predicate and a truncated
    markdown fragment as the object, and were purged. The text they truncated
    already lives verbatim in the closet and drawer written beside them.
    See docs/plans/2026-07-29-memory-fixes-design.md.
    """
    kg = _knowledge_graph(kg_path)
    today = datetime.now().strftime("%Y-%m-%d")
    for person in memory.entities.get("people", []):
        for project in memory.entities.get("projects", []):
            kg.add_triple(person, "works_on", project, valid_from=today,
                          source_path=memory.source, run_id=run_id)

# ──────────────────────────────────────────────────────────────
# Vault git delta
# ──────────────────────────────────────────────────────────────

def _git(*args) -> str:
    return subprocess.check_output(["git", "-C", str(INFRA_VAULT), *args],
                                   text=True, stderr=subprocess.DEVNULL).strip()

def vault_head() -> str:
    return _git("rev-parse", "HEAD")

def all_md_files() -> list:
    return [f for f in sorted(INFRA_VAULT.glob("**/*.md"))
            if ".obsidian" not in str(f) and f.name not in SKIP_NAMES]

def changed_md_files(since: str) -> list:
    out = _git("diff", "--name-only", f"{since}..HEAD", "--", "*.md")
    files = [INFRA_VAULT / line for line in out.splitlines() if line.strip()]
    return [f for f in files if f.exists() and f.name not in SKIP_NAMES]

def paragraphs_of(filepath: Path):
    content = filepath.read_text(encoding="utf-8", errors="replace")
    content = re.sub(r"^---\n.*?\n---\n", "", content, flags=re.DOTALL)
    content = re.sub(r"\[\[[^\]]*\]\]", lambda m: m.group(0)[2:-2], content)
    for para in (p.strip() for p in content.split("\n\n")):
        if para and not para.startswith("#") and len(para) >= 30:
            yield para

# ──────────────────────────────────────────────────────────────
# State
# ──────────────────────────────────────────────────────────────

def load_state():
    if STATE_FILE.exists():
        d = json.loads(STATE_FILE.read_text())
        return d.get("last_commit"), set(d.get("hashes", []))
    return None, set()

def save_state(last_commit: str, hashes: set):
    STATE_FILE.write_text(json.dumps(
        {"last_commit": last_commit, "hashes": sorted(hashes)}))

# ──────────────────────────────────────────────────────────────
# Ingest
# ──────────────────────────────────────────────────────────────

def ingest(dry_run: bool = False, since: Optional[str] = None):
    if not (INFRA_VAULT / ".git").is_dir():
        print(f"No git vault at {INFRA_VAULT} — nothing to ingest. "
              f"Set up the vault (see vault-sync/) or export INFRA_VAULT. Skipping.")
        return
    ensure_dir(MEMO_DIR)
    ensure_dir(MEMO_DIR / "wings")
    last_commit, seen = load_state()
    head = vault_head()

    forced = since is not None          # explicit --since (testing): treat as delta, ignore manifest
    if forced:
        last_commit, seen = since, set()

    baseline = last_commit is None
    if baseline:
        files = all_md_files()
    else:
        try:
            files = changed_md_files(last_commit)
        except subprocess.CalledProcessError:
            print(f"! last commit {last_commit[:8]} not in vault history — full rescan (hash-deduped)")
            files = all_md_files()

    added = 0
    run_id = f"ingest_infrastructure:{datetime.now():%Y-%m-%dT%H:%M:%S}"
    for filepath in files:
        for para in paragraphs_of(filepath):
            h = phash(para)
            if h in seen:
                continue
            seen.add(h)
            if baseline:
                continue  # record only; palace assumed caught up
            entities = detect_entities(para)
            hall = classify_text(para, entities)
            if not hall:
                continue
            topic = extract_topic(para, entities)
            wing = pick_wing(entities)
            room = topic if entities["topics"] else f"hall_{hall}"
            mem = Memory(topic=topic, hall=hall, wing=wing, room=room,
                         summary=compress(para)[:300], verbatim=para,
                         source=str(filepath), entities=entities)
            if not dry_run:
                write_closet(mem, wing, room)
                write_drawer(mem, wing, room)
                add_kg_triples(mem, KG_DB, run_id)
            added += 1
            print(f"  + {wing}/rooms/{room}: {compress(para)[:64]}")

    span = f"{(last_commit or '—')[:8]}..{head[:8]}"
    if baseline:
        print(f"Baseline recorded at {head[:8]}: {len(seen)} paragraphs marked seen, imported 0.")
    else:
        print(f"{'[dry-run] would ingest' if dry_run else 'Ingested'} {added} new closet(s) "
              f"from {len(files)} changed file(s)  (vault {span}).")

    if not dry_run and not forced:
        save_state(head, seen)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="classify + report, write nothing")
    ap.add_argument("--since", metavar="COMMIT",
                    help="test: treat COMMIT..HEAD as the delta (ignores saved state)")
    args = ap.parse_args()
    ingest(dry_run=args.dry_run, since=args.since)
