# Fusion Memory vs. "Graph Engineering" (Karpathy Loop / Anthropic Playbook)

**Date:** 2026-07-29
**Source paper:** `~/Downloads/Graph-Engineering-Athropic-Karpathy-Loop.pdf` — *Agentic Software
Engineering Practice 2026*, an independent synthesis of Karpathy's autoresearch/AgentHub and
Anthropic's Building Effective Agents / Dynamic Workflows / Knowledge Graph Construction Cookbook.
Not affiliated with or endorsed by either.
**Our system:** `~/.hermes/memory-palace` + `~/.hermes/scripts/*` + `plugins/fusion-memory`,
measured live on 2026-07-29.

---

## 1. What the paper actually argues

The paper is not really about knowledge graphs. Its thesis is about **where the bottleneck sits**:

> "The single most important insight is that the bottleneck is often not the next model call. It is
> the placement of memory and evaluation."

It stages five architectures, each externalising a different bottleneck — a **loop** externalises
iteration, a **chain** task order, a **swarm** parallel search, a **DAG** experiment lineage, a
**knowledge graph** shared facts and cross-session memory. The graph is the last stage because it is
the one that survives the run: *"the agent forgets, the graph does not."*

Its memory model, concretely:

| Element | Specification |
|---|---|
| Node types | `Entity, Claim, Source, Artifact, AgentRun, Evaluation, Task, Commit, Metric` |
| Edge types | `MENTIONS, SUPPORTS, CONTRADICTS, DERIVED_FROM, PRODUCED, EVALUATES, REVISES, SUPERSEDES, DEPENDS_ON, PARENT_OF, RESOLVED_TO` |
| Build pipeline | Extraction (cheap model, schema-constrained) → Resolution (stronger model, additive + reversible) → Assembly (property graph) → Querying (bounded subgraph, edge-level citations) |
| Four write invariants | (1) every claim has a source or is marked inference; (2) every artifact has an authoring run and version; (3) every evaluation identifies a rubric; (4) every superseded object remains addressable |
| Retrieval | *Graph-grounded context construction* — resolve task entities, expand 1–2 hops over allowed edge types, filter, serialize within a token budget, attach stable edge IDs for citation. Explicitly **not** context dumping. |
| Five planes | Control, Execution, Artifact, **Graph**, **Evaluation** — kept separate so "one chat transcript" doesn't become database, workflow engine and audit log at once |
| Evaluation | Per-layer metrics (Table III): extraction F1, resolution pairwise precision/recall + false-merge rate, graph component/density, query accuracy *and cited path* |
| Self-improvement | "Graph autoresearch" — the ratchet loop applied to the *extraction prompt, ontology, resolution policy and query serializer* rather than to `train.py` |

Two warnings matter for us specifically: **a high compression ratio is not automatically good**
(over-merging creates a connected but false graph), and **entity resolution can cause catastrophic
errors** — a false merge contaminates every downstream traversal.

---

## 2. What we actually built

A **Fusion Brain × MemPalace hybrid**: a semantic vault with routing discipline, over a filesystem,
with a SQLite triple store beside it.

```
memory-palace/
  HOME.md            front door (wing map)          ← rebuilt from disk each capture
  RESOLVER.md        routing decision tree
  kg.db              triples(s,p,o,valid_from,valid_until,created_at) + meta watermark
  embed.db           nomic-embed-text vectors, content-hash keyed
  wings/<wing>/rooms/<topic>/closets/*.md   compressed summaries
                                  /drawers/*.md   verbatim extracts
  contradictions.md  (append-only log — does not currently exist)
playbooks/*.md       procedural memory, agent-amended
```

**Live measurements (2026-07-29):** 39 wings · 1,582 closets · 1,429 drawers · 5,151 triples ·
6 playbooks · 192 distinct subjects · 188 distinct predicates.

Three writers, two schedules:

1. `memory_hook.py` — hourly cron + on session end. Reads new rows from `state.db` past a watermark,
   sends ≤24k chars to the local model with a schema-ish prompt, validates entries, writes one closet
   per fact and 1–3 triples. Watermark only advances on success, so LLM downtime retries rather than
   loses. `fcntl` lock serialises cron against session-end.
2. `ingest_infrastructure.py` — daily 07:30, ingests the `~/infrastructure` Obsidian vault by delta.
3. `audit_prep.py` + `palace_audit_prompt.md` — nightly 03:00. Emits a findings report
   (unresolved contradictions, stale playbooks, duplicate candidates, empty wings), then an LLM agent
   fixes them between a `pre-audit snapshot` commit and a result commit.

Retrieval is `recall_hook.py`, wired as an in-process `pre_llm_call` hook: token-score closets and
playbooks (filename hits ×3), union the top-3 lexical with top-3 vector hits above cosine 0.55,
truncate to 1,800 chars, inject. Plus a `memory_search` tool for mid-task lookup.

---

## 3. Where we map onto the paper's five planes

| Plane | Paper | Ours | Verdict |
|---|---|---|---|
| Control | Receives objectives, allocates budgets, decides when to stop | Hermes cron `jobs.json` — schedules, spend guard, per-job provider/endpoint pinning | **Present, modest.** No budget/stop semantics for memory work itself. |
| Execution | Tools, tests, sub-agents in isolation | Three scripts + one LLM agent for the audit | **Present.** |
| Artifact | Immutable versioned plans, drafts, reports, metrics | Palace is a **git repo**; the audit snapshots before and commits after | **Strong — arguably ahead of the paper**, which describes versioning but not a working reversibility mechanism. |
| Graph | Entities, claims, relations, provenance, lineage | `kg.db` exists | **Weak. See §4.** |
| Evaluation | Deterministic checks, model evaluators, rubrics, statistical scorers | Per-script `--self-test` asserts | **Effectively absent.** Self-tests check that code runs, not that memory is *correct*. |

---

## 4. The four real gaps, with evidence

### 4.1 The graph is written but never read — the central inversion

The paper's entire payoff is retrieval: *"retrieve the connected state needed for the current
decision rather than replay the entire history."*

Our recall path (`recall_hook.py:95-141`) reads **closets and playbooks only**. `kg.db` is never
queried at recall time. The graph is reachable solely through CLI verbs (`--search`, `query_entity`,
`render_graph`) that nothing in the live loop calls.

So we pay the full cost of maintaining a triple store and take none of the traversal benefit. Recall
is flat similarity search over documents — the paper's "Augmented LLM" retrieval-source pattern, the
*first* row of its Table I, not the shared-memory row we were aiming for. Every neighbouring fact a
1-hop expansion would surface is invisible.

### 4.2 Over half the graph is structurally degenerate

Top predicates by count:

| Predicate | Count | Share |
|---|---|---|
| `events` | 2,759 | 53.6% |
| `preferences` | 811 | 15.7% |
| `discoveries` | 430 | 8.3% |
| `did` | 406 | 7.9% |
| `works_on` | 301 | 5.8% |
| `facts` | 143 | 2.8% |
| `advice` | 44 | 0.9% |
| `runs_on` | 8 | 0.2% |

`events`, `preferences`, `discoveries`, `facts`, `advice` are not predicates — they are our **hall
names**, used as edge labels. They account for **81%** of the graph. The cause is
`ingest_infrastructure.py:207-212`:

```python
for project in projects:
    c.execute("INSERT INTO triples (...) VALUES (?,?,?,?)",
              (project, memory.hall, memory.summary[:100], today))
```

The object is a 100-character prefix of a summary. Actual stored rows look like:

```
('project-a', 'events', '| Domain | Points to | Unit | Status | |---|---|---|---| | example.com / www | host1 WP :8091 ')
('project-b',  'events', '| Domain | Points to | Unit | Status | |---|---|---|---| | example.com / www | host1 WP :8091 ')
```

A truncated markdown table, duplicated across six subjects. This is precisely what `memory_hook.py`'s
own extraction prompt forbids — *"Triples are atomic: 'o' is a value or short phrase, NEVER a sentence
fragment"* — but the vault ingester never calls the LLM and never passes through `_valid_entry`, so
the rule doesn't reach it.

The 192-subjects / 188-predicates ratio confirms it: predicates are nearly free-form, so there is no
ontology to traverse. The paper's fixed edge vocabulary (`SUPPORTS`, `CONTRADICTS`, `DERIVED_FROM`, …)
exists precisely to prevent this.

The LLM-extracted path is fine — `('Local LLM', 'runs_on', 'the workstation GPU')`,
`('media container', 'runs_on', 'host1 port 8000')` are exactly right. The mechanical path is the
problem.

### 4.3 No provenance, no resolution, no supersession

Against the paper's four write invariants:

| Invariant | Status |
|---|---|
| Every claim has a source or is marked inference | ✗ `write_closet()` emits DATE/TOPIC/TYPE/SUMMARY/CONFIDENCE/PEOPLE/PROJECTS — **no source field**. Triples have no source column. A claim cannot be traced to the session or vault file that produced it. |
| Every artifact has an authoring run and version | ~ Git gives versions; nothing records *which run* wrote a given closet. |
| Every evaluation identifies a rubric | ✗ No evaluations exist. |
| Every superseded object remains addressable | ✗ `valid_until` is **NULL on all 5,151 rows** — 0 closed triples, ever. |

Entity resolution is absent entirely. Distinct subjects currently include `Hermes`, `hermes`,
`Hermes HUD`, `Hermes Dashboard`, `Hermes STT`, `Hermes TTS`, `hermes agent configuration` — and
separately `moodle`, `CIPC Moodle`, `moodle code`, `moodle configurations`. Not even case folding.
The paper's §IV.D (resolution as a reasoning task, additive and reversible) has no counterpart here.

Contradiction tracking is wired but inert: `contradictions.md` **does not exist on disk**, because
`FUNCTIONAL_PREDICATES` covers 8 predicates of which only `runs_on` appears at all (8 rows), *and*
the bulk writer bypasses `KnowledgeGraph.add_triple()` with a raw `INSERT`, skipping the check
completely. The nightly audit dutifully reports "0 contradictions" every night — it is reporting on
an empty input, not a clean graph.

### 4.4 No evaluation layer — so nothing can be improved on purpose

Table III wants extraction F1, resolution pairwise precision/recall + false-merge rate, query accuracy
with cited paths. We have none, and no gold set to compute them against.

The consequence is that the pieces most worth optimising — `EXTRACT_PROMPT`, the hall taxonomy,
`RESOLVER.md`'s routing rules, the 0.55 cosine threshold, the 1,800-char budget — are all set by
judgement and never measured. The paper's "graph autoresearch" (§VII.A) is exactly the missing loop:
apply the ratchet to the extractor, not to the code.

Our nightly audit is a **linter**, not an evaluator. It finds structural smells (empty wings, redundant
rooms, word-overlap duplicates) — real value, and it has genuinely fixed things — but it cannot tell
you whether a captured fact is *true*, *atomic*, or *well-routed*.

---

## 5. Where we are ahead of the paper

Worth stating plainly, because the gap list above is long:

1. **Continuous autonomous capture.** The paper assumes documents arrive to be ingested. We capture
   from live session transcripts hourly and at session end, with a watermark that makes the pipeline
   resumable and lossless under LLM failure. There is no equivalent in the paper.
2. **Reversibility that actually runs.** Paper: "Can updates be undone?" as a checklist row. Ours: the
   palace is a git repo, the nightly audit commits a snapshot *before* mutating and a summary after.
   That is the artifact plane working, nightly, unattended.
3. **Procedural memory.** Playbooks (`~/.hermes/playbooks/`, agent-amended, with `Last verified:`
   dates the audit checks for staleness) have no analogue in the paper, which models only declarative
   claims. Recall deliberately prefers a matching playbook over raw memory — "an exact working recipe
   beats raw memory".
4. **Routing discipline.** `RESOLVER.md`'s decision tree — especially rule 2b, *technologies are never
   wings* — is a real ontology constraint the paper gestures at but never specifies. The audit enforces
   it, and has dissolved topic-named wings on several nights.
5. **Cost.** Everything runs on a local endpoint. The paper notes a 1,000-sub-agent run "can cost tens
   of dollars"; our whole memory system costs electricity.

---

## 6. Recommendations, cheapest first

| # | Change | Effort | Why |
|---|---|---|---|
| 1 | **Stop minting hall-as-predicate triples.** Fix `ingest_infrastructure.py:207-212` to emit real relations or nothing, and route it through `KnowledgeGraph.add_triple()` instead of raw `INSERT`. | ~1 function | Removes 81% of graph noise and switches on contradiction logging for the bulk writer in the same edit. |
| 2 | **Add provenance.** Two columns on `triples` (`source_path`, `run_id`) and a `SOURCE:` line in `write_closet()`. | ~10 lines + migration | Paper invariants 1–2. Nothing else on this list is trustworthy without it. |
| 3 | **Query the graph at recall time.** After lexical/vector hits, resolve subjects and expand 1 hop, appending edges within the existing 1,800-char budget. | Small | Converts `kg.db` from write-only to the shared-memory layer. This is the single change that makes us "graph engineering" rather than document search. |
| 4 | **Case-fold + alias table for entities.** Additive only — store aliases, never rewrite subjects. | Small–medium | Catches `Hermes`/`hermes` today; the paper's §IX.G warns why the aggressive version is dangerous. |
| 5 | **Actually close contradicted triples.** Widen `FUNCTIONAL_PREDICATES`, and have the audit set `valid_until` rather than only editing prose. | Small | 0 of 5,151 rows closed means temporal reasoning is decorative. |
| 6 | **Build a gold set (~50 hand-labelled messages) and measure extraction F1.** Then ratchet `EXTRACT_PROMPT` against it. | Largest | The paper's core method. Without it every other tuning decision is a guess. Do it last, but do it. |

Minor, since fixed: `memory_hook.py` hardcoded both the extraction endpoint and a specific model
alias. Harmless in practice — a local llama.cpp ignores the model field — but it is the same
config-drift class that broke the cron spend guard, and it shipped one install's model name to
everyone. Both are now `MEMORY_LLM_URL` / `MEMORY_LLM_MODEL` environment overrides.

---

## 7. Verdict

Measured against the paper's own staging, **we have built an excellent artifact plane and a
placeholder graph plane.** The filesystem side — wings, rooms, closets, playbooks, git history,
routing discipline, autonomous capture — is genuinely strong and in one respect (continuous
transcript capture with a resumable watermark) goes past what the paper describes.

The triple store is the weak half: written by two writers with incompatible quality contracts, 81%
degenerate, unqueried at recall time, without provenance, resolution, supersession or evaluation.

The paper's closing test is a good one to hold ourselves to:

> *Every important output can be traced to an objective, a plan, an artifact, a source, a graph path,
> an evaluator decision, and a bounded execution record.*

Today we can trace a memory to a git commit and a date. We cannot trace it to a source, a graph path,
or an evaluator decision. Items 1–3 above close most of that distance for maybe a day of work; item 6
is what would make the answer honestly *yes*.

---

## 8. Measured outcome (2026-07-29)

The fixes in `docs/plans/2026-07-29-memory-fixes-design.md` were implemented the same day.

### Graph plane

| Metric | Before | After |
|---|---|---|
| Triples | 5,154 | 967 |
| Degenerate (hall-as-predicate) | 4,187 (81%) | 0 |
| Provenance columns | none | `source_path`, `run_id` |
| Contradiction detection | inert (bulk writer bypassed it) | live for 29 functional predicates |
| Graph queried at recall time | never | 1-hop expansion, alias-aware |

`ingest_infrastructure.add_kg_triples()` now delegates to `memory_hook.KnowledgeGraph`, which
removed the junk source, enabled contradiction logging and added provenance in one edit.

A defect surfaced during retrieval testing: substring subject matching let the query token `use`
match the subject `User` and outrank `Qwopus LLM`. Fixed by intersecting tokenised word sets instead
of substrings, with a regression test.

### Evaluation plane — the number that did not exist before

Gold set: 50 transcript windows sampled by fixed message ids, 80 hand-labelled entries, 103 triples.

| Run | Entry F1 | Triple F1 | Triples predicted |
|---|---|---|---|
| Baseline | 0.345 | 0.035 | 303 (vs 99 gold) |
| Ratchet: `triples: 1-3` → `0-2` | 0.314 | 0.028 | 42 |

**The ratchet was reverted** — F1 did not improve, which was the pre-declared keep/revert rule.

The attempt was still informative. Removing the mandatory-triple rule cut production 7× and doubled
triple precision (0.023 → 0.048), but recall collapsed (0.074 → 0.020): the model swung from
inventing relations to emitting almost none.

**What this actually exposes:** triple-level F1 is bottlenecked by *predicate vocabulary*, not
volume. There are 183 distinct predicates across 967 triples — a near-open vocabulary — and the
matcher requires exact subject+predicate agreement. No amount of volume tuning fixes that. The next
lever is the paper's own prescription (§Appendix, Table V): a **closed edge-type vocabulary**
(`MENTIONS, SUPPORTS, CONTRADICTS, DERIVED_FROM, PRODUCED, …`) that both the extractor and the gold
set draw from. That is a larger change than a prompt edit and was not in this round's scope.

Entry-level F1 of 0.345 with recall 0.548 and precision 0.252 confirms the original diagnosis from a
different angle: the extractor finds roughly half of what matters and emits about twice as much as it
should. Precision is the problem, and it is now measurable.

### Security finding (not anticipated by the paper)

Labelling the gold set surfaced something the design had not anticipated: the transcript corpus
contained live API keys and passwords, pasted in during ordinary troubleshooting, and the extractor
had always been free to capture them. One had already reached `kg.db` and two closets as an ordinary
fact. Any memory system fed by real session transcripts will hit this.

Fixed forward with a prompt rule plus a `scrub()` guard in `_valid_entry()` that strips known key
formats and replaces the object of any credential-named predicate. Purged from all state databases
(including `sessions.system_prompt` and FTS shadow tables, then `VACUUM` to drop free-page residue),
41 session transcripts, both `MEMORY.md` files, shell history and a skill file.

The paper's write invariants say every claim needs a source. They do not say some claims must never
be written at all. For a memory system fed by live transcripts, that is a missing invariant:
**a credential value is never a durable fact.**
