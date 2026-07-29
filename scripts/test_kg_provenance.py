#!/usr/bin/env python3
"""Self-check for KG provenance + contradiction detection.
Run: python3 scripts/test_kg_provenance.py
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import memory_hook as m


def main(tmp: Path):
    db = tmp / "kg.db"
    log = tmp / "contradictions.md"
    kg = m.KnowledgeGraph(db)

    # A fresh graph must be created with the provenance columns, not just
    # migrated into them — the plugin bootstraps brand-new palaces.
    cols = {r[1] for r in sqlite3.connect(str(db)).execute("PRAGMA table_info(triples)")}
    assert {"source_path", "run_id"} <= cols, cols

    kg.add_triple("searchapi", "runs_on", "host1:8000",
                  source_path="session:1-9", run_id="run_a",
                  contradictions_log=log)
    row = sqlite3.connect(str(db)).execute(
        "SELECT source_path, run_id FROM triples").fetchone()
    assert row == ("session:1-9", "run_a"), row

    # runs_on is functional: a second value for the same subject is a
    # contradiction and must be logged, not silently accepted.
    kg.add_triple("searchapi", "runs_on", "host1:8001", contradictions_log=log)
    assert log.exists() and "unresolved" in log.read_text(), "contradiction not logged"

    # ...but a non-functional predicate is multi-valued and must NOT log.
    before = log.read_text()
    kg.add_triple("alice", "works_on", "project-a", contradictions_log=log)
    kg.add_triple("alice", "works_on", "project-b", contradictions_log=log)
    assert log.read_text() == before, "multi-valued predicate wrongly flagged"

    # Both contradicting rows stay addressable until an audit closes one.
    open_rows = sqlite3.connect(str(db)).execute(
        "SELECT count(*) FROM triples WHERE subject='searchapi' "
        "AND valid_until IS NULL").fetchone()[0]
    assert open_rows == 2, open_rows
    print("ok")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        main(Path(d))
