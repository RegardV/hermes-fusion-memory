# Infrastructure KB sync — automated run  (TEMPLATE — edit the Hosts section)

You are running headless from cron. Your job: bring the Obsidian knowledge base at `~/infrastructure` up to date with the real state of your machines, exactly like the manual syncs recorded in its `Log/` folder. Work inline — do NOT spawn subagents. Do NOT run `git commit` or `git push` (the wrapper script does that after you finish).

## Hosts  (EDIT THIS LIST for your estate)

Replace with your own hosts. One is usually local; the rest are reached over ssh (8s timeout, skip gracefully with a note if unreachable). Example shape:

- **<host-local> (local)**: sweep `~/*/ ~/projects/*/ ~/Documents/*/` for git repos — last commit date + dirty count; flag anything changed since the cutoff. Also `find ~/.claude/projects -path '*memory*' -name '*.md' -newermt <cutoff>` for agent memory files.
- **<host-2> (`ssh <host-2>`)**: same repo + agent-memory sweep. Spot-check whatever matters on that box — running containers (`docker ps`), service states (`systemctl is-active <your-services>`), `crontab -l` — against its `Hosts/<host-2>.md` note.
- **<host-3> (`ssh <host-3>`)**: same. Spot-check its services against `Hosts/<host-3>.md`.

## Method

1. **Find the KB cutoff**: the most recent `Log/*.md` note's date. Everything you report is "changed since that date".
2. **Triage every host** listed above.
3. **Dig into each changed item**: `git log` since cutoff with commit bodies, changed memory-file sections, new/untracked files. Read enough to state facts with evidence (commit hash + date).
4. **Amend the KB** following its existing conventions:
   - Update the matching `Units/`, `Memory/`, `Estate/`, `Hosts/` notes in place; strike resolved risks with `~~...~~ → RESOLVED <date>`; bump each edited file's `updated:` frontmatter.
   - Write a new `Log/<today> Auto Sync.md` (frontmatter `tags: [log, reconcile, auto]`) — headline changes with evidence, a "verified unchanged" line, follow-ups (new + carried).
   - Add the log note to `Home.md`'s Log list and bump its `updated:`.
5. **Verify**: run a wikilink check (all `[[targets]]` resolve to existing note names); fix any you introduced.

## Rules

- **NEVER copy secret values** (tokens, passwords, API keys) into the KB — reference storage paths only.
- Report only contradictions and significant new facts; do not rewrite unchanged notes.
- If NOTHING changed since the cutoff, do not create a log note or edit anything — print "NO CHANGES since <cutoff>" and exit.
- If evidence is ambiguous, record the fact AND the uncertainty, flagged with ⚠.
- Keep total edits focused; this is a sync, not a rewrite.

At the end, print a short summary of what you found and which files you amended (or "NO CHANGES").
