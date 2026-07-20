#!/usr/bin/env bash
# Stage 1 of the memory pipeline: headless Claude sweep of your machines ->
# Obsidian KB vault, then a deterministic git commit/push.
#
# Setup:
#   1. Create an Obsidian-style vault at ~/infrastructure (git-init it, add a
#      private remote). Give it Log/ Units/ Memory/ Estate/ Hosts/ folders and a
#      Home.md — the sync amends these in place.
#   2. Copy this file + SYNC-PROMPT.md into ~/infrastructure/.sync/ and edit the
#      Hosts section of SYNC-PROMPT.md for your estate.
#   3. Schedule it (system crontab), a little before the palace ingest, e.g.:
#        12 7 * * *  $HOME/infrastructure/.sync/run-sync.sh
#   Runs by hand too: ~/infrastructure/.sync/run-sync.sh
set -u
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"

VAULT="$HOME/infrastructure"
LOGDIR="$VAULT/.sync/logs"
STAMP="$(date +%Y-%m-%d_%H%M)"
LOG="$LOGDIR/sync-$STAMP.log"
LOCK="$VAULT/.sync/.lock"

mkdir -p "$LOGDIR"

# Don't overlap with a still-running sync
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "$(date -Is) lock held, skipping" >>"$LOG"
  exit 0
fi
trap 'rmdir "$LOCK"' EXIT

cd "$VAULT" || exit 1

{
  echo "=== KB sync $STAMP ==="
  claude -p "$(cat "$VAULT/.sync/SYNC-PROMPT.md")" \
    --allowedTools "Bash,Read,Glob,Grep,Edit,Write" \
    --max-turns 120
  echo "=== claude exit: $? ==="

  # Deterministic commit/push of whatever the run changed
  if [ -n "$(git status --porcelain)" ]; then
    git add -A
    git commit -m "kb sync: $STAMP (auto)"
    git push origin main 2>&1 || echo "push failed — will retry next run"
  else
    echo "no KB changes to commit"
  fi

  # Keep the newest 30 logs
  ls -t "$LOGDIR"/sync-*.log 2>/dev/null | tail -n +31 | xargs -r rm --
} >>"$LOG" 2>&1
