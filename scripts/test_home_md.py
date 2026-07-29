#!/usr/bin/env python3
"""Self-check for HOME.md upkeep in memory_hook.py. Run: python3 scripts/test_home_md.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import memory_hook as m

TEMPLATE = """# Vault Knowledge Map

**Last updated:** 2026-01-01

---

## Wings

- **wing_stale/** — bogus

---

## Recent Activity

- Last ingest: 2026-01-01 00:00
- Last audit: 2026-01-01 — clean

---
"""


def main(tmp: Path):
    m.MEMO_DIR = tmp
    m.HOME_MD = tmp / "HOME.md"
    for w, rooms in (("wing_b", ["r2", "r1"]), ("wing_a", []), ("wing_c", ["r3"])):
        for r in rooms:
            (tmp / "wings" / w / "rooms" / r).mkdir(parents=True)
        (tmp / "wings" / w).mkdir(parents=True, exist_ok=True)

    out = m._refresh_wings_section(TEMPLATE)
    assert "wing_stale" not in out, "stale wing survived"
    assert "- **wing_a/**\n- **wing_b/** — r1, r2\n- **wing_c/** — r3" in out, out
    assert "Last audit: 2026-01-01 — clean" in out, "audit line clobbered"
    assert out.count("---") == TEMPLATE.count("---"), "separator count changed"
    assert m._refresh_wings_section(out) == out, "not idempotent"

    # run_hook must never overwrite an existing HOME.md
    m.HOME_MD.write_text(out)
    m.update_home_md([])
    assert "Last audit: 2026-01-01 — clean" in m.HOME_MD.read_text()
    assert "wing_stale" not in m.HOME_MD.read_text()
    print("ok")


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        main(Path(d))
