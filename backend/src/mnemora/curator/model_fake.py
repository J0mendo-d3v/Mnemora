"""In-process fake curator model for deterministic tests (S15)."""

from __future__ import annotations

from mnemora.curator.model import (
    CuratorModelError,
    CuratorModelProfile,
    CuratorModelRequest,
    CuratorModelResponse,
)

FAKE_CURATOR_MODEL_PROFILE = CuratorModelProfile(
    provider_id="fake-curator",
    model_id="fake-curator-model",
    prompt_version="fake-curator-prompt-v1",
)


class FakeCuratorModel:
    """Records every request and returns a canned response or raises an error."""

    def __init__(
        self,
        *,
        response: CuratorModelResponse | None = None,
        error: CuratorModelError | None = None,
        profile: CuratorModelProfile = FAKE_CURATOR_MODEL_PROFILE,
    ) -> None:
        self._response = response if response is not None else CuratorModelResponse()
        self._error = error
        self._profile = profile
        self.requests: list[CuratorModelRequest] = []

    def get_profile(self) -> CuratorModelProfile:
        return self._profile

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        return self._response


__all__ = ["FAKE_CURATOR_MODEL_PROFILE", "FakeCuratorModel"]
