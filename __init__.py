"""fusion-memory — Fusion Brain + MemPalace hybrid memory as a Hermes plugin.

On load: bootstraps the palace/playbooks skeleton and warns if the capture
cron jobs are missing. Registers:
  - pre_llm_call hook  → inject relevant closets + best playbook into the turn
  - memory_search tool → on-demand palace/playbook search mid-task
  - /palace command    → status | search <query>

The search/recall logic lives in ~/.hermes/scripts/recall_hook.py (single
source of truth, shared with the cron pipeline's sibling scripts).
"""

import importlib.util
import json
import logging
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

HERMES_HOME = Path.home() / ".hermes"
SCRIPTS = HERMES_HOME / "scripts"
MEMO_DIR = HERMES_HOME / "memory-palace"
PLAYBOOKS = HERMES_HOME / "playbooks"
CRON_JOBS = HERMES_HOME / "cron" / "jobs.json"
# The two generic capture/maintenance jobs every install needs. The Obsidian
# infrastructure vault ingest (daily-infrastructure-ingest) is an optional,
# user-specific add-on — not expected by default, so a fresh install without a
# vault doesn't get a spurious "missing job" warning.
EXPECTED_JOBS = {"memory-hook", "palace-audit"}

MIN_MSG_LEN = 20


def _load_script(modname: str, filename: str):
    spec = importlib.util.spec_from_file_location(modname, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bootstrap():
    """Create the palace + playbooks skeleton if missing; warn on gaps."""
    mh = _load_script("fusion_memory_hook", "memory_hook.py")
    if not (MEMO_DIR / "HOME.md").exists():
        mh._init_home_md()
    mh.init_resolver_md()  # no-op if RESOLVER.md exists

    PLAYBOOKS.mkdir(exist_ok=True)
    readme = PLAYBOOKS / "README.md"
    if not readme.exists():
        readme.write_text(
            "# Playbooks\n\nOne file per repeatable procedure. Filename is the "
            "search key. Amend in place as you learn; update **Last verified** "
            "on each successful run.\n\n## Template\n\n```markdown\n"
            "# <Task name>\n\n**Last verified:** YYYY-MM-DD\n\n## Goal\n"
            "One sentence.\n\n## Steps\n1. ...\n\n## Gotchas\n- ...\n```\n"
        )

    try:
        jobs = {j.get("name") for j in
                json.loads(CRON_JOBS.read_text()).get("jobs", [])}
        missing = EXPECTED_JOBS - jobs
        if missing:
            logger.warning(
                "fusion-memory: capture cron jobs missing: %s — recall works "
                "but nothing new is being captured. Ask Hermes to add them "
                "(scripts live in ~/.hermes/scripts/).", ", ".join(missing))
    except (OSError, json.JSONDecodeError):
        logger.warning("fusion-memory: could not read %s", CRON_JOBS)


def register(ctx):
    _bootstrap()
    rh = _load_script("fusion_recall", "recall_hook.py")

    # --- Hook: recall before every turn -------------------------------
    def on_pre_llm(user_message: str = "", **kwargs):
        if not isinstance(user_message, str) or len(user_message) < MIN_MSG_LEN:
            return None
        try:
            context = rh.recall(user_message)
        except Exception:
            logger.exception("fusion-memory: recall failed")
            return None
        return {"context": context} if context else None

    ctx.register_hook("pre_llm_call", on_pre_llm)

    # --- Hook: capture on session end (real-time, cron is the backstop) ---
    # Serialization against cron/manual runs happens via the in-script fcntl
    # lock in run_hook() (memory_hook.py) — do not wrap with flock here too,
    # two independent lock acquisitions on the same path deadlock each other.
    def on_session_end(**kwargs):
        try:
            subprocess.Popen(
                ["python3", str(SCRIPTS / "memory_hook.py")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
        except OSError:
            logger.exception("fusion-memory: session-end capture spawn failed")

    ctx.register_hook("on_session_end", on_session_end)

    # --- Tool: memory_search -------------------------------------------
    def _search(query: str, limit: int = 5) -> list:
        toks = rh.tokens(query)
        threshold = min(3, len(toks)) or 1  # short queries can't score 3
        hits = []
        for root in (MEMO_DIR / "wings", PLAYBOOKS):
            for p in root.rglob("*.md"):
                if p.name == "README.md":
                    continue
                score, snippet = rh.score_file(p, toks)
                if score >= threshold:
                    hits.append({"score": score, "path": str(p),
                                 "snippet": snippet})
        return sorted(hits, key=lambda h: -h["score"])[:limit]

    def handle_search(params, **kwargs):
        del kwargs
        query = (params.get("query") or "").strip()
        if not query:
            return json.dumps({"success": False, "error": "query is required"})
        return json.dumps({"success": True, "hits": _search(
            query, int(params.get("limit", 5)))})

    ctx.register_tool(
        name="memory_search",
        toolset="memory",
        schema={
            "name": "memory_search",
            "description": "Search the memory palace (past decisions, facts, "
                           "project knowledge) and playbooks (step-by-step "
                           "procedures). Returns scored file paths + snippets; "
                           "read the file for full detail.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string",
                              "description": "Topic or task to search for"},
                    "limit": {"type": "integer",
                              "description": "Max results (default 5)"},
                },
                "required": ["query"],
            },
        },
        handler=handle_search,
        description="Search memory palace + playbooks.",
    )

    # --- Slash command: /memory ----------------------------------------
    def handle_command(raw_args: str = "") -> str:
        args = (raw_args or "").strip()
        if args.startswith("search"):
            query = args[len("search"):].strip()
            if not query:
                return "Usage: /palace search <query>"
            hits = _search(query)
            if not hits:
                return f"No memory found for: {query}"
            return "\n".join(f"[{h['score']}] {h['path']}\n    {h['snippet']}"
                             for h in hits)
        # default: status
        closets = sum(1 for _ in MEMO_DIR.rglob("closets/*.md"))
        drawers = sum(1 for _ in MEMO_DIR.rglob("drawers/*.md"))
        wings = sum(1 for p in (MEMO_DIR / "wings").iterdir() if p.is_dir()) \
            if (MEMO_DIR / "wings").exists() else 0
        playbooks = sum(1 for p in PLAYBOOKS.glob("*.md")
                        if p.name != "README.md")
        return (f"Memory palace: {wings} wings, {closets} closets, "
                f"{drawers} drawers. Playbooks: {playbooks}.\n"
                f"Usage: /palace [search <query>]")

    ctx.register_command(
        name="palace",
        handler=handle_command,
        description="Memory palace status or search",
        args_hint="[search <query>]",
    )

    logger.info("fusion-memory plugin registered (palace: %s)", MEMO_DIR)
