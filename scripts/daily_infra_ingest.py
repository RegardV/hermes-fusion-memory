#!/usr/bin/env python3
"""Cron wrapper for the vault delta ingest (Stage 2). Runs after the vault sync.

Kept separate from ingest_infrastructure.py so the hermes cron has a stable
no-agent entrypoint; all logic lives in the sibling script.
"""
import subprocess
import sys
from pathlib import Path

script = Path(__file__).resolve().with_name("ingest_infrastructure.py")
res = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
print(res.stdout)
if res.returncode != 0:
    print(res.stderr, file=sys.stderr)
    sys.exit(res.returncode)
