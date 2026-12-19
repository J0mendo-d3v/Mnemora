"""Focus symbol and path wiring tests for the code channel (S2, S4; D3)."""

from __future__ import annotations

import pytest

from code_corpus_support import materialize_project
from code_index_support import FixedClock, build_services, register_project
from context_engine_support import TENANT, open_database, settings_for
from mnemora.code_intel.kinds import Language
from mnemora.context_engine import ContextItemKind, ContextRequest, ContextValidationError
from mnemora.context_engine.validation import validate_context_request
from mnemora.infra.sqlite.context_channels import build_context_engine


@pytest.fixture
def indexed(tmp_path):
    """Index the python fixture corpus and build the context service."""
    corpus_root = materialize_project("python_project", tmp_path / "corpus")
    path = tmp_path / "focus.db"
    connection = open_database(path)
    project = register_project(
        corpus_root, project_id="python_project", languages=(Language.PYTHON,)
    )
    indexer, _ = build_services(connection, clock=FixedClock())
    indexer.index(project)
    service = build_context_engine(connection, settings_for(path))
    try:
        yield connection, service
    finally:
        connection.close()


def _request(**overrides: object) -> ContextRequest:
    data: dict[str, object] = {
        "tenant_id": TENANT,
        "project_id": "python_project",
        "query": "notify",
        "channels": {"lexical": False, "semantic": False, "code": True},
    }
    data.update(overrides)
    return ContextRequest(**data)  # type: ignore[arg-type]


def _symbols(result):  # type: ignore[no-untyped-def]
    return result.package.items_by_section.get(ContextItemKind.CODE_SYMBOL, ())


def test_focus_symbol_boosts_matching_candidate(indexed) -> None:
    _, service = indexed
    result = service.build_detailed(_request(focus_symbols=("app.services.FileNotifier.notify",)))
    symbols = _symbols(result)
    names = [item.text.split(" (", 1)[0] for item in symbols]
    assert names[0] == "app.services.FileNotifier.notify"
    assert "app.services.ConsoleNotifier.notify" in names
    again = service.build_detailed(_request(focus_symbols=("app.services.FileNotifier.notify",)))
    assert again.package == result.package


def test_focus_symbol_accepts_symbol_id(indexed) -> None:
    connection, service = indexed
    row = connection.execute(
        "SELECT id FROM code_symbols WHERE qualified_name = ?",
        ("app.services.FileNotifier.notify",),
    ).fetchone()
    assert row is not None
    result = service.build_detailed(_request(focus_symbols=(str(row["id"]),)))
    names = [item.text.split(" (", 1)[0] for item in _symbols(result)]
    assert names[0] == "app.services.FileNotifier.notify"


def test_focus_symbol_surfaces_even_when_query_does_not_match(indexed) -> None:
    _, service = indexed
    result = service.build_detailed(
        _request(query="nomatchterm", focus_symbols=("app.models.User",))
    )
    names = [item.text.split(" (", 1)[0] for item in _symbols(result)]
    assert names == ["app.models.User"]


def test_absent_focus_symbol_keeps_query_results(indexed) -> None:
    _, service = indexed
    result = service.build_detailed(_request(query="User", focus_symbols=("no.such.Symbol",)))
    names = [item.text.split(" (", 1)[0] for item in _symbols(result)]
    assert "app.models.User" in names


def test_ambiguous_focus_symbol_is_deterministic(indexed) -> None:
    _, service = indexed
    result = service.build_detailed(_request(query="notify", focus_symbols=("notify",)))
    names = [item.text.split(" (", 1)[0] for item in _symbols(result)]
    assert names[:2] == [
        "app.services.ConsoleNotifier.notify",
        "app.services.FileNotifier.notify",
    ]
    again = service.build_detailed(_request(query="notify", focus_symbols=("notify",)))
    assert again.package == result.package


def test_focus_path_prefix_restricts_code_candidates(indexed) -> None:
    _, service = indexed
    result = service.build_detailed(_request(query="User", focus_paths=("app/models.py",)))
    symbols = _symbols(result)
    assert symbols
    assert {item.provenance.path for item in symbols} == {"app/models.py"}
    names = [item.text.split(" (", 1)[0] for item in symbols]
    assert "app.models.User" in names
    assert "app.services.UserService" not in names


def test_focus_path_prefix_selects_only_matching_prefix(indexed) -> None:
    _, service = indexed
    result = service.build_detailed(_request(query="User", focus_paths=("scripts",)))
    symbols = _symbols(result)
    assert [item.provenance.path for item in symbols] == ["scripts/migrate.py"]
    names = [item.text.split(" (", 1)[0] for item in symbols]
    assert names == ["scripts.migrate.run_migration"]


@pytest.mark.parametrize(
    "path",
    [
        "../escape.py",
        "/abs/path.py",
        "app/./models.py",
        "app//models.py",
        "app/../models.py",
        "app/",
    ],
)
def test_invalid_focus_paths_raise_typed_validation_error(path: str) -> None:
    with pytest.raises(ContextValidationError, match="focus_paths"):
        validate_context_request(
            {
                "tenant_id": TENANT,
                "project_id": "python_project",
                "query": "User",
                "focus_paths": [path],
            }
        )


def test_blank_and_oversized_focus_symbols_are_rejected() -> None:
    for focus_symbols in (["  "], ["x" * 513], ["x" * 512] * 21):
        with pytest.raises(ContextValidationError, match="focus_symbols"):
            validate_context_request(
                {
                    "tenant_id": TENANT,
                    "project_id": "python_project",
                    "query": "User",
                    "focus_symbols": focus_symbols,
                }
            )
