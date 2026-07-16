# fusion-memory

A [Hermes](https://github.com/matankley/hermes) plugin that gives the agent a
**Fusion Brain + MemPalace hybrid memory**: it recalls relevant past knowledge
before every task, maintains living **playbooks** of repeatable procedures, and
exposes memory as a tool and a slash command — all local, all plain files, no
external services.

```
you: "warm up the moodle cache on hermesforge"
        │
        ▼  pre_llm_call hook (this plugin, in-process, <0.3s)
        │  injects: matching memory closets + best-matching playbook
        ▼
agent starts the task already knowing:
  - the cold theme-CSS recompile gotcha from 2026-07-12
  - the exact warm-up script paths on sg1
  - the playbook to follow — and the instruction to amend it with
    anything new it learns before finishing
```

---

## The two ideas it fuses

| | Idea | Source |
|---|------|--------|
| **Semantic memory** | An LLM-compiled, interlinked knowledge vault with a single front door (`HOME.md`), a routing table (`RESOLVER.md`), and a nightly-curated wiki — routing beats scanning, so queries cost a fraction of the tokens | [Fusion Brain](https://github.com/RegardV/Fusion-Brain) (after Karpathy's LLM-wiki, Tan's resolver, Valle Reyes' front door) |
| **Episodic memory** | Verbatim, structured storage organised like a building — wings (projects/people) → rooms (topics) → closets/drawers (the actual records) — so retrieval is scoped, not a flat-corpus trawl | [MemPalace](https://github.com/MemPalace/mempalace) (concepts only; this plugin shares no code with it) |

The hybrid store lives at `~/.hermes/memory-palace/`:

```
memory-palace/
├── HOME.md            # front door — the map, read first
├── RESOLVER.md        # routing table — where anything goes / lives
├── kg.db              # SQLite knowledge graph (subject-predicate-object triples)
├── captures/          # raw per-run capture JSON (the episodic firehose)
└── wings/             # one wing per project/person
    └── wing_moodle/
        └── rooms/
            └── moodle/
                ├── closets/   # distilled summaries (what recall searches)
                └── drawers/   # verbatim detail
```

## What the plugin registers

Everything hangs off Hermes' plugin API — one directory, one `register(ctx)`:

### 1. `pre_llm_call` recall hook — memory before the task

Fires once per turn, in-process, before the tool-calling loop. It scores the
user's message against every closet in the palace and every playbook with a
hybrid retrieval — lexical token scoring UNION a vector search (Ollama
`nomic-embed-text`) — and returns `{"context": ...}` which Hermes appends to
the turn:

- **Top 3 memory hits** as `path: snippet` lines — the agent reads the full
  closet with its file tool only if it needs more. Cheap by default, deep on
  demand.
- **Best-matching playbook** (if any) with the standing instruction:
  *read it, follow it, amend it with anything new before finishing.*
- **If no playbook matched**: the instruction to `ls ~/.hermes/playbooks/`
  first (LLM-judged dedup against differently-named playbooks), and only then
  create a new one.

Guard rails: silent on messages under 20 chars (smalltalk), silent when
nothing scores, hard cap of ~1800 injected chars, and any internal error is
caught and logged — a broken recall can never break a turn.

**Lexical scoring**: lowercase tokens ≥3 chars, minimal stopword list, crude
plural stemming (`playbooks` → `playbook`), now expanded with alias/synonym
lookups from `recall_aliases.json`. A file scores +1 per query token present
in its content and +3 per token in its filename; threshold 3. This hit-set is
unioned with a vector search over the same content — see *Hybrid retrieval*
under *Design notes* for the full picture.

### 2. The playbook loop — procedures that learn

`~/.hermes/playbooks/` holds one markdown file per repeatable procedure
(deploys, cache warm-ups, migrations…). Format:

```markdown
# <Task name>

**Last verified:** YYYY-MM-DD

## Goal
One sentence.

## Steps
1. ...

## Gotchas
- ...
```

The lifecycle is driven entirely by the recall hook's injected instructions —
no extra machinery:

1. **First time** a task type is done → agent is told to create
   `playbooks/<slug>.md` (after checking the directory for a same-procedure
   file under a different name).
2. **Every repeat** → the hook injects the playbook; the agent follows it.
3. **Every completion** → the agent amends it in place: fixes wrong steps
   (not appended corrections), adds gotchas, bumps *Last verified*.

Filenames are the search keys — name playbooks with the words a future
request would contain.

### 3. `memory_search` tool — recall mid-task

The hook fires once per turn; this tool covers "I need to look something else
up halfway through." Searches palace + playbooks, returns scored
`{path, snippet}` hits as JSON. Short queries get a proportionally lower
score threshold so a two-word search can still match.

### 4. `/memory` slash command — for you, not the agent

Works in the CLI and every gateway platform (Telegram, Discord, …):

```
/memory                    → status: wings / closets / drawers / playbook counts
/memory search <query>     → scored hits with snippets
```

### 5. Bootstrap — install is "drop the directory in"

On every load, `register()` idempotently ensures the skeleton exists:
`HOME.md` and `RESOLVER.md` (created via `memory_hook.py`'s init functions if
missing), the `playbooks/` directory with its README, and it **warns** in the
log if the capture cron jobs (below) are absent — recall would still work,
but nothing new would be captured.

### 6. `on_session_end` hook — real-time capture

Fires when a session ends: spawns `memory_hook.py` detached (fire-and-forget,
doesn't block session teardown). Same extract → route → file → KG pipeline
the `memory-hook` cron job runs, just triggered immediately instead of
waiting for the next 30-minute tick. Cron, session-end, and manual
(`/memory`) runs all funnel through a single `fcntl` lock inside the script's
`run_hook()`, so they never race each other.

## What the plugin does NOT do: capture

Writing new memories is deliberately left in Hermes' cron system (Hermes
requires cron scripts to live in `~/.hermes/scripts/`):

| Cron job | Schedule | Script | Does |
|----------|----------|--------|------|
| `memory-hook` | every 30 min | `memory_hook.py` | LLM-extracts decisions/facts/discoveries from recent session messages in `state.db`, routes them via RESOLVER rules into wing/room closets + drawers, updates the `kg.db` knowledge graph (conflicting values on functional predicates are logged to `contradictions.md` for the nightly audit to resolve), and incrementally updates the vector index (`embed.db`) via `embed_index.py` |
| `daily-infrastructure-ingest` | 06:00 daily | `daily_infra_ingest.py` | Ingests the Obsidian infrastructure vault into the palace |
| `palace-audit` | 03:00 daily | `audit_prep.py` + agent | Emits findings — contradictions, playbooks stale >90d, duplicate-candidate closets, empty wings — then an agent fixes them: dissolves technology-named wings (RESOLVER.md rule 2b — technologies are rooms, never wings) and merges redundant `wing_x/rooms/x` rooms. The palace is a git repo; the audit snapshots before/after so a bad run is one `git revert` away |

The plugin reads what these write. Separation of concerns: cron captures
(episodic), the palace organises (semantic), the plugin recalls. The
`on_session_end` hook above doesn't change this — it only decides *when* the
`memory_hook.py` pipeline runs (immediately, in addition to every 30 min);
the extraction/routing/filing logic itself still lives entirely in the
scripts.

## Install on a fresh machine

```bash
# 1. The plugin
git clone <this repo> ~/.hermes/plugins/fusion-memory

# 2. The scripts the plugin imports (reference copies ship in scripts/)
cp ~/.hermes/plugins/fusion-memory/scripts/* ~/.hermes/scripts/

# 3. Enable it — standalone Hermes plugins are opt-in
hermes plugins enable fusion-memory

# 4. Restart Hermes (CLI and/or gateway) — bootstrap creates the palace
#    skeleton; check the log for the cron-jobs warning and add the
#    capture + audit cron jobs if you want new memories written and
#    self-healed.

# 4. OPTIONAL — vector recall. Everything degrades to lexical-only
#    without this (see Hybrid retrieval below); nothing else breaks.
ollama pull nomic-embed-text
```

No config, no consent prompt (plugins are trusted by directory placement),
no dependencies beyond the Python stdlib — Ollama is optional and reached
over HTTP, not installed as a package. The palace directory
(`~/.hermes/memory-palace/`) is itself a git repo: the nightly audit commits
a snapshot before and after it runs, so a bad auto-fix is one `git revert`
away.

> **Source of truth note:** at runtime the plugin imports
> `recall_hook.py` / `memory_hook.py` from `~/.hermes/scripts/`, not from its
> own `scripts/` folder — those are reference copies for fresh installs. If
> you change the live scripts, refresh the copies here before committing.

## Repository layout

```
fusion-memory/
├── plugin.yaml        # Hermes plugin manifest
├── __init__.py        # register(ctx): bootstrap + hook + tool + command
├── scripts/           # reference copies of the runtime/pipeline scripts
│   ├── recall_hook.py       # search + recall logic (single source of truth)
│   ├── memory_hook.py       # capture: extract → route → file → KG
│   ├── memory_capture.py    # raw capture pass
│   ├── embed_index.py       # incremental vector index builder (embed.db)
│   ├── audit_prep.py        # nightly audit: findings for the self-healing agent
│   └── recall_aliases.json  # alias/synonym expansion table for lexical scoring
└── README.md
```

## Tuning knobs

All in `scripts/recall_hook.py` (the live copy in `~/.hermes/scripts/`):

| Constant | Default | Meaning |
|----------|---------|---------|
| `MAX_CONTEXT` | 1800 | max chars injected per turn |
| `MIN_MSG_LEN` | 20 | messages shorter than this are never recalled against |
| `STOPWORDS` | ~30 words | tokens ignored when scoring |

## Design notes / known ceilings

- **Hybrid retrieval.** `recall()` unions two hit-sets: lexical token scoring
  (alias/synonym-expanded via `recall_aliases.json`) and a vector search
  (Ollama `nomic-embed-text` on `localhost:11434`, index at
  `~/.hermes/memory-palace/embed.db`, built incrementally by the capture
  cron via `embed_index.py`, cached in memory keyed on the index's mtime).
  Warm recall runs ~0.3 s. If Ollama is down or the index is locked, the
  vector side is skipped silently and recall falls back to the original
  lexical-only path — a broken upgrade can never break a turn.
- **Routing hygiene.** `EXTRACT_PROMPT` is constrained so technologies are
  captured as topics, never projects — paired with the audit's wing-
  dissolution rule (technologies are rooms, never wings) so tech mentions
  don't spawn spurious wings in the first place.
- **Playbook dedup is LLM-judged**, not enforced: the hook tells the agent to
  check the directory before creating. Two sessions creating the same
  playbook simultaneously is possible and benign — merge when noticed.
- **The hook fires on every qualifying turn**, not just task starts. The
  1800-char cap keeps the per-turn tax bounded.

## Credits

- **[Fusion Brain](https://github.com/RegardV/Fusion-Brain)** — the semantic
  vault pattern (LLM wiki after Andrej Karpathy, resolver after Garry Tan,
  single front door after Mario Valle Reyes).
- **[MemPalace](https://github.com/MemPalace/mempalace)** — the
  wings/rooms/closets/drawers organising principle. This plugin borrows the
  structure, not the code; MemPalace itself is a separate, excellent project.

MIT licensed.
