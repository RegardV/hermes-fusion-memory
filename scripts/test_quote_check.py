#!/usr/bin/env python3
"""Self-check: a captured fact's quote must appear verbatim in the chat it came from.
Run: python3 scripts/test_quote_check.py"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import memory_hook as m

CHAT = "USER: we moved the  Moodle tunnel to\nport 8889 today\nASSISTANT: noted"


def main():
    assert m.quote_in_source("moved the moodle tunnel to port 8889", CHAT)   # case + whitespace
    assert m.quote_in_source('"port 8889 today"', CHAT)                      # wrapping quotes
    assert not m.quote_in_source("moved the tunnel to port 9999", CHAT)      # invented claim
    assert not m.quote_in_source("", CHAT) and not m.quote_in_source("8889", CHAT)  # empty / too short

    with tempfile.TemporaryDirectory() as tmp:
        mem = m.Memory(topic="t", hall="facts", wing="w", room="t", summary="s", verbatim="",
                       quote="port 8889 today", quote_ok=False)
        text = m.write_closet(mem, Path(tmp)).read_text()
        assert 'QUOTE: "port 8889 today"' in text and "QUOTE_CHECK: not found in source" in text
        mem.quote_ok = True
        assert "QUOTE_CHECK" not in m.write_closet(mem, Path(tmp)).read_text()
    print("ok")


if __name__ == "__main__":
    main()
