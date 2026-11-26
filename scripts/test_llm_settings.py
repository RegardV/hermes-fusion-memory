#!/usr/bin/env python3
"""Self-check: the capture LLM settings resolve env > memory_llm.json > default.
Run: python3 scripts/test_llm_settings.py"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import memory_hook as m


def main():
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "memory_llm.json"
        assert m.llm_settings(f, {}) == m.LLM_DEFAULTS
        f.write_text('{"url": "http://localhost:7999/v1/chat/completions", "model": "m1",'
                     ' "extra": {"chat_template_kwargs": {"enable_thinking": false}}}')
        s = m.llm_settings(f, {})
        assert (s["url"], s["model"], s["max_tokens"]) == (
            "http://localhost:7999/v1/chat/completions", "m1", m.LLM_DEFAULTS["max_tokens"])
        assert s["extra"] == {"chat_template_kwargs": {"enable_thinking": False}}
        assert m.llm_settings(f, {"MEMORY_LLM_URL": "http://env/v1"})["url"] == "http://env/v1"
        f.write_text("{not json")
        assert m.llm_settings(f, {}) == m.LLM_DEFAULTS  # reported on stderr, not fatal
    print("ok")


if __name__ == "__main__":
    main()
