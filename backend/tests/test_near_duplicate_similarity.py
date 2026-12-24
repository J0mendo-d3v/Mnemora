"""Pure S7 similarity and relation-suggestion rules."""

from __future__ import annotations

import pytest

from mnemora.curator.relations import (
    MIN_NORMALIZED_LENGTH,
    NEAR_DUPLICATE_THRESHOLD,
    is_near_duplicate,
    suggest_relation,
    trigram_similarity,
)


def test_reference_measures_are_reproduced() -> None:
    duplicate = trigram_similarity(
        "PostgreSQL 16 con pgvector",
        "PostgreSQL 16 con pgvector,",
    )
    timeout = trigram_similarity(
        "timeout de la conexión es de 2 segundos",
        "timeout de la conexión es de 10 segundos",
    )
    database = trigram_similarity(
        "la base de datos actual es PostgreSQL",
        "la base de datos actual es MySQL",
    )
    unrelated = [
        "PostgreSQL 16 con pgvector",
        "el timeout de la conexión es de 2 segundos",
        "las migraciones se ejecutan en una transacción",
        "el indexador de código extrae símbolos y aristas",
        "el paquete web usa Next.js y React",
        "las notas de sesión se guardan como evidencia breve",
        "el servidor escucha solo en la interfaz local",
        "la búsqueda léxica ordena resultados con BM25",
    ]

    assert duplicate == 1.0
    assert round(timeout or 0.0, 2) == 0.82
    assert round(database or 0.0, 2) == 0.66
    values = [
        trigram_similarity(first, second) or 0.0
        for index, first in enumerate(unrelated)
        for second in unrelated[index + 1 :]
    ]
    assert max(values) <= 0.49
    assert all(value < NEAR_DUPLICATE_THRESHOLD for value in values)


def test_normalization_ignores_accents_punctuation_case_and_whitespace() -> None:
    first = "  Configuración: PostgreSQL, puerto 5432!  "
    second = "configuracion postgresql puerto 5432"

    assert trigram_similarity(first, second) == 1.0


def test_short_and_repetitive_texts_are_discarded() -> None:
    assert trigram_similarity("ok", "ok") is None
    assert trigram_similarity("a" * (MIN_NORMALIZED_LENGTH - 1), "b" * 11) is None
    assert trigram_similarity("abcdefghijkl", "abcdefghijkl") is not None
    assert trigram_similarity("abcabcabcabc", "abcabcabcabc") is None
    assert trigram_similarity("abcdef" * 5, "abcdef" * 5) is None


def test_similarity_threshold_is_inclusive_at_055() -> None:
    assert NEAR_DUPLICATE_THRESHOLD == 0.55
    assert is_near_duplicate(
        "la base de datos es PostgreSQL",
        "la base de datos es MySQL",
    )
    assert not is_near_duplicate("base de datos PostgreSQL", "base de datos MySQL")
    assert not is_near_duplicate("ok", "ok")
    assert not is_near_duplicate(
        "PostgreSQL 16 con pgvector",
        "las migraciones se ejecutan en una transacción",
    )


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (
            "timeout de la conexión es de 2 segundos",
            "timeout de la conexión es de 10 segundos",
            "replaces",
        ),
        (
            "la base de datos actual es PostgreSQL",
            "la base de datos actual es MySQL",
            "replaces",
        ),
        (
            "usar mongodb en producción",
            "no usar mongodb en producción",
            "replaces",
        ),
        ("PostgreSQL 16 con pgvector", "PostgreSQL 16 con pgvector,", "same"),
        (
            "las migraciones se ejecutan en una transacción",
            "las migraciones se ejecutan en una transacción",
            "same",
        ),
    ],
)
def test_changes_only_in_numbers_names_or_negations_suggest_replaces(
    first: str,
    second: str,
    expected: str,
) -> None:
    assert suggest_relation(first, second) == expected
