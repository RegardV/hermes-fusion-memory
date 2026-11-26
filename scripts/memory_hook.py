#!/usr/bin/env python3
"""Memory Hook System — captures decisions, facts, and context from sessions.

Fuses Fusion Brain's routing discipline (RESOLVER.md + HOME.md) with
MemPalace's structured storage (wings → halls → rooms → closets → drawers).

Usage:
    python memory_hook.py          # capture from most recent session
    python memory_hook.py --dry-run  # preview only, don't write
    python memory_hook.py --status   # show memory store status
    python memory_hook.py --search "topic"  # search for a topic
    python memory_hook.py --graph   # render knowledge graph SVG
"""

import json
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

# ──────────────────────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────────────────────

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
MEMO_DIR = HERMES / "memory-palace"
HOME_MD = MEMO_DIR / "HOME.md"
RESOLVER_MD = MEMO_DIR / "RESOLVER.md"
KG_DB = MEMO_DIR / "kg.db"
CONTRADICTIONS_LOG = MEMO_DIR / "contradictions.md"
SESSIONS_DB = HERMES / "state.db"

# ──────────────────────────────────────────────────────────────
# Data structures
# ──────────────────────────────────────────────────────────────

@dataclass
class Memory:
    topic: str
    hall: str  # facts | events | discoveries | preferences | advice
    wing: str
    room: str
    summary: str
    verbatim: str
    confidence: str = "★★★★"
    source: str = ""  # provenance: where this claim came from
    quote: str = ""  # the chat's own words that state the fact
    quote_ok: bool = True  # quote found verbatim in the chat the model was shown
    entities: dict = field(default_factory=lambda: {"people": [], "projects": [], "topics": []})

# ──────────────────────────────────────────────────────────────
# Knowledge Graph (SQLite)
# ──────────────────────────────────────────────────────────────

# Predicates where one subject should have ONE current value; anything else
# (related_to, mentions, ...) is multi-valued and never a contradiction.
FUNCTIONAL_PREDICATES = {
    "runs_on", "located_at", "uses_port", "hosted_on", "status", "owned_by",
    "deployed_to", "version",
    # Added 2026-07-29 from the measured post-purge vocabulary: infra/config
    # predicates that carry exactly one current value per subject.
    "runs_on_port", "server_port", "lives_on", "served_by", "stored_at",
    "stored_in", "is_located_in", "is_role", "is_enabled", "held_by",
    "default_value", "uses_model", "uses_provider", "uses_theme",
    "uses_database", "uses_gateway", "uses_tunnel",
    "admin_user", "admin_password", "has_admin_user", "has_admin_password",
}

class KnowledgeGraph:
    def __init__(self, db_path: Path):
        self.path = db_path
        self._init_db()

    def _init_db(self):
        conn = sqlite3.connect(str(self.path))
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS triples (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                predicate TEXT NOT NULL,
                object TEXT NOT NULL,
                valid_from TEXT,
                valid_until TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                source_path TEXT,
                run_id TEXT
            )
        """)
        c.execute("CREATE INDEX IF NOT EXISTS idx_subject ON triples(subject)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_predicate ON triples(predicate)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_validity ON triples(valid_from, valid_until)")
        c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.commit()
        conn.close()

    def get_watermark(self) -> int:
        conn = sqlite3.connect(str(self.path))
        row = conn.execute("SELECT value FROM meta WHERE key = 'last_msg_id'").fetchone()
        conn.close()
        return int(row[0]) if row else 0

    def set_watermark(self, msg_id: int):
        conn = sqlite3.connect(str(self.path))
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_msg_id', ?)", (str(msg_id),))
        conn.commit()
        conn.close()

    def add_triple(self, subject: str, predicate: str, obj: str,
                   valid_from: Optional[str] = None,
                   contradictions_log: Optional[Path] = None,
                   source_path: Optional[str] = None,
                   run_id: Optional[str] = None):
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
            "INSERT INTO triples (subject, predicate, object, valid_from, "
            "source_path, run_id) VALUES (?, ?, ?, ?, ?, ?)",
            (subject, predicate, obj,
             valid_from or datetime.now().strftime("%Y-%m-%d"),
             source_path, run_id),
        )
        conn.commit()
        conn.close()

    def query_entity(self, entity: str, as_of: Optional[str] = None):
        conn = sqlite3.connect(str(self.path))
        c = conn.cursor()
        if as_of:
            c.execute(
                "SELECT subject, predicate, object, valid_from FROM triples "
                "WHERE subject = ? AND (valid_until IS NULL OR valid_until >= ?) "
                "AND valid_from <= ? ORDER BY valid_from DESC",
                (entity, as_of, as_of),
            )
        else:
            c.execute(
                "SELECT subject, predicate, object, valid_from FROM triples "
                "WHERE subject = ? AND valid_until IS NULL ORDER BY valid_from DESC",
                (entity,),
            )
        rows = c.fetchall()
        conn.close()
        return [(r[0], r[1], r[2], r[3]) for r in rows]

    def check_fact(self, subject: str, predicate: str, obj: str) -> bool:
        conn = sqlite3.connect(str(self.path))
        c = conn.cursor()
        c.execute(
            "SELECT 1 FROM triples WHERE subject = ? AND predicate = ? AND object = ? AND valid_until IS NULL LIMIT 1",
            (subject, predicate, obj),
        )
        found = c.fetchone() is not None
        conn.close()
        return found

# ──────────────────────────────────────────────────────────────
# Filesystem helpers
# ──────────────────────────────────────────────────────────────

def ensure_dir(path: Path):
    path.mkdir(parents=True, exist_ok=True)

def get_wing_path(wing: str) -> Path:
    return MEMO_DIR / "wings" / wing

def get_room_path(wing: str, room: str) -> Path:
    return get_wing_path(wing) / "rooms" / room

def get_closet_path(wing: str, room: str) -> Path:
    return get_room_path(wing, room) / "closets"

# ──────────────────────────────────────────────────────────────
# LLM extraction (any OpenAI-compatible endpoint; defaults to a local one)
# ──────────────────────────────────────────────────────────────

# Endpoint and model are config, not code — a local llama.cpp ignores the model
# field entirely, but naming it wrong is the same config-drift class that broke
# the cron spend guard. Override per install in memory_llm.json next to this
# script (user data: updates never overwrite it). Env vars still win, but Hermes
# cron scripts get a scrubbed environment where ~/.hermes/.env values do not
# arrive — so the file, not .env, is what reaches the hourly capture.
# "auto" (the default) follows the agent: url = Hermes' own model.base_url, model =
# whatever the server has LOADED (llama-swap /running), else Hermes' model.default.
# So a model or port swap in Hermes needs no change here. Pin explicit values only
# for a dedicated capture endpoint. Servers that route by name (llama-swap, vLLM,
# hosted APIs) answer a wrong model with 404. Reasoning models spend max_tokens on
# hidden thinking first; raise it, or turn thinking off via "extra" (merged into
# the request body), e.g. for Qwen3 on llama.cpp:
#   "extra": {"chat_template_kwargs": {"enable_thinking": false}}
LLM_DEFAULTS = {"url": "auto", "model": "auto", "max_tokens": 4000, "extra": {}}
FALLBACK_BASE_URL = "http://localhost:8000/v1"
LLM_SETTINGS_FILE = Path(__file__).with_name("memory_llm.json")


def llm_settings(path: Path = LLM_SETTINGS_FILE, env=os.environ) -> dict:
    """url/model/max_tokens/extra: env var > memory_llm.json > default. A broken file is reported."""
    cfg = {}
    if path.exists():
        try:
            cfg = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            print(f"memory_llm.json unreadable ({e}); using defaults", file=sys.stderr)
    out = {k: cfg.get(k) or v for k, v in LLM_DEFAULTS.items()}
    out["url"] = env.get("MEMORY_LLM_URL") or out["url"]
    out["model"] = env.get("MEMORY_LLM_MODEL") or out["model"]
    return out


def hermes_model_config(config: Path = HERMES / "config.yaml") -> dict:
    """base_url/default from the top-level `model:` block of Hermes' config (stdlib, no yaml)."""
    try:
        block = re.search(r"^model:\n((?:[ \t]+.*\n?)*)", config.read_text(), re.M)
    except OSError:
        return {}
    found = re.findall(r"^[ \t]+(base_url|default):[ \t]*['\"]?([^'\"\s#]+)", block.group(1), re.M) \
        if block else []
    return dict(found)


def _get_json(url: str, timeout: int = 5):
    import urllib.request
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read())


def resolve_endpoint(settings: dict, hermes: Optional[dict] = None, get_json=_get_json) -> tuple:
    """(chat-completions url, model) with "auto" resolved at call time, never at import —
    the plugin imports this module during Hermes startup, which must not wait on a server.
    Model order: llama-swap's loaded model > Hermes' configured default > the only/first id
    in /v1/models. 'First listed' comes last on purpose: on a multi-model llama-swap it
    names a model that is NOT loaded, and asking for it would evict the one that is."""
    hermes = hermes_model_config() if hermes is None else hermes
    url = settings["url"]
    if url == "auto":
        url = (hermes.get("base_url") or FALLBACK_BASE_URL).rstrip("/") + "/chat/completions"
    model = settings["model"]
    if model != "auto":
        return url, model
    v1 = url.rsplit("/chat/completions", 1)[0]
    root = v1.rsplit("/v1", 1)[0]
    try:
        ready = [m["model"] for m in get_json(root + "/running").get("running", [])
                 if m.get("state") == "ready"]
        if ready:
            return url, ready[0]
    except Exception:
        pass  # not llama-swap, or unreachable
    if hermes.get("default"):
        return url, hermes["default"]
    try:
        ids = [m["id"] for m in get_json(v1 + "/models").get("data", [])]
        if ids:
            return url, ids[0]
    except Exception:
        pass
    return url, "local-model"


LLM = llm_settings()
HALLS = {"facts", "preferences", "events", "discoveries", "advice"}

EXTRACT_PROMPT = """You extract durable facts from a chat log for a personal knowledge graph.

Rules:
- Capture ONLY durable, user-relevant information: decisions made, stable preferences, completed events, discoveries/lessons learned, concrete plans.
- IGNORE: greetings, questions, in-progress back-and-forth, code listings, tool output, and any talk about the assistant or this memory system itself.
- Each fact becomes one entry:
  type: one of facts|preferences|events|discoveries|advice
  topic: 1-2 lowercase words
  project: the business or code project the fact belongs to__PROJECT_EXAMPLES__, or null. NEVER a technology: moodle, wordpress, docker, kubernetes, ssh, dns and similar are topics, not projects — put those in "topic" and name the project they serve, or null if unknown.
  person: person's first name the fact is about, or null
  summary: the fact in <= 20 words, self-contained
  quote: the exact words from the chat log that state this fact, copied character for character, <= 25 words. No paraphrase. If no line states it, drop the entry.
  triples: 1-3 of {"s": short entity, "p": snake_case verb <= 3 words, "o": concrete value <= 12 words}
- Triples are atomic: "o" is a value or short phrase, NEVER a sentence fragment of chat.
- NEVER record a credential value: passwords, API keys, tokens, secrets, private keys.
  Record that one exists and where it lives ("admin password stored in ~/.hermes/.env"),
  never the value itself.
- When in doubt, leave it out.

Reply with ONLY a JSON array of entries. Reply [] if nothing qualifies.

Chat log:
"""

def _project_examples() -> str:
    """Project names are DATA, not code — read from the same entity vocabulary
    the vault ingester uses, so the shipped plugin carries none and every
    install gets its own. Empty file => the prompt simply has no examples."""
    path = Path(os.environ.get("INGEST_ENTITIES",
                               HERMES / "scripts" / "ingest_entities.json"))
    try:
        names = [str(p) for p in (json.loads(path.read_text()).get("projects") or [])]
    except (OSError, ValueError, AttributeError):
        names = []
    return f" (e.g. {', '.join(names[:8])})" if names else ""


EXTRACT_PROMPT = EXTRACT_PROMPT.replace("__PROJECT_EXAMPLES__", _project_examples())


def llm_extract(chat_text: str) -> Optional[list]:
    """Ask the local model for atomic fact entries. None = LLM failed (retry later)."""
    import urllib.request
    llm_url, llm_model = resolve_endpoint(LLM)
    body = json.dumps({
        "model": llm_model,
        "messages": [{"role": "user", "content": EXTRACT_PROMPT + chat_text}],
        "temperature": 0.2,
        "top_p": 0.8,
        "max_tokens": LLM["max_tokens"],
        **LLM["extra"],
    }).encode()
    req = urllib.request.Request(llm_url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            choice = json.loads(resp.read())["choices"][0]
    except Exception as e:
        print(f"LLM unavailable at {llm_url} (model {llm_model}), will retry next run: {e}")
        return None
    if choice.get("finish_reason") == "length":
        print(f"LLM reply hit max_tokens ({LLM['max_tokens']}) before finishing — raise max_tokens "
              "or turn thinking off in memory_llm.json; will retry next run.")
        return None
    content = choice["message"].get("content") or ""
    start, end = content.find("["), content.rfind("]")
    if start == -1 or end <= start:
        print("LLM reply had no JSON array, will retry next run.")
        return None
    try:
        entries = json.loads(content[start:end + 1])
    except json.JSONDecodeError as e:
        print(f"LLM reply was not valid JSON, will retry next run: {e}")
        return None
    return [e for e in entries if _valid_entry(e)]

# Belt-and-braces to the prompt rule above: the model is asked not to emit
# credentials, and anything that slips through is scrubbed before it is written.
# Palace files are git-tracked, so a leaked secret is a leak into history.
_SECRET_TOKEN = re.compile(
    r"\b(?:ak_[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,}"
    r"|xai-[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_.-]{10,}"
    # Generic vendor-prefixed key: a short prefix then a long opaque blob.
    # Deliberately broad — a missed key is a leak, a false positive is a
    # redacted word. The xai- keys below were missed by prefix-only matching.
    r"|[A-Za-z]{2,8}[-_][A-Za-z0-9]{32,}"
    # Bare 32+ hex: Moodle/WordPress service tokens and generated passwords.
    # Costs us full-length git SHAs, which is an acceptable trade.
    r"|[0-9a-f]{32,})\b")
_SECRET_ASSIGN = re.compile(
    r"\b(password|passwd|secret|api[_ ]?key|access[_ ]?token|bearer)\b"
    r"\s*(?:is|=|:)\s*(\S{6,})", re.I)
_SECRET_PREDICATE = re.compile(
    r"(password|passwd|secret|api[_ ]?key|access[_ ]?token|private[_ ]?key)", re.I)
REDACTED = "<redacted>"


def scrub(text: str) -> str:
    """Strip credential values while keeping the surrounding fact readable."""
    out = _SECRET_TOKEN.sub(REDACTED, str(text))
    return _SECRET_ASSIGN.sub(lambda m: f"{m.group(1)}: {REDACTED}", out)


def _valid_entry(e) -> bool:
    if not isinstance(e, dict) or e.get("type") not in HALLS or not e.get("summary"):
        return False
    e["summary"] = scrub(e["summary"])
    kept = []
    for t in (e.get("triples") or []):
        if not (isinstance(t, dict) and t.get("s") and t.get("p") and t.get("o")):
            continue
        if not (len(str(t["s"])) <= 60 and len(str(t["p"])) <= 40
                and len(str(t["o"])) <= 120):
            continue
        # A credential-named predicate means the object IS the secret.
        t["o"] = REDACTED if _SECRET_PREDICATE.search(str(t["p"])) else scrub(t["o"])
        kept.append(t)
    e["triples"] = kept
    return True

def _norm(s: str) -> str:
    return " ".join(str(s).casefold().split())


def quote_in_source(quote, chat_text: str) -> bool:
    """Deterministic check that a fact is backed by the chat's own words — the model
    that extracted it is not asked to grade itself. Whitespace and case are ignored."""
    q = _norm(quote).strip("\"'“”‘’ ")
    return len(q) >= 8 and q in _norm(chat_text)


def _entry_to_memory(e: dict) -> Memory:
    topic = re.sub(r"[^a-z0-9-]", "-", str(e.get("topic") or "general").lower()).strip("-") or "general"
    wing = ("wing_" + e["project"]) if e.get("project") else \
           ("wing_" + e["person"].lower()) if e.get("person") else "wing_general"
    wing = re.sub(r"[^a-z0-9_-]", "", wing.lower())
    return Memory(
        topic=topic,
        hall=e["type"],
        wing=wing,
        room=topic,
        summary=str(e["summary"]).strip(),
        verbatim="",
        entities={"people": [e["person"]] if e.get("person") else [],
                  "projects": [e["project"]] if e.get("project") else [],
                  "topics": [topic]},
    )

# ──────────────────────────────────────────────────────────────
# Storage
# ──────────────────────────────────────────────────────────────

def write_closet(memory: Memory, closet_dir: Path):
    """Write a compressed summary (closet)."""
    ensure_dir(closet_dir)
    # max+1, not count+1: after a dedupe removes a middle closet, count+1 would overwrite the newest.
    idx = max((int(p.stem.split("_")[-1]) for p in closet_dir.glob("closet_*.md")), default=0) + 1
    path = closet_dir / f"closet_{idx:04d}.md"
    content = f"""DATE: {datetime.now().strftime("%Y-%m-%d")}
TOPIC: {memory.topic}
TYPE: {memory.hall}
SUMMARY: {memory.summary}
CONFIDENCE: {memory.confidence}
SOURCE: {memory.source or "-"}
PEOPLE: {", ".join(memory.entities.get("people", [])) or "-"}
PROJECTS: {", ".join(memory.entities.get("projects", [])) or "-"}
"""
    if memory.quote:
        content += f'QUOTE: "{" ".join(memory.quote.split())}"\n'
    if not memory.quote_ok:
        content += "QUOTE_CHECK: not found in source\n"
    path.write_text(content)
    return path

def update_home_md(new_memories: list):
    """Update HOME.md with recent activity."""
    if not HOME_MD.exists():
        _init_home_md()
    content = HOME_MD.read_text()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = re.sub(r"- ?Last ingest:.*?\n", f"- Last ingest: {now}\n", content)
    content = _refresh_wings_section(content)
    HOME_MD.write_text(content)


def _refresh_wings_section(content: str) -> str:
    """Rewrite the ## Wings list from the wings actually on disk."""
    wings_dir = MEMO_DIR / "wings"
    if not wings_dir.is_dir():
        return content
    lines = []
    for wing in sorted(p for p in wings_dir.iterdir() if p.is_dir()):
        rooms = sorted(p.name for p in (wing / "rooms").glob("*") if p.is_dir())
        suffix = f" — {', '.join(rooms)}" if rooms else ""
        lines.append(f"- **{wing.name}/**{suffix}")
    return re.sub(
        r"(## Wings\n\n).*?\n+---",
        lambda m: m.group(1) + "\n".join(lines) + "\n\n---",
        content,
        count=1,
        flags=re.DOTALL,
    )

def _init_home_md():
    """Create initial HOME.md if it doesn't exist."""
    ensure_dir(MEMO_DIR)
    content = f"""# Vault Knowledge Map

**Last updated:** {datetime.now().strftime("%Y-%m-%d")}
**Purpose:** This is the single front door for memory. Read this file first.

---

## Wings

- **wing_familie/** — Family memories: decisions, preferences, events, advice
- **wing_agent/** — Agent configuration, tools, workflows

---

## Quick Navigation Rules

- Start here for any memory query.
- Navigate to specific wing/room only after reading this map.
- Never load a wing wholesale. Load only the rooms the resolver routes you to.

---

## Recent Activity

- Last ingest: {datetime.now().strftime("%Y-%m-%d %H:%M")}
- Last audit: (never run yet)

---

## Registered Sub-Resolvers

*(Add sub-resolvers as the memory store grows.)*

---

_Fusion Brain + MemPalace hybrid memory system_
"""
    HOME_MD.write_text(content)

def init_resolver_md():
    """Create initial RESOLVER.md if it doesn't exist."""
    if RESOLVER_MD.exists():
        return
    content = """# Memory Resolver — Routing Table

## Core Rules

1. **ALWAYS read HOME.md first** on any memory task.
2. **Consult this resolver before any file operation.**
3. **NO hardcoded paths.** All navigation through this resolver.
4. **On-demand loading only.** Load the minimum files needed.

## Decision Tree

Apply in order. Stop at the first matching rule.

### 1. Memory involves a person
- **Route:** wing_<person>/rooms/<topic>/closets
- **Wing:** wing_<person_name>

### 2. Memory involves a project
- **Route:** wing_<project>/rooms/<topic>/closets
- **Wing:** wing_<project_name>

### 3. Memory is general/family
- **Route:** wing_familie/rooms/<topic>/closets
- **Wing:** wing_familie

### 4. Memory is about the agent itself
- **Route:** wing_agent/rooms/<topic>/closets
- **Wing:** wing_agent

### 5. Memory spans multiple wings
- **Route:** create a tunnel between relevant wings

## Output Format

Every routing decision emits:

```
Resolver Decision
-----------------
Wing:          <wing name>
Room:          <room name>
Hall:          <hall type>
Reason:        <one sentence>
```

## Registered Wings

| Wing | Type | Description |
|------|------|-------------|
| wing_familie | family | Family memories and decisions |
| wing_agent | agent | Agent configuration and workflows |

## Registered Rooms

| Wing | Room | Description |
|------|------|-------------|
| wing_familie | hall_facts | Decisions and locked-in choices |
| wing_familie | hall_events | Milestones and debugging sessions |
| wing_familie | hall_preferences | Habits, likes, opinions |
| wing_familie | hall_advice | Recommendations and solutions |
| wing_familie | hall_discoveries | Breakthroughs and new insights |
"""
    RESOLVER_MD.write_text(content)

# ──────────────────────────────────────────────────────────────
# Session transcript extraction
# ──────────────────────────────────────────────────────────────

def get_new_messages(after_id: int, limit: int = 200) -> tuple:
    """(messages, max_id) for user+assistant messages newer than the watermark."""
    if not SESSIONS_DB.exists():
        return [], after_id
    conn = sqlite3.connect(f"file:{SESSIONS_DB}?mode=ro", uri=True)
    rows = conn.execute("""
        SELECT id, role, content FROM messages
        WHERE role IN ('user', 'assistant') AND id > ?
          AND content IS NOT NULL AND content != ''
        ORDER BY id ASC LIMIT ?
    """, (after_id, limit)).fetchall()
    conn.close()
    if not rows:
        return [], after_id
    messages = [f"{role.upper()}: {content[:2000]}" for _, role, content in rows]
    return messages, rows[-1][0]

# ──────────────────────────────────────────────────────────────
# Main hook
# ──────────────────────────────────────────────────────────────

def run_hook(dry_run: bool = False):
    """Main memory hook execution: new messages → LLM → closets + clean triples."""
    ensure_dir(MEMO_DIR)
    import fcntl
    lock_fh = open(MEMO_DIR / ".capture.lock", "a")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another capture run is in progress, skipping")
        return
    if not dry_run:
        try:
            sys.path.insert(0, str(Path(__file__).parent))
            import embed_index
            embed_index.update()
        except Exception as e:
            print(f"embed index update skipped: {e}")
    ensure_dir(MEMO_DIR / "wings")
    if not HOME_MD.exists():
        _init_home_md()
    init_resolver_md()

    kg = KnowledgeGraph(KG_DB)
    watermark = kg.get_watermark()
    messages, max_id = get_new_messages(watermark)
    if not messages:
        return  # nothing new; stay silent for cron

    chat_text = "\n".join(messages)[:24000]
    entries = llm_extract(chat_text)
    if entries is None:
        return  # LLM failed; watermark NOT advanced, retried next run

    if not entries:
        if not dry_run:
            kg.set_watermark(max_id)
        return  # nothing durable in the new messages

    today = datetime.now().strftime("%Y-%m-%d")
    # Provenance: which run wrote this, and which transcript slice it came from.
    run_id = f"memory_hook:{datetime.now():%Y-%m-%dT%H:%M:%S}"
    source = f"session:{watermark + 1}-{max_id}"
    added = 0
    print(f"Capturing {len(entries)} fact(s) from {len(messages)} new message(s):")
    for e in entries:
        memory = _entry_to_memory(e)
        memory.source = source
        memory.quote_ok = quote_in_source(e.get("quote") or "", chat_text)
        memory.quote = scrub(e.get("quote") or "")  # checked raw, stored scrubbed
        print(f"  [{memory.hall}] {memory.wing}/{memory.room}: {memory.summary}")
        if not memory.quote_ok:
            print("    ! quote not found in source — flagged for the nightly audit")
        for t in e["triples"]:
            print(f"    ({t['s']}) -[{t['p']}]-> ({t['o']})")
        if not dry_run:
            closet_dir = get_closet_path(memory.wing, memory.room)
            closet_path = write_closet(memory, closet_dir)
            for t in e["triples"]:
                s, p, o = str(t["s"]), str(t["p"]), str(t["o"])
                if not kg.check_fact(s, p, o):
                    kg.add_triple(s, p, o, valid_from=today,
                                  source_path=source, run_id=run_id)
                    added += 1

    if not dry_run:
        kg.set_watermark(max_id)
        update_home_md(entries)
        print(f"Done. {len(entries)} closet(s), {added} new triple(s). Watermark → msg {max_id}.")

# ──────────────────────────────────────────────────────────────
# Knowledge graph visualization
# ──────────────────────────────────────────────────────────────

def render_graph(path: Path = None):
    """Render knowledge graph as SVG."""
    kg = KnowledgeGraph(KG_DB)
    conn = sqlite3.connect(str(KG_DB))
    c = conn.cursor()
    c.execute("SELECT subject, predicate, object FROM triples WHERE valid_until IS NULL")
    triples = c.fetchall()
    conn.close()

    # Build nodes and edges
    nodes: dict = {}  # name -> type
    edges: list = []
    for subj, pred, obj in triples:
        nodes.setdefault(subj, "entity")
        nodes.setdefault(obj, "entity")
        edges.append({"source": subj, "target": obj, "relation": pred})

    if not nodes:
        print("No triples in knowledge graph.")
        return

    import math
    n = len(nodes)
    radius = min(300, 50 + n * 30)
    cx, cy = 400, 350
    positions: dict = {}
    for i, name in enumerate(sorted(nodes)):
        angle = 2 * math.pi * i / n
        positions[name] = (cx + radius * math.cos(angle), cy + radius * math.sin(angle))

    w, h = 800, 700
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
    svg += '  <style>\n    .node { font-family: sans-serif; font-size: 12px; }\n'
    svg += '    .edge { stroke: #999; stroke-width: 1; stroke-dasharray: 4,2; }\n  </style>\n'
    svg += f'  <rect width="100%" height="100%" fill="#1a1a2e"/>\n'
    svg += f'  <text x="400" y="30" text-anchor="middle" fill="#fff" font-size="16" font-family="sans-serif">\n'
    svg += f'    Knowledge Graph — {len(nodes)} nodes, {len(edges)} edges\n  </text>\n'

    for e in edges:
        s = positions.get(e["source"])
        t = positions.get(e["target"])
        if s and t:
            svg += f'  <line x1="{s[0]:.0f}" y1="{s[1]:.0f}" x2="{t[0]:.0f}" y2="{t[1]:.0f}" class="edge"/>\n'

    for name in sorted(nodes):
        p = positions[name]
        svg += f'  <circle cx="{p[0]:.0f}" cy="{p[1]:.0f}" r="18" fill="#4A90D9" opacity="0.8"/>\n'
        svg += f'  <text x="{p[0]:.0f}" y="{p[1]:.0f}" text-anchor="middle" dominant-baseline="central" class="node" fill="#fff">{name}</text>\n'

    svg += "</svg>\n"
    out_path = path or (Path.home() / "Documents" / "knowledge-graph.svg")
    out_path.write_text(svg)
    print(f"SVG written to {out_path}")

# ──────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Memory hook system")
    parser.add_argument("--dry-run", action="store_true", help="Preview only, don't write")
    parser.add_argument("--status", action="store_true", help="Show memory store status")
    parser.add_argument("--search", type=str, help="Search for a topic")
    parser.add_argument("--graph", action="store_true", help="Render knowledge graph SVG")
    parser.add_argument("--wake-up", action="store_true", help="Load L0+L1 context")
    parser.add_argument("--self-test", action="store_true", help="Run self-checks")
    args = parser.parse_args()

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

        import fcntl, io, contextlib
        ensure_dir(MEMO_DIR)
        held_fh = open(MEMO_DIR / ".capture.lock", "a")
        fcntl.flock(held_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = run_hook(dry_run=True)
        fcntl.flock(held_fh.fileno(), fcntl.LOCK_UN)
        held_fh.close()
        assert result is None and "another capture run is in progress" in buf.getvalue(), \
            "lock guard skips concurrent run"

        print("self-test OK")
        return

    if args.status:
        print("=" * 60)
        print("MEMORY PALACE STATUS")
        print("=" * 60)
        if not MEMO_DIR.exists():
            print("Memory store not initialized. Run with no args first.")
            return
        wings = list((MEMO_DIR / "wings").iterdir())
        total_closets = 0
        total_drawers = 0
        for wing in wings:
            rooms = list((wing / "rooms").iterdir())
            for room in rooms:
                closets = len(list((room / "closets").glob("*.md"))) if (room / "closets").exists() else 0
                drawers = len(list((room / "drawers").glob("*.md"))) if (room / "drawers").exists() else 0
                total_closets += closets
                total_drawers += drawers
        print(f"Wings: {len(wings)}")
        print(f"Closets: {total_closets}")
        print(f"Drawers: {total_drawers}")
        if KG_DB.exists():
            conn = sqlite3.connect(str(KG_DB))
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM triples WHERE valid_until IS NULL")
            triples = c.fetchone()[0]
            conn.close()
            print(f"Active KG triples: {triples}")
        print("=" * 60)

    elif args.wake_up:
        print("--- L0: Identity ---")
        identity = MEMO_DIR / "identity.txt"
        if identity.exists():
            print(identity.read_text().strip())
        else:
            print("(no identity.txt in the palace root — create one with who you are)")
        print("\n--- L1: Critical Facts ---")
        if HOME_MD.exists():
            content = HOME_MD.read_text()
            if "Wings" in content:
                wings_section = content.split("## Wings")[1].split("---")[0].strip()
                print(wings_section)

    elif args.search:
        query = args.search.lower()
        found = []
        for closet_dir in MEMO_DIR.rglob("closets"):
            if closet_dir.is_dir():
                for closet in closet_dir.glob("*.md"):
                    text = closet.read_text()
                    if query in text.lower():
                        found.append(closet)
        print(f"Found {len(found)} matching closet(s):")
        for f in found:
            print(f"  {f}")

    elif args.graph:
        render_graph()

    else:
        run_hook(dry_run=args.dry_run)

if __name__ == "__main__":
    main()
