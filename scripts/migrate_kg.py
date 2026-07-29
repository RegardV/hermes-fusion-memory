#!/usr/bin/env python3
"""One-shot kg.db migration: provenance columns, purge degenerate triples, alias table.

Idempotent — safe to re-run. Backs up kg.db once per day before touching it.
Usage:  python3 scripts/migrate_kg.py [--dry-run]
Self-check: python3 scripts/migrate_kg.py --self-test
"""
import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

HERMES = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
KG_DB = HERMES / "memory-palace" / "kg.db"

# Hall names that were written as predicates by ingest_infrastructure's raw INSERT.
# They are not relations; the text they truncate lives verbatim in the source closets.
JUNK_PREDICATES = ("events", "preferences", "discoveries", "facts", "advice")


def backup(db: Path) -> Path | None:
    """Copy db aside once per day. Never clobbers an existing backup."""
    dest = db.with_suffix(f".db.bak-{datetime.now():%Y-%m-%d}")
    if dest.exists():
        return None
    shutil.copy2(db, dest)
    return dest


def columns(conn, table: str) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def migrate(db: Path, dry_run: bool = False) -> dict:
    conn = sqlite3.connect(str(db))
    before = conn.execute("SELECT count(*) FROM triples").fetchone()[0]
    marks = ",".join("?" * len(JUNK_PREDICATES))
    doomed = conn.execute(
        f"SELECT count(*) FROM triples WHERE predicate IN ({marks})",
        JUNK_PREDICATES).fetchone()[0]

    added = []
    for col in ("source_path", "run_id"):
        if col not in columns(conn, "triples"):
            added.append(col)
            if not dry_run:
                conn.execute(f"ALTER TABLE triples ADD COLUMN {col} TEXT")

    if not dry_run:
        conn.execute(f"DELETE FROM triples WHERE predicate IN ({marks})",
                     JUNK_PREDICATES)
        conn.execute("CREATE TABLE IF NOT EXISTS entity_aliases "
                     "(alias TEXT PRIMARY KEY, canonical TEXT NOT NULL)")
        conn.commit()

    after = conn.execute("SELECT count(*) FROM triples").fetchone()[0]
    conn.close()
    return {"before": before, "purged": doomed, "after": after,
            "columns_added": added}


def main():
    dry = "--dry-run" in sys.argv
    if not KG_DB.exists():
        print(f"no kg.db at {KG_DB}, nothing to migrate")
        return
    if not dry:
        b = backup(KG_DB)
        print(f"backup -> {b}" if b else "backup for today already exists, kept")
    r = migrate(KG_DB, dry_run=dry)
    print(f"{'[dry-run] ' if dry else ''}triples {r['before']} -> {r['after']} "
          f"(purged {r['purged']}); columns added: {r['columns_added'] or 'none'}")


def self_test():
    """Migration is idempotent and only removes junk predicates."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        db = Path(d) / "kg.db"
        conn = sqlite3.connect(str(db))
        conn.execute("CREATE TABLE triples (id INTEGER PRIMARY KEY, subject TEXT,"
                     " predicate TEXT, object TEXT, valid_from TEXT, valid_until TEXT)")
        conn.executemany("INSERT INTO triples (subject,predicate,object) VALUES (?,?,?)",
                         [("a", "events", "junk"), ("b", "preferences", "junk"),
                          ("c", "runs_on", "keep"), ("d", "works_on", "keep")])
        conn.commit()
        conn.close()

        r1 = migrate(db)
        assert r1 == {"before": 4, "purged": 2, "after": 2,
                      "columns_added": ["source_path", "run_id"]}, r1
        r2 = migrate(db)  # idempotent
        assert r2["after"] == 2 and r2["columns_added"] == [], r2

        conn = sqlite3.connect(str(db))
        kept = {r[0] for r in conn.execute("SELECT predicate FROM triples")}
        assert kept == {"runs_on", "works_on"}, kept
        assert "entity_aliases" in {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()

        assert backup(db) and backup(db) is None, "backup must not clobber"
    print("self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        main()
