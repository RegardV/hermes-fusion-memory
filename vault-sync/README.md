# Optional: infrastructure vault ingest (the two-stage pipeline)

The core plugin (recall + capture + audit) needs none of this. This is the optional
power-user feature that gives the palace a **central memory core** fed from your
machines — the "sees the infrastructure vault" differentiator.

```
your machines ──[Stage 1: run-sync.sh + SYNC-PROMPT.md]──▶ Obsidian vault ──[Stage 2: ingest]──▶ palace
   (ssh sweep, agent-memory + git deltas)   (git-versioned core)     (git-delta, deduped, rule-2b)
```

Both stages are **delta-based and idempotent**: Stage 1 skips out with "NO CHANGES"
when nothing moved; Stage 2 consumes only the vault's new git commits and content-hash
dedupes, so nothing is ever imported twice.

## Stage 1 — machines → vault (`run-sync.sh`, `SYNC-PROMPT.md`)

A headless `claude -p` run that sshes your hosts, finds what changed since the last
`Log/` entry, amends the vault, and git-commits it.

1. Create a git-backed Obsidian vault at `~/infrastructure` with folders
   `Log/ Units/ Memory/ Estate/ Hosts/` and a `Home.md`.
2. Copy `run-sync.sh` + `SYNC-PROMPT.md` into `~/infrastructure/.sync/`.
3. **Edit the Hosts section of `SYNC-PROMPT.md`** for your machines.
4. Schedule it on the **system crontab** (not hermes cron), a bit before Stage 2:
   ```
   12 7 * * *  $HOME/infrastructure/.sync/run-sync.sh
   ```

## Stage 2 — vault → palace (`scripts/ingest_infrastructure.py`)

Consumes the vault's git deltas into the palace. Configure your vocabulary and schedule:

1. Edit `~/.hermes/scripts/ingest_entities.json` — add your `people` and `projects`
   (they own wings). Leave technologies in `topics` (they become rooms; rule 2b).
2. Point it at your vault if it isn't `~/infrastructure`: `export INFRA_VAULT=...`.
3. First run records a **baseline** (marks current vault content seen, imports nothing —
   the palace is assumed caught up). Run it once by hand: `python3 ~/.hermes/scripts/ingest_infrastructure.py`.
4. Schedule it on **hermes cron**, *after* Stage 1:
   ```
   hermes cron create --name daily-infrastructure-ingest \
     --script daily_infra_ingest.py --no-agent "30 7 * * *"
   ```

Test any time without writing: `ingest_infrastructure.py --since HEAD~5 --dry-run`.

## Why order matters

`03:00` audit → `07:12` Stage 1 (vault) → `07:30` Stage 2 (palace). Stage 2 must run
*after* Stage 1 so the palace gets the same morning's changes, and the audit runs
earlier so it isn't fighting fresh imports. Keep that ordering.
