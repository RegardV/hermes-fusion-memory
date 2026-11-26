![Fusion Memory](FusionMemory.jpg)

# fusion-memory

A [Hermes](https://github.com/NousResearch/hermes-agent) plugin that gives the agent a
long-term memory it consults **before** acting: a Fusion Brain + MemPalace
hybrid store that recalls relevant past knowledge into every turn, maintains
living **playbooks** of repeatable procedures, and heals itself nightly — all
local, all plain files, no external services.

```
you: "why are app pages slow after a cache purge?"
        │
        ▼  pre_llm_call hook (in-process, ~0.3 s)
        │  injects: 3 matching memory closets + best-matching playbook
        ▼
agent: "Cold theme-CSS recompile — Boost Union regenerates its CSS on
        first request. Not a slow app; run the warm-up script after purging."
        (answered from memory, zero tool calls — real output, 2026-07-16)
```

## Where it fits in Hermes' native memory

Hermes ships four memory layers. They're shaped like a barbell: ~1,300 tokens
of always-loaded identity on one end, an ever-growing archive of raw
searchable transcript on the other, and — out of the box — nothing in
between. fusion-memory is the middle tier — the
distilled operational knowledge that doesn't fit in the curated files and
drowns in the transcripts, *pushed* at the agent instead of waiting to be
searched for.

| Layer | What it is | Role after fusion-memory |
|---|---|---|
| L1 `MEMORY.md`/`USER.md` | Two capped files (2,200 + 1,375 chars) in every system prompt | Unchanged — identity and standing preferences |
| L2 Background review | Auto-curates L1 every 10 turns | Unchanged |
| L3 `session_search` | Every conversation verbatim, FTS5, pull-only | Unchanged — the forensic layer ("what exactly was said") |
| L4 Provider plugins | Socket for memory providers (Mem0, Honcho, Holographic, …) — one active at a time, none by default; mostly cloud APIs, and all fed conversations only | **fusion-memory fills this slot** — same prefetch/sync/extract lifecycle, ~600 lines of stdlib Python over markdown + SQLite, and it also sees the infrastructure vault |
| **fusion-memory** | Wings → rooms → closets/drawers, knowledge graph, playbooks | What you know, injected when relevant |

Nothing native is disabled; the layers stack. The longer argument — and the
full side-by-side against the eight official L4 providers — is in
[docs/WHY.md](docs/WHY.md).

## What it does

Five things, wired through Hermes' plugin API (`register(ctx)`):

1. **Recall, pushed into every turn.** A `pre_llm_call` hook scores your
   message against every memory two ways — alias-expanded keyword matching
   (knows your shorthand: "icc" → InnerCanvas, "push live" → deploy) unioned
   with local vector search (Ollama `nomic-embed-text`, 274 MB) — and injects
   the top 3 hits as `path: snippet` lines plus the best-matching playbook.
   Guard rails: silent under 20 chars, ≤1,800 chars injected, ~0.3 s warm,
   and every failure degrades to keyword-only, then to nothing — a broken
   recall can never break a turn.

2. **Playbooks — procedures that learn.** One markdown file per repeatable
   procedure in `~/.hermes/playbooks/`. First time a task type appears, the
   hook tells the agent to write one (after checking for a same-procedure
   file under another name); every repeat injects it; every completion amends
   it in place and bumps its `Last verified` date.

3. **Capture, immediately and on schedule.** An `on_session_end` hook fires
   the extraction pipeline the moment a conversation ends; a 30-minute cron
   is the backstop; an optional daily job delta-ingests an Obsidian
   infrastructure vault (git-versioned core → palace, deduped, see
   [vault-sync/](vault-sync/README.md)). An LLM distills decisions/facts/discoveries and routes them via
   `RESOLVER.md` rules into wings (projects/people) → rooms (topics) →
   closets (summaries) + drawers (detail), plus a SQLite knowledge graph.
   Every fact carries a `QUOTE:` — the chat's own words for it — and code checks
   that quote against the exact text the model was shown. A fact the chat never
   said is still filed, but tagged `QUOTE_CHECK: not found in source` for the
   nightly audit, never silently trusted.
   One `fcntl` lock serializes every entry point. Conflicting facts on
   functional predicates ("runs_on port 8787" vs "port 9999") are logged to
   `contradictions.md` instead of silently coexisting.

4. **Nightly self-healing.** `audit_prep.py` finds problems **deterministically**
   (no LLM): logged contradictions, playbooks stale >90 days, exact-duplicate
   notes, same-summary closets, facts whose quote failed the source check,
   empty wings, and core `MEMORY.md`/`USER.md`
   files at ≥90% of their char limit (root and every profile) — at the limit
   Hermes' memory tool silently refuses new saves. A 03:00 `palace-audit` agent
   then acts on that report: exact duplicates are removed by the script
   (`audit_prep.py --dedupe --apply`, oldest copy kept), never judged by the
   model; the agent resolves contradictions (including closing the losing
   knowledge-graph triple), merges up to 10 same-summary groups, archives stale
   playbooks, trims full core memory into closets, deletes empty wings, and
   dissolves misrouted technology-named wings (rule 2b: technologies are rooms,
   never wings). The palace is a git repository and the audit snapshots
   before/after — any bad night is one `git revert` away.

5. **On-demand access** — a `memory_search` tool for the agent mid-task, and
   a `/palace` slash command for you, in the CLI and every gateway platform.

## Examples

**Semantic recall across vocabulary** (real test — the stored fact says
"cold theme-CSS recompile after a cache purge"; the query shares almost no
words with it):

```
$ echo '{"user_message":"theme styling loads slowly after purging on the lms"}' \
    | python3 ~/.hermes/scripts/recall_hook.py
{"context": "[recall] No playbook matched this request. ...
[recall] .../wing_moodle/rooms/.../closet_0001.md: SUMMARY: App cache
warm-up scripts — the >5s page loads are the cold theme-CSS recompile ..."}
```

**The slash command:**

```
/palace                     → Memory palace: 48 wings, 873 closets, 769 drawers. Playbooks: 0.
/palace search app cache → scored hits with file paths + snippets
```

**What a playbook looks like** (illustrative — the agent writes these as
repeatable procedures come up):

```markdown
# App cache warm-up

**Last verified:** 2026-07-16

## Goal
Pre-compile theme CSS after a cache purge so first visitors don't eat >5s loads.

## Steps
1. ssh host1, run ~/bin/app-warmup.sh <instance>
2. Verify with curl -w '%{time_total}' against the login page.

## Gotchas
- Boost Union recompiles per-theme; warm every instance, not just one.
```

The next time you say "purge and warm the founders app," this file is
injected with the instruction: *follow it, amend it with anything new before
finishing.*

**What the agent sees** — the hook appends to your message:

```
[recall] Playbook exists: ~/.hermes/playbooks/app-cache-warmup.md — read it
and follow it; amend it with anything new you learn before finishing.
[recall] ~/.hermes/memory-palace/wings/wing_project-a/rooms/app/closets/closet_0003.md: ...
```

## Install — and what each phase unlocks

Installs in **layers. Each works on its own; nothing downstream breaks if you stop
at any rung.** Phase 1 gives you a working memory in two minutes; the rest is opt-in.

### Phase 1 — Core memory  *(required · ~2 min · zero config · stdlib only)*

```bash
# The plugin
git clone https://github.com/RegardV/hermes-fusion-memory ~/.hermes/plugins/fusion-memory

# The pipeline scripts it runs (reference copies ship in scripts/ → live in ~/.hermes/scripts/)
cp ~/.hermes/plugins/fusion-memory/scripts/* ~/.hermes/scripts/

# Enable (standalone Hermes plugins are opt-in), then restart Hermes (CLI and/or gateway)
hermes plugins enable fusion-memory

# Verify the pipeline (stdlib only, no LLM, no network)
python3 ~/.hermes/scripts/audit_prep.py --self-test
for t in ~/.hermes/scripts/test_*.py; do python3 "$t"; done
```

**Capture uses the same LLM as Hermes — by default.** Settings live in
`~/.hermes/scripts/memory_llm.json` (user data: updates never overwrite it — and never
edit a URL into `memory_hook.py`, updates do overwrite that):

```json
{
  "url": "auto",
  "model": "auto",
  "max_tokens": 4000,
  "extra": {"chat_template_kwargs": {"enable_thinking": false}}
}
```

- **`"auto"` follows Hermes**, checked on every run, so switching Hermes' model or port
  needs no change here. `url` = `model.base_url` from `~/.hermes/config.yaml`. `model` =
  the model the server has **loaded** (llama-swap `/running`), else Hermes'
  `model.default`, else the only id in `/v1/models`. It never just takes the first
  listed id: on a multi-model llama-swap that would load a second model and evict yours.
- **Pin both** only for a dedicated capture server, e.g.
  `"url": "http://localhost:7999/v1/chat/completions", "model": "<id from /v1/models>"`.
  Anything that routes by name (llama-swap, vLLM, hosted APIs) answers a wrong model
  with **404**. If Hermes uses a paid hosted API, pin a local endpoint here, or every
  hourly capture bills that API.
- **`extra`** is merged into the request body. The example turns off Qwen3-style
  thinking: a reasoning model otherwise spends `max_tokens` thinking, the JSON reply
  gets cut off, and capture logs *"hit max_tokens"*. Leave it `{}` for other models.
- Then prove it: `hermes cron run <memory-hook id>` and read the newest file in
  `~/.hermes/cron/output/<id>/` — you want *"Capturing N fact(s)"*, not *"LLM unavailable"*.

`MEMORY_LLM_URL` / `MEMORY_LLM_MODEL` env vars override the file for manual runs, but
**don't rely on `~/.hermes/.env` for them**: Hermes runs cron scripts with a scrubbed
environment, and `.env` values do not reach the hourly capture.

On first load, bootstrap creates the palace skeleton — `~/.hermes/memory-palace/`
with `HOME.md` (front door) + `RESOLVER.md` (routing rules) — and `~/.hermes/playbooks/`.

**Make the palace a git repo** so the nightly audit's snapshots are revertible:

```bash
cd ~/.hermes/memory-palace && git init -q
printf '%s\n' kg.db embed.db .capture.lock .ingest_state.json > .gitignore
git add -A && git commit -qm "init palace"
```

✅ **Unlocks:** pushed recall on every turn (silent until memories accumulate), the
`memory_search` tool, and the `/palace` command.

### Phase 2 — Vector recall  *(optional · one command)*

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull nomic-embed-text          # 274 MB
```

✅ **Unlocks:** hybrid recall (keyword ∪ semantic) — finds facts written in
different words than your query. Skip it and recall degrades cleanly to keyword-only.

### Phase 3 — Automatic capture & nightly self-heal  *(recommended)*

```bash
# 30-min capture backstop (session-end capture already fires via the plugin hook)
hermes cron create --name memory-hook --script memory_hook.py --no-agent "30m"

# 03:00 self-healing audit — the prompt ships version-controlled, no pasting
hermes cron create --name palace-audit --script audit_prep.py --deliver local "0 3 * * *" \
  "$(cat ~/.hermes/scripts/palace_audit_prompt.md)"
```

✅ **Unlocks:** capture runs unattended; a nightly janitor resolves contradictions,
merges duplicates, and keeps routing clean — every run git-snapshotted, one
`git revert` from undone. (Bootstrap logs a one-line warning until these two exist.)

### Phase 4 — Infrastructure vault pipeline  *(optional · power feature)*

A central memory core: your machines scanned nightly into a git-versioned Obsidian
vault, then delta-fed into the palace. **Full setup in
[vault-sync/README.md](vault-sync/README.md)** — in short:

```bash
# 1. Tell the ingest who your people/projects are (technologies stay in `topics`)
$EDITOR ~/.hermes/scripts/ingest_entities.json

# 2. Stand up the scanner (Stage 1): copy vault-sync/ templates into your vault's
#    .sync/, edit YOUR host list, schedule on the SYSTEM crontab (e.g. 12 7 * * *)

# 3. Baseline the palace ingest once (records current vault as "seen", imports nothing)
python3 ~/.hermes/scripts/ingest_infrastructure.py

# 4. Schedule Stage 2 AFTER the scan
hermes cron create --name daily-infrastructure-ingest \
  --script daily_infra_ingest.py --no-agent "30 7 * * *"
```

✅ **Unlocks:** cold infrastructure knowledge — which server runs what, the fix that
took an afternoon — pushed into recall and kept current by daily deltas. Safe by
default: no vault yet → the ingest prints a skip and exits 0.

> **Ordering matters:** `03:00` audit → `07:12` scan (→ vault) → `07:30` ingest
> (→ palace). Stage 2 runs *after* Stage 1 so the palace gets the same morning's
> changes; the audit runs earlier so it never fights fresh imports.

## Customize — the data you bring

The repo ships the **system**; three files hold **your data** (all local — the
shipped copies are placeholders):

| File | Ships as | Make it yours |
|---|---|---|
| `~/.hermes/scripts/ingest_entities.json` | empty people/projects + generic tech `topics` | your people & projects (they own wings); keep technologies in `topics` — they become rooms, never wings (rule 2b) |
| `~/.hermes/scripts/recall_aliases.json` | generic synonyms (`deploy`, `wp`, …) | your shorthand — `"icc": ["innercanvas"]`, `"k8s": ["kubernetes"]` |
| `~/.hermes/scripts/memory_llm.json` | `"auto"` (follow Hermes' model) | pin a URL/model for a dedicated capture LLM; token budget; extra request fields (Phase 1) |
| `vault-sync/SYNC-PROMPT.md` | `<host>` placeholders | your real hostnames + per-host spot-checks |

Paths honor `HERMES_HOME` and `INFRA_VAULT` env overrides. Recall tuning knobs are
at the top of `scripts/recall_hook.py` (`MAX_CONTEXT` 1800, `MIN_MSG_LEN` 20,
`STOPWORDS`).

## Use

Day to day: **nothing**. Recall is ambient — it fires on every qualifying
turn in the CLI and every gateway platform. What's worth doing:

- **Name playbooks with the words a future request would contain** —
  filenames are search keys.
- `/palace` for a health glance; `/palace search <query>` when you want to
  see what the agent would see.
- **Skim the audit's git commits** occasionally:
  `git -C ~/.hermes/memory-palace log --oneline`. Disagree with a merge?
  `git revert` it.
- If you edit the live scripts in `~/.hermes/scripts/`, refresh the copies
  in this repo's `scripts/` before committing (they're separate files).

## Update an existing install

```bash
cd ~/.hermes/plugins/fusion-memory && git pull

# Code only — the JSON files (entities, aliases, memory_llm) hold YOUR data; don't overwrite them
cd scripts && cp *.py palace_audit_prompt.md ~/.hermes/scripts/

# The audit prompt is copied into the cron job when it is created, so push the new one
hermes cron edit "$(hermes cron list | awk '/^ +[0-9a-f]+ \[/{id=$1} /Name: +palace-audit$/{print id; exit}')" \
  --prompt "$(cat ~/.hermes/scripts/palace_audit_prompt.md)"

python3 ~/.hermes/scripts/audit_prep.py --self-test   # then restart Hermes
```

**Upgrading from 1.1 or earlier:** the old duplicate check could never fire (it compared
each closet's `DATE:`/`TOPIC:` header lines), so an older palace may hold many duplicates.
Clean them once, then let the nightly audit keep up:

```bash
cd ~/.hermes/memory-palace && git add -A && git commit -qm "pre-dedupe snapshot"
python3 ~/.hermes/scripts/audit_prep.py --dedupe            # preview: what would go
python3 ~/.hermes/scripts/audit_prep.py --dedupe --apply    # keeps the oldest copy of each
python3 ~/.hermes/scripts/embed_index.py                    # drop deleted paths from the index
git add -A && git commit -qm "dedupe"
python3 ~/.hermes/scripts/audit_prep.py | grep -A6 "Core memory"   # any full MEMORY.md/USER.md?
```

**New in 1.2 — create the capture settings file once** (updates copy code only, so it is
not created for you), then fill it in as in Phase 1:

```bash
[ -f ~/.hermes/scripts/memory_llm.json ] || \
  cp ~/.hermes/plugins/fusion-memory/scripts/memory_llm.json ~/.hermes/scripts/
```

1.1 hard-coded `max_tokens: 1500`; 1.2 defaults to 4000 and reports truncation plainly.

Also from 1.1: `memory_hook.py` numbered new closets *count + 1*, which overwrites the
newest closet in any room where one was deleted. 1.2 uses *max + 1* — update before
deduping a live palace.

## Remove

```bash
# 1. Disable the plugin (removes hooks, tool, /palace on next restart)
hermes plugins disable fusion-memory

# 2. Remove the cron jobs (get ids from `hermes cron list`)
hermes cron remove <memory-hook-id> <palace-audit-id> <daily-ingest-id>

# 3. Delete the code
rm -rf ~/.hermes/plugins/fusion-memory
rm ~/.hermes/scripts/{recall_hook.py,recall_aliases.json,memory_hook.py,memory_capture.py,embed_index.py,audit_prep.py,palace_audit_prompt.md,memory_llm.json}
# Phase 4 only:
rm -f ~/.hermes/scripts/{ingest_infrastructure.py,daily_infra_ingest.py,ingest_entities.json}

# 4. Your memories — keep or delete deliberately
#    ~/.hermes/memory-palace/   (the knowledge; it's a git repo — archive it)
#    ~/.hermes/playbooks/       (your procedures — probably keep these)

# 5. Optional: remove Ollama if nothing else uses it
sudo systemctl disable --now ollama && sudo rm /usr/local/bin/ollama
```

Native Hermes memory (L1–L3) is untouched throughout — removing this plugin
returns you exactly to stock behavior.

## Troubleshooting

| Symptom | Check |
|---|---|
| No recall injected | `hermes plugins list` → enabled? Restarted since? Message ≥20 chars? `/palace search <your words>` — does anything match? |
| Recall feels keyword-only | `curl -s localhost:11434/api/tags` — Ollama up? First call after idle takes ~10 s (cold model load), then it's warm. |
| Nothing new captured | `hermes cron list` → `memory-hook` last status ok? Log line "another capture run is in progress, skipping" is normal (the lock doing its job). |
| Stale paths in recall right after an audit | Self-heals on the next capture run (the index refreshes even with no new messages). |
| `/palace` missing | It was `/memory` before v1.1 — that name collides with a Hermes built-in. Update + restart. |
| Ingest prints "No git vault…" | Phase 4 not set up, or `INFRA_VAULT` points at a non-repo. Stand up the vault ([vault-sync/](vault-sync/README.md)) or `export INFRA_VAULT=…`. It exits 0 by design — not an error. |
| A `wing_<technology>` keeps reappearing | That technology is listed under `projects` in `ingest_entities.json` — move it to `topics`. Technologies are rooms, never wings (rule 2b). Tonight's audit dissolves the stray wing. |
| Palace ballooned overnight | Confirm the ingest is the delta version: `python3 ~/.hermes/scripts/ingest_infrastructure.py` should report a small delta or 0, never hundreds. Check `.ingest_state.json` exists (the dedup marker). |
| First nightly audit on a brand-new palace | Runs clean (0 findings) and commits — no crash on an empty `wings/`. |
| Agent stopped saving new memories / memory tool errors about the limit | Core `MEMORY.md` or `USER.md` is full. `python3 ~/.hermes/scripts/audit_prep.py \| grep -A6 "Core memory"` lists them (root and profiles). Move project/infra detail into closets, keep the file a `§`-separated list under ~60% of its limit. The nightly audit does this too. |
| Recall shows the same note twice | Duplicates. `audit_prep.py --dedupe` previews, `--dedupe --apply` removes (snapshot first) — see *Update an existing install*. |
| Capture writes nothing: *"LLM unavailable … 404"* | A pinned `model` (or URL) your server doesn't serve — compare `memory_llm.json` with `curl -s <host>/v1/models`, or set both back to `"auto"` (Phase 1). Capture retries every run and never advances past unread messages, so nothing is lost once fixed. |
| Capture writes nothing: *"hit max_tokens"* or *"not valid JSON"* | A reasoning model used the budget thinking. Set `"extra": {"chat_template_kwargs": {"enable_thinking": false}}` or raise `max_tokens` in `memory_llm.json`. |

## Repository layout

```
fusion-memory/
├── plugin.yaml               # manifest (declares hooks + tool)
├── __init__.py               # register(ctx): bootstrap, hooks, tool, command
├── scripts/                  # reference copies of the pipeline (live in ~/.hermes/scripts/)
│   │  # ── core (Phases 1–3) ──
│   ├── recall_hook.py            # hybrid recall (lexical ∪ vector) — single source of truth
│   ├── recall_aliases.json       # shorthand → canonical terms (generic template; make it yours)
│   ├── memory_hook.py            # capture: extract → route → file → KG, + contradiction log
│   ├── memory_llm.json           # capture LLM url/model/max_tokens/extra (template; make it yours)
│   ├── memory_capture.py         # raw capture pass
│   ├── embed_index.py            # incremental vector index (Ollama → sqlite)
│   ├── audit_prep.py             # nightly findings report (deterministic) + --dedupe + --self-test
│   ├── palace_audit_prompt.md    # the audit agent's instructions (system-agnostic)
│   │  # ── vault pipeline (Phase 4) ──
│   ├── ingest_infrastructure.py  # Stage 2: vault git-delta → palace (idempotent, rule-2b)
│   ├── daily_infra_ingest.py     # cron wrapper for Stage 2
│   └── ingest_entities.json      # people/projects/topics vocabulary (empty template; make it yours)
├── vault-sync/               # Stage 1 templates: machines → vault
│   ├── run-sync.sh               # headless claude -p sweep + deterministic git commit
│   ├── SYNC-PROMPT.md            # the scan instructions (<host> placeholders — edit these)
│   └── README.md                 # full two-stage setup + ordering
├── docs/
│   ├── WHY.md                    # the full story + provider comparison
│   └── plans/                    # the implementation plan this was built from
└── README.md
```

## Design notes / known ceilings

- **Hybrid retrieval, local-first.** Keyword scoring runs always; vectors are
  additive and optional. Brute-force cosine over an in-memory, mtime-keyed
  cache — fine to ~50k files, swap for a vector lib only past that.
- **Playbook dedup is LLM-judged**, not enforced. Two sessions creating the
  same playbook simultaneously is possible and benign — the audit merges it.
- **The audit is autonomous but bounded**: max 3 wings dissolved and 10
  same-summary groups merged per night, conservative-when-unsure, and every run
  is a git commit.
- **The quote check proves the words, not the reading.** It catches a fact the chat
  never stated (the classic invented detail). It cannot catch a summary that misreads
  a real quote — the quote sits next to the summary so you, and the audit, can see both.
  Closets captured before 1.3 have no quote and are not flagged.
- **Detection is code, judgement is the model.** Everything that can be checked
  mechanically (duplicates, limits, staleness, empty wings) is found by
  `audit_prep.py`; the agent only acts on findings. A model asked to check its
  own palace tends to agree with itself, and a broken detector looks exactly like
  a clean night — so `audit_prep.py --self-test` plants the cases it must catch.
- **Duplicate identity** = note text minus `DATE`/`SOURCE`/`CONFIDENCE` lines,
  with `PEOPLE`/`PROJECTS` compared as sets. Notes that share a summary but
  differ in body are left to the agent to merge.

## Credits

- **[Fusion Brain](https://github.com/RegardV/Fusion-Brain)** — the semantic
  vault pattern (LLM wiki after Andrej Karpathy, resolver after Garry Tan,
  single front door after Mario Valle Reyes).
- **[MemPalace](https://github.com/MemPalace/mempalace)** by the
  [MemPalace team](https://github.com/MemPalace) — the
  wings/rooms/closets/drawers organising principle, and the palace metaphor
  itself. Structure borrowed, code not; MemPalace is a separate, excellent
  project (highest published LongMemEval retrieval scores, fully local) and
  deserves your star.

MIT licensed.
