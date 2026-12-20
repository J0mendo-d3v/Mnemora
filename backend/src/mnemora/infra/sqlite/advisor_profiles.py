"""SQLite repository for per-project advisor PIP profiles (S9; D6)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import ClassVar

from pydantic import ValidationError

from mnemora.advisor.models import advisor_validation_error
from mnemora.config.pip import ProjectProfile
from mnemora.infra.sqlite.advisor_verdicts import canonical_utc_text
from mnemora.infra.sqlite.repository import Repository

_CONFIG_EXCLUDE = {"tenant_id", "project_id", "profile_version"}


def _config_json(profile: ProjectProfile) -> str:
    payload = profile.model_dump(mode="json", exclude=_CONFIG_EXCLUDE)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class SqliteAdvisorProfileRepository(Repository):
    """Persists one PIP per tenant/project, incrementing profile_version on update."""

    tables: ClassVar[tuple[str, ...]] = ("advisor_project_profiles",)

    def get(self, tenant_id: str, project_id: str) -> ProjectProfile | None:
        row = self.connection.execute(
            """
            SELECT profile_version, config
            FROM advisor_project_profiles
            WHERE tenant_id = ? AND project_id = ?
            """,
            (tenant_id, project_id),
        ).fetchone()
        if row is None:
            return None
        raw_config = json.loads(str(row["config"]))
        assert isinstance(raw_config, dict)
        payload: dict[str, object] = {str(key): value for key, value in raw_config.items()}
        payload["tenant_id"] = tenant_id
        payload["project_id"] = project_id
        payload["profile_version"] = int(row["profile_version"])
        try:
            return ProjectProfile.model_validate(payload)
        except ValidationError as exc:
            raise advisor_validation_error(exc, model="ProjectProfile") from exc

    def upsert(self, profile: ProjectProfile) -> ProjectProfile:
        with self.savepoint("advisor_profile_upsert"):
            row = self.connection.execute(
                """
                SELECT profile_version
                FROM advisor_project_profiles
                WHERE tenant_id = ? AND project_id = ?
                """,
                (profile.tenant_id, profile.project_id),
            ).fetchone()
            now = canonical_utc_text(datetime.now(UTC))
            if row is None:
                self.connection.execute(
                    """
                    INSERT INTO advisor_project_profiles (
                        tenant_id, project_id, profile_version, config, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        profile.tenant_id,
                        profile.project_id,
                        profile.profile_version,
                        _config_json(profile),
                        now,
                    ),
                )
                return profile
            next_version = int(row["profile_version"]) + 1
            stored = profile.model_copy(update={"profile_version": next_version})
            self.connection.execute(
                """
                UPDATE advisor_project_profiles
                SET profile_version = ?, config = ?, updated_at = ?
                WHERE tenant_id = ? AND project_id = ?
                """,
                (
                    stored.profile_version,
                    _config_json(stored),
                    now,
                    stored.tenant_id,
                    stored.project_id,
                ),
            )
            return stored
