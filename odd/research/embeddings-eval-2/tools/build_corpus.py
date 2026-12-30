#!/usr/bin/env python3
"""Build the round-2 corpus: derived memories + written memories.

Writes data/memories.jsonl and data/hard-groups.json. Deterministic: the same
inputs produce the same file and the same ids.

Usage: python3 tools/build_corpus.py   (from odd/research/embeddings-eval-2)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from corpus_written_1 import PART1
from corpus_written_2 import PART2

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))


def main():
    derived = [json.loads(l) for l in open(os.path.join(BASE, "memories-derived.jsonl"), encoding="utf-8") if l.strip()]
    written = []
    groups = {}
    n = 0
    for hard_group, lang, mtype, cue, content in PART1 + PART2:
        n += 1
        mid = "w-%03d" % n
        written.append(
            {
                "id": mid,
                "retrieval_cue": " ".join(cue.split()),
                "content": " ".join(content.split()),
                "language": lang,
                "memory_type": mtype,
                "provenance": "written",
            }
        )
        groups.setdefault(hard_group, []).append(mid)

    allm = derived + written
    ids = [m["id"] for m in allm]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate memory id")
    out = os.path.join(BASE, "memories.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for m in allm:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    with open(os.path.join(BASE, "hard-groups.json"), "w", encoding="utf-8") as f:
        json.dump(groups, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    from collections import Counter
    print("memories.jsonl: %d memories (derived=%d, written=%d), duplicate ids=0" % (len(allm), len(derived), len(written)))
    print("language:", dict(Counter(m["language"] for m in allm)))
    print("memory_type:", dict(Counter(m["memory_type"] for m in allm)))
    print("hard groups:", len(groups), "sizes:", dict(Counter(len(v) for v in groups.values())))


if __name__ == "__main__":
    main()
