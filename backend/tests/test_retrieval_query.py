"""Tests for memory and code FTS query sanitization (S11, D7)."""

from __future__ import annotations

from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.migrations import apply_migrations
from mnemora.retrieval.query import build_memory_query, sanitize_query, sanitize_query_any


def test_memory_query_uses_or_between_quoted_terms() -> None:
    assert sanitize_query_any("wal mode") == '"wal" OR "mode"'
    assert build_memory_query("wal mode").match == '"wal" OR "mode"'


def test_memory_query_drops_spanish_and_english_stop_words() -> None:
    assert sanitize_query_any("the wal and the mode") == '"wal" OR "mode"'
    assert sanitize_query_any("la base de datos y el respaldo") == (
        '"base" OR "datos" OR "respaldo"'
    )
    assert sanitize_query_any("how does the cache work") == '"cache" OR "work"'


def test_memory_query_keeps_original_tokens_when_all_are_stop_words() -> None:
    assert sanitize_query_any("de la que") == '"de" OR "la" OR "que"'
    assert sanitize_query_any("the and of") == '"the" OR "and" OR "of"'


def test_memory_query_quotes_only_alphanumeric_tokens_for_hostile_input() -> None:
    for raw in (
        '"wal" (mode) * OR NEAR( AND -- ;',
        "wal\x00 mode",
    ):
        match = sanitize_query_any(raw)
        assert match
        for token in match.split(" OR "):
            assert token.startswith('"') and token.endswith('"')
            assert token.strip('"').isalnum()
    for raw in ('""', "***", "   ...   "):
        assert sanitize_query_any(raw) == ""


def test_symbol_query_keeps_and_and_does_not_drop_stop_words() -> None:
    assert sanitize_query("parser alpha") == '"parser" "alpha"'
    assert sanitize_query("the parser") == '"the" "parser"'


def test_long_question_keeps_most_informative_tokens_before_cutting() -> None:
    longer = " ".join(f"term{index:03d}" for index in range(80)) + " extraordinary"
    match = sanitize_query_any(longer)
    assert len(match) <= 256
    assert match.startswith('"extraordinary"')

    rarer = " ".join(["dato"] * 40) + " raro"
    rare_match = sanitize_query_any(rarer)
    assert len(rare_match) <= 256
    assert rare_match.startswith('"raro"')
    assert rare_match.count('"dato"') == 1


def test_long_question_removes_stop_words_before_cutting() -> None:
    long_question = ("de la " * 70) + "paneles fotovoltaicos generan electricidad"
    match = sanitize_query_any(long_question)
    assert '"paneles"' in match
    assert '"fotovoltaicos"' in match
    assert '"electricidad"' in match
    assert '"de"' not in match and '"la"' not in match


def test_memory_query_never_raises_on_arbitrary_text_in_fts5(tmp_path) -> None:
    connection = connect(tmp_path / "query.db", busy_timeout_ms=1000)
    apply_migrations(connection)
    try:
        connection.execute(
            "INSERT INTO memory_fts (memory_id, tenant_id, project_id, state, content) "
            "VALUES ('m1', 't1', 'p1', 'ACTIVE', 'configuración de la red con paneles')"
        )
        for raw in (
            "¿Cómo funciona la configuración de la red?",
            'configuración" AND ( OR * NEAR( --',
            "\x00\x01 de la configuración!!!",
        ):
            match = build_memory_query(raw).match
            rows = connection.execute(
                "SELECT memory_id FROM memory_fts WHERE memory_fts MATCH ?", (match,)
            ).fetchall()
            assert rows, raw
    finally:
        connection.close()
