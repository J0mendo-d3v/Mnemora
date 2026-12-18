"""Per-request composition of SQLite connections and memory services (S7)."""

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Request

from mnemora.curator.service import CuratorService
from mnemora.infra.sqlite.connection import connect
from mnemora.infra.sqlite.memory_retrieval import SqliteMemoryRetrievalRepository
from mnemora.infra.sqlite.memory_uow import SqliteMemoryUnitOfWork
from mnemora.ingestion.gateway import IngestionGateway
from mnemora.retrieval.service import RetrievalService


@dataclass(frozen=True)
class MemoryServices:
    """Memory services bound to one request-scoped SQLite connection."""

    gateway: IngestionGateway
    retrieval: RetrievalService


def get_memory_services(request: Request) -> Iterator[MemoryServices]:
    """Open one SQLite connection for the request and close it afterwards."""
    settings = request.app.state.settings
    connection = connect(
        settings.database_path,
        busy_timeout_ms=settings.sqlite_busy_timeout_ms,
        check_same_thread=False,
    )
    try:
        unit_of_work = SqliteMemoryUnitOfWork(connection)
        yield MemoryServices(
            gateway=IngestionGateway(CuratorService(unit_of_work)),
            retrieval=RetrievalService(SqliteMemoryRetrievalRepository(connection)),
        )
    finally:
        connection.close()
