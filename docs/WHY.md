# Why fusion-memory exists

Yesterday I asked my agent about "theme styling loading slowly after purging on the LMS." Those words appear almost nowhere in its memory. What its memory actually contains is a note from July 12th: *"the occasional >5s page load reports are the cold theme-CSS recompile after a cache purge, not a slow app."* Different vocabulary, same fact.

The agent found it anyway, in 0.3 seconds, before it started working — because a hook embedded my sentence into 768 numbers, compared it against 873 stored memories, and injected the three closest matches into the turn. It also told the agent: *no playbook exists for this yet — if you end up doing it as a procedure, write one down.*

That is fusion-memory: a Hermes plugin that recalls what the agent already knows *before* it acts, and turns repeated work into living run-books. This page is about why it needs to exist when Hermes already ships with four memory layers.

## The problem: agent memory is a barbell

Hermes' native memory is genuinely good, and it is shaped like a barbell.

On one end sits **curated memory** — two files, `MEMORY.md` and `USER.md`, hard-capped at 2,200 and 1,375 characters (~1,300 tokens total), injected into every system prompt. The cap is a feature: when a write would overflow, the tool refuses and the agent must consolidate. This layer holds identity — who you are, how you like to work, the handful of facts worth paying for on every single turn.

On the other end sits **session search** — every conversation ever, stored verbatim in SQLite with full-text search. Unlimited, exact, and *pull-only*: it helps precisely when the agent already suspects something is there and goes looking.

Between 1,300 hot tokens and an ever-growing cold transcript archive, there is — out of the box — nothing. Six months of distilled operational knowledge — which server runs which stack, what fixed the printer, why the cache is slow on Mondays — doesn't fit in the curated files and drowns in the transcripts. Worse, nothing *pushes* that knowledge at the agent. A lesson learned in March helps in July only if the July agent thinks to search for it. Mostly it doesn't. It re-derives, re-debugs, re-asks.

Hermes knows this gap exists: its fourth layer is a socket for memory provider plugins — Honcho, Mem0, Supermemory and five others — that prefetch relevant memories per turn and sync conversations out. But only one provider can be active, none is by default, and the sockets mostly lead to cloud APIs and opaque stores. Even the local options (Holographic, a bundled SQLite fact store, and — since Hermes 0.19 — a self-hosted Supermemory server) share the interface's blind spot: the provider contract feeds them conversation turns and nothing else — they only ever see chat.

## What fusion-memory puts in the gap

The plugin fuses two open-source ideas and fills the middle tier:

- **[Fusion Brain](https://github.com/RegardV/Fusion-Brain)** contributes the semantic discipline: a single front door (`HOME.md`), a routing table (`RESOLVER.md`) that decides where every fact lives, and a nightly self-healing audit — so the store is *curated*, not accreted.
- **[MemPalace](https://github.com/MemPalace/mempalace)** (by the [MemPalace team](https://github.com/MemPalace)) contributes the shape: wings (projects and people) → rooms (topics) → closets and drawers — so retrieval is scoped to a wing, not a trawl through a flat corpus. Full credit to that team — their store-everything-verbatim philosophy and palace structure hold the highest published LongMemEval retrieval scores, all local, all free; this plugin borrows their structure, not their code.

Around that store, the plugin wires four behaviors into Hermes' plugin API:

1. **Recall is pushed, every turn.** A `pre_llm_call` hook scores the incoming request two ways — alias-expanded keyword matching (it knows "icc" means InnerCanvas and "push live" means deploy) unioned with local vector search (Ollama, `nomic-embed-text`, a 274 MB model) — and injects the top hits. If Ollama is down, it silently degrades to keywords. If everything fails, the turn proceeds untouched. ~0.3 s warm.
2. **Capture is immediate.** A session-end hook fires the extraction pipeline the moment a conversation ends; a 30-minute cron is the backstop. One file lock serializes every entry point.
3. **Contradictions surface instead of accumulating.** When a new fact conflicts with a stored one on a functional predicate ("hermes runs_on port 8787" vs "port 9999"), it's logged for resolution rather than silently coexisting.
4. **The palace heals itself nightly.** A 03:00 audit agent resolves contradictions, archives stale playbooks, merges duplicates, and dissolves misrouted wings — and because the palace is a git repository, every audit run is one `git revert` from undone.

Plus the piece none of the native layers or providers have: **playbooks**. One markdown file per repeatable procedure, injected when a matching task arrives, amended by the agent every time it executes one. Procedures that get *better* with use, with a "Last verified" date so staleness is visible.

## Side by side

| | L1 — Curated (`MEMORY.md`/`USER.md`) | L2 — Background review | L3 — Session search | L4 — Provider plugins | fusion-memory |
|---|---|---|---|---|---|
| **Capacity** | ~1,300 tokens | (curates L1) | Unlimited | Unlimited | Unlimited |
| **Content** | Identity, standing preferences | — | Raw verbatim transcripts | Extracted memories, opaque | Distilled facts, routed into wings/rooms + a knowledge graph |
| **Written by** | Agent tool, on overflow must consolidate | Auto-curation every 10 turns | Everything, automatically | Per-turn sync to the provider | LLM extraction: 30-min cron + session end + daily vault ingest |
| **Recall** | Always in prompt | — | Pull — agent must search | Pushed prefetch per turn | Pushed per turn (hybrid lexical ∪ vector) + on-demand tool + `/memory` command |
| **Sees** | Conversations | Conversations | Conversations | Conversations | Conversations **and** the infrastructure vault |
| **Reasoning** | Forced consolidation | LLM judgment | — | Varies by provider | Write-time contradiction detection → nightly resolution |
| **Self-healing** | — | — | — | Varies | Nightly audit, git-snapshotted, revertible |
| **Procedures** | — | (skills are the nearest analog) | — | None offer it | Playbooks — living run-books, amended per execution |
| **Auditability** | Two readable files | — | SQLite queries | Trust the service | Markdown files under git; routing rules are a readable doc |
| **Dependencies** | None | None | None | pip installs, usually API keys, often cloud | Python stdlib; Ollama optional (degrades without it) |
| **Cost** | Free | Free | Free | Often metered | Free, fully local |

## How it fits — a stack, not a replacement

Nothing native was turned off. The layers now do what each is best at:

```
every turn      L1  MEMORY.md / USER.md      →  who you are          (~1,300 tokens, always)
every turn      ★   fusion-memory recall     →  what you know        (only what matches, ≤1,800 chars)
mid-task        ★   memory_search tool       →  "look something up"
when needed     L3  session_search           →  exactly what was said, verbatim
background      L2  10-turn review           →  keeps L1 tight
background      ★   capture + nightly audit  →  keeps the palace true
```

Functionally, fusion-memory *is* a Layer-4 provider — prefetch, sync, extract — implemented as ~600 lines of stdlib Python against local files instead of a service. The comparison to the eight official providers comes down to what each side brings: most offer managed infrastructure; the nearest neighbor, Holographic, is local like this one but stores facts in an opaque database and, like every provider, sees only chat. This offers playbooks, vault ingest, and a memory you can open in Obsidian, grep, diff, and revert. For a single operator running everything local-first, that trade isn't close.

## What else: it was built the way it works

One meta-note worth recording. This system was implemented in an afternoon by agent subagents executing a written plan task-by-task, each task gated by an independent reviewer — and the review loops caught two bugs that would have shipped silently: a lock design that would have quietly disabled session-end capture forever (the reviewer *empirically reproduced* the flock self-conflict before flagging it), and a stale duplicate of the nightly audit job. An agent building its own memory, with other agents checking the work, is the same pattern the memory itself now runs every night at 03:00.

What's deliberately not built: embeddings beyond one small local model, vector databases, trust-scoring feedback loops, cross-agent sync. Each has a known upgrade path documented in the README's design notes, and none earns its complexity until a symptom shows up. The shortest path to a memory that works turned out to be markdown, SQLite, one 274 MB model, and a nightly janitor with a git remote conscience.

*MIT licensed, like the ideas it borrows. Repo: [RegardV/hermes-fusion-memory](https://github.com/RegardV/hermes-fusion-memory).*
