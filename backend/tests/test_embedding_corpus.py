"""Structural validation of the committed synthetic bilingual quality corpus."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "data"


def _load(pattern: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(DATA_DIR.glob(pattern)):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(loaded, list)
        records.extend(loaded)
    return records


def test_corpus_has_required_size_categories_and_labels() -> None:
    documents = _load("documents_*.json")
    queries = _load("queries_*.json")

    assert len(documents) >= 60
    assert len(queries) >= 40
    doc_ids = [str(doc["id"]) for doc in documents]
    assert len(doc_ids) == len(set(doc_ids))
    assert {str(doc["lang"]) for doc in documents} == {"es", "en", "code"}
    assert all(str(doc["text"]).strip() for doc in documents)

    query_ids = [str(query["id"]) for query in queries]
    assert len(query_ids) == len(set(query_ids))
    assert {str(query["lang"]) for query in queries} == {"es", "en", "code"}
    for query in queries:
        assert str(query["text"]).strip()
        relevance: dict[str, int] = query["relevance"]
        assert relevance, f"{query['id']} has no relevance labels"
        assert set(relevance) <= set(doc_ids), f"{query['id']} references unknown doc"
        assert all(isinstance(v, int) and 1 <= v <= 2 for v in relevance.values())

    code_docs = [doc for doc in documents if doc["lang"] == "code"]
    assert len(code_docs) >= 15
    assert all("```" in str(doc["text"]) for doc in code_docs)
