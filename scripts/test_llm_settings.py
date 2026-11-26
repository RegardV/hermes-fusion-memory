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
    check_auto()
    print("ok")


def check_auto():
    """"auto" follows Hermes: its base_url, then the LOADED model, never just the first listed."""
    swap = {"http://h:9/running": {"running": [{"model": "big", "state": "ready"}]},
            "http://h:9/v1/models": {"data": [{"id": "small"}, {"id": "big"}]}}

    def fake(table):
        def get(url):
            if url not in table:
                raise OSError(url)
            return table[url]
        return get
    auto = m.LLM_DEFAULTS
    hermes = {"base_url": "http://h:9/v1/", "default": "cfg"}
    url = "http://h:9/v1/chat/completions"
    assert m.resolve_endpoint(auto, hermes, fake(swap)) == (url, "big")       # loaded wins
    assert m.resolve_endpoint(auto, hermes, fake({})) == (url, "cfg")         # then Hermes default
    plain = {"http://h:9/v1/models": swap["http://h:9/v1/models"]}
    assert m.resolve_endpoint(auto, {"base_url": "http://h:9/v1"}, fake(plain)) == (url, "small")
    assert m.resolve_endpoint(auto, {}, fake({}))[0] == m.FALLBACK_BASE_URL + "/chat/completions"
    pinned = {**auto, "url": "http://x/v1/chat/completions", "model": "mine"}
    assert m.resolve_endpoint(pinned, hermes, fake(swap)) == ("http://x/v1/chat/completions", "mine")
    with __import__("tempfile").TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.yaml"
        cfg.write_text("model:\n  default: q38\n  provider: custom\n  base_url: 'http://h:9/v1'\nother:\n  default: no\n")
        assert m.hermes_model_config(cfg) == {"default": "q38", "base_url": "http://h:9/v1"}
        assert m.hermes_model_config(Path(tmp) / "missing.yaml") == {}


if __name__ == "__main__":
    main()
