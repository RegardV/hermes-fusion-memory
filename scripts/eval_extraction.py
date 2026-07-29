#!/usr/bin/env python3
"""Measure memory extraction quality against a hand-labelled gold set.

This is the ratchet's metric: change EXTRACT_PROMPT, re-run, keep the change
only if F1 improves. Without it, prompt tuning is guesswork.

  python3 scripts/eval_extraction.py                # full run, appends history
  python3 scripts/eval_extraction.py --limit 5      # quick check
  python3 scripts/eval_extraction.py --self-test    # no LLM needed

Gold format (scripts/eval/gold.jsonl), one object per sampled window:
  {"ids": [...], "entries": [{"type": "...", "summary": "...",
                              "triples": [{"s":..,"p":..,"o":..}]}]}
An empty "entries" list is a valid label: it asserts the window holds nothing
durable, which is what the extractor should return most of the time.
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import memory_hook as mh

EVAL_DIR = Path(__file__).parent / "eval"
SAMPLE = EVAL_DIR / "sample.jsonl"
GOLD = EVAL_DIR / "gold.jsonl"
HISTORY = EVAL_DIR / "history.jsonl"

ENTRY_OVERLAP = 3  # significant words shared before two summaries are "the same fact"


def words(text: str) -> set:
    return set(re.findall(r"[a-z]{4,}", str(text).lower()))


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip().lower())


def entry_matches(pred: dict, gold: dict) -> bool:
    if pred.get("type") != gold.get("type"):
        return False
    return len(words(pred.get("summary")) & words(gold.get("summary"))) >= ENTRY_OVERLAP


def triple_matches(pred: dict, gold: dict) -> bool:
    """Subject and predicate must agree exactly; objects are compared loosely
    because a paraphrased value is still the same fact."""
    if norm(pred.get("s")) != norm(gold.get("s")):
        return False
    if norm(pred.get("p")) != norm(gold.get("p")):
        return False
    po, go = norm(pred.get("o")), norm(gold.get("o"))
    if po == go:
        return True
    pw, gw = words(po), words(go)
    return bool(gw) and len(pw & gw) / len(gw) >= 0.5


def greedy_pairs(preds: list, golds: list, matcher) -> int:
    """One-to-one greedy matching; returns true-positive count."""
    unused = list(golds)
    tp = 0
    for p in preds:
        for i, g in enumerate(unused):
            if matcher(p, g):
                tp += 1
                unused.pop(i)
                break
    return tp


def prf(tp: int, n_pred: int, n_gold: int) -> dict:
    precision = tp / n_pred if n_pred else (1.0 if not n_gold else 0.0)
    recall = tp / n_gold if n_gold else (1.0 if not n_pred else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3),
            "f1": round(f1, 3), "tp": tp, "predicted": n_pred, "gold": n_gold}


def evaluate(limit: int = 0, extract=mh.llm_extract) -> dict:
    samples = {tuple(json.loads(l)["ids"]): json.loads(l)["text"]
               for l in SAMPLE.open()}
    golds = [json.loads(l) for l in GOLD.open()]
    if limit:
        golds = golds[:limit]

    e_tp = e_pred = e_gold = 0
    t_tp = t_pred = t_gold = 0
    failures = []
    for g in golds:
        key = tuple(g["ids"])
        text = samples.get(key)
        if text is None:
            failures.append({"ids": g["ids"], "error": "no matching sample window"})
            continue
        preds = extract(text)
        if preds is None:  # LLM unreachable — do not score it as a miss
            failures.append({"ids": g["ids"], "error": "extractor unavailable"})
            continue

        ge = g.get("entries", [])
        e_tp += greedy_pairs(preds, ge, entry_matches)
        e_pred += len(preds)
        e_gold += len(ge)

        pt = [t for e in preds for t in (e.get("triples") or [])]
        gt = [t for e in ge for t in (e.get("triples") or [])]
        t_tp += greedy_pairs(pt, gt, triple_matches)
        t_pred += len(pt)
        t_gold += len(gt)

    return {
        "when": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "windows": len(golds) - len(failures),
        "prompt_sha": hashlib.sha256(mh.EXTRACT_PROMPT.encode()).hexdigest()[:12],
        "entry_level": prf(e_tp, e_pred, e_gold),
        "triple_level": prf(t_tp, t_pred, t_gold),
        "failures": failures,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-history", action="store_true")
    args = ap.parse_args()
    if not GOLD.exists():
        sys.exit(f"no gold set at {GOLD} — label it first")
    r = evaluate(limit=args.limit)
    print(json.dumps(r, indent=2))
    if not args.no_history and not args.limit:
        with HISTORY.open("a") as fh:
            fh.write(json.dumps(r) + "\n")
        print(f"\nappended to {HISTORY}")


def self_test():
    """Scoring logic only — no LLM, no gold set required."""
    assert entry_matches({"type": "facts", "summary": "app cache purge fails on host1"},
                         {"type": "facts", "summary": "purge of app cache fails"})
    assert not entry_matches({"type": "events", "summary": "app cache purge fails"},
                             {"type": "facts", "summary": "app cache purge fails"})
    assert triple_matches({"s": "SearchApi", "p": "runs_on", "o": "host1 port 8000"},
                          {"s": "searchapi", "p": "runs_on", "o": "host1 port 8000"})
    assert triple_matches({"s": "a", "p": "runs_on", "o": "the host1 machine"},
                          {"s": "a", "p": "runs_on", "o": "host1 host"})
    assert not triple_matches({"s": "a", "p": "runs_on", "o": "host1"},
                              {"s": "a", "p": "hosted_on", "o": "host1"})
    # Greedy matching must be one-to-one: two identical predictions cannot both
    # claim the same single gold entry.
    dup = [{"type": "facts", "summary": "app cache purge fails"}] * 2
    assert greedy_pairs(dup, dup[:1], entry_matches) == 1
    assert prf(0, 0, 0)["f1"] == 1.0, "empty-vs-empty is a perfect score"
    assert prf(0, 3, 0)["precision"] == 0.0, "false positives on an empty gold"
    assert prf(1, 2, 2)["f1"] == 0.5
    print("self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        main()
