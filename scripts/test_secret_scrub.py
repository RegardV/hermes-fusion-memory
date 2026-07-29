#!/usr/bin/env python3
"""Self-check: credentials never reach the palace. Run: python3 scripts/test_secret_scrub.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import memory_hook as m

# Built by concatenation on purpose: a literal token-shaped string here trips
# GitHub push protection — a synthetic Slack-style fixture was flagged as a real
# token and blocked a push. Assembling at runtime keeps the scrub regexes
# exercised without putting a scanner-matchable literal in the file.
# Never paste a real key here either — a near-copy of a live key is still a leak.
_BODY = "EXAMPLENOTAREALSECRETVALUE"
SECRETS = [p + _BODY for p in ("ak_", "sk-proj-", "ghp_", "xoxb-", "AIza", "xai-")]
SECRETS.append("0" * 32)  # bare-hex rule (Moodle/WordPress service tokens)


def main():
    for s in SECRETS:
        assert s not in m.scrub(f"the key is {s} ok"), s
    assert "hunter2secret" not in m.scrub("admin password = hunter2secret")
    assert "hunter2secret" not in m.scrub("API_KEY: hunter2secret")

    # The surrounding fact must survive — we redact values, not memories.
    out = m.scrub("cms admin password = hunter2secret on example.com")
    assert "example.com" in out and "cms" in out, out

    # A credential-named predicate means the object IS the secret.
    e = {"type": "facts", "summary": "site admin password is hunter2secret",
         "triples": [{"s": "cms-site", "p": "has_admin_password", "o": "hunter2secret"},
                     {"s": "cms-site", "p": "runs_on", "o": "host2"}]}
    assert m._valid_entry(e)
    assert "hunter2secret" not in e["summary"], e["summary"]
    assert e["triples"][0]["o"] == m.REDACTED, e["triples"][0]
    assert e["triples"][1]["o"] == "host2", "non-secret triple must be untouched"

    # Ordinary text must not be mangled.
    assert m.scrub("the app runs on host1 port 8890") == "the app runs on host1 port 8890"
    print("ok")


if __name__ == "__main__":
    main()
