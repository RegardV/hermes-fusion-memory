# Design: Fusion Memory graph-engineering fixes

**Date:** 2026-07-29
**Basis:** `../graph-engineering-comparison.md` (comparative report vs the Graph Engineering paper)
**Approach:** B — two tracks converging at eval
**Status:** approved

## Problem

Measured on 2026-07-29, the palace has a strong artifact plane and a placeholder graph plane:

- **81.3% of the graph is degenerate.** 4,187 of 5,151 triples use a hall name (`events`, `preferences`,
  `discoveries`, `facts`, `advice`) as the predicate, with a 100-char summary prefix as the object.
  Source: `ingest_infrastructure.py:207-212`, which raw-`INSERT`s `(project, hall, summary[:100])`.
- **The graph is never read.** `recall_hook.py:95-141` searches closets and playbooks only. `kg.db` is
  not queried anywhere in the live recall path.
- **No provenance.** Neither closets nor triples record where a claim came from.
- **Contradiction tracking is inert.** `contradictions.md` does not exist; `valid_until` is NULL on all
  5,151 rows. The bulk writer bypasses `KnowledgeGraph.add_triple()`, so the check never fires.
- **No evaluation.** Extraction quality has never been measured, so `EXTRACT_PROMPT` is tuned by
  judgement.

## Goals

1. Every triple is a real relation with a source.
2. Recall retrieves connected state, not just similar documents.
3. Extraction quality is a number that can be improved on purpose.

Non-goal: rewriting the wing/room/closet filesystem model. It works and is the strong half.

## Track 1 — graph write correctness

### 1.1 Schema

Add two nullable columns to `triples`: `source_path TEXT`, `run_id TEXT`. `ALTER TABLE ADD COLUMN` is
non-destructive and needs no table rebuild. Back up `kg.db` to a dated copy first — it is gitignored,
so the palace git repo does not cover it.

### 1.2 Purge

```sql
DELETE FROM triples WHERE predicate IN ('events','preferences','discoveries','facts','advice');
```

Expected: 5,151 → 964 rows. Nothing is lost — the content these rows truncate already exists verbatim
in the closets and drawers they were derived from.

`did` (406) and `works_on` (301) are retained. `works_on` is mechanically minted from a person×project
cross product but is a genuine relation.

### 1.3 Writer fix

`ingest_infrastructure.add_kg_triples()` currently owns a private raw-`INSERT` path. Replace it with
`KnowledgeGraph` imported from `memory_hook`, and stop emitting `(project, hall, summary[:100])`
entirely. Keep `(person, works_on, project)`.

This single edit closes three findings at once: it removes the junk source, it routes the bulk writer
through the contradiction check, and it gives that writer provenance.

### 1.4 Provenance

`KnowledgeGraph.add_triple()` takes `source_path` and `run_id`. `memory_hook` passes
`session:<max_msg_id>`; `ingest_infrastructure` passes the vault file path. `write_closet()` gains a
`SOURCE:` line.

Satisfies the paper's write invariants 1 and 2 (every claim has a source; every artifact has an
authoring run).

### 1.5 Contradictions

Enabled as a side effect of 1.3. `FUNCTIONAL_PREDICATES` is widened to cover predicates observed to be
functional in the surviving 964 rows. Closing a contradicted triple sets `valid_until` rather than
deleting, so superseded objects stay addressable (invariant 4).

### 1.6 Aliases

New table `entity_aliases(alias TEXT PRIMARY KEY, canonical TEXT)`, applied at **read** time only.
Subjects are never rewritten.

Rationale: the paper's §IX.G warns a false merge contaminates every downstream traversal. Read-time
aliasing makes a bad merge a single row delete instead of a graph rebuild — additive and reversible,
as §IV.D requires. This is why the 192 existing subjects are left untouched.

## Track 2 — retrieval

`recall_hook.recall()` gains a third source, after the existing lexical ∪ vector union:

1. Resolve query tokens against `triples.subject`, case-insensitively and through `entity_aliases`.
2. Pull 1-hop open edges (`valid_until IS NULL`).
3. Emit `[graph] s -[p]-> o` lines.

Budget: ~400 chars / max 5 edges, inside the existing `MAX_CONTEXT` of 1,800. Degrades silently when
`kg.db` is missing or unreadable — the same contract the vector path already honours.

This is the change that makes recall graph-grounded rather than similarity-only.

## Track 3 — evaluation

`scripts/eval_extraction.py` + `scripts/eval/gold.jsonl`.

- 50 message windows sampled from `state.db` by **fixed message ids**, so every run is comparable.
- Gold labels: expected entries (`type`, `topic`, `project`, `triples`) hand-labelled by Claude, with
  genuinely uncertain cases escalated to the user for a ruling.
- Reports precision, recall and F1 at two levels: entry-level and triple-level.
- Labeller is a different model from the local extractor under test, avoiding the
  same-model-writes-and-grades trap.

Then the ratchet (the paper's §VII.A "graph autoresearch"): propose one `EXTRACT_PROMPT` change,
re-measure, keep if F1 improves, else revert.

Ordering note: items 1.1–1.6 and Track 2 do not touch `EXTRACT_PROMPT`, so the baseline stays valid
whenever it is taken. Eval-first ordering would buy nothing and delay the visible fixes.

## Safety

**Cron must be paused for the schema change and purge.** `memory-hook` fires hourly and
`daily-infrastructure-ingest` at 07:30. The `fcntl` lock in `run_hook()` guards capture-against-capture,
not capture-against-migration; a tick landing mid-migration would write rows under the old assumptions.
Pause both jobs before 1.1, resume after 1.3.

**Rollback:** dated `kg.db` backup, the palace git repo, and the plugin git repo for script changes.

**Testing:** every change leaves one runnable assert-based check, matching the existing `--self-test`
convention (`recall_hook.py --self-test`, `embed_index.py --self-test`, `audit_prep.py --self-test`,
`test_home_md.py`). No new frameworks.

## Scripts touched

| File | Change |
|---|---|
| `scripts/memory_hook.py` | `add_triple()` provenance params; `write_closet()` SOURCE line; widen `FUNCTIONAL_PREDICATES` |
| `scripts/ingest_infrastructure.py` | delete private `add_kg_triples`, use `KnowledgeGraph`; stop hall-as-predicate |
| `scripts/recall_hook.py` | 1-hop graph expansion |
| `scripts/eval_extraction.py` | new |
| `scripts/eval/gold.jsonl` | new |
| `scripts/migrate_kg.py` | new, one-shot: backup, add columns, purge, create alias table |

All script changes mirror into `plugins/fusion-memory/scripts/` (the two copies are kept byte-identical).
