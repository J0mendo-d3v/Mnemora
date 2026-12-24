"""OpenAI-compatible HTTP transport for the curator model (S15).

Remote service by default; a local server (Ollama, llama.cpp) is optional and
uses the same transport. Endpoint, model and API key come from configuration
and the key is never stored in the memory database, the repository or logs.
Requests are bounded in size and time, are never retried silently, carry no
telemetry, and any response that does not validate against the fixed schema is
discarded. The transport only drafts proposals; it never applies anything.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import cast

import httpx

from mnemora.config.curator_model import validate_curator_endpoint
from mnemora.curator.model import (
    DEFAULT_CURATOR_MODEL_MAX_TOKENS,
    DEFAULT_CURATOR_MODEL_PROMPT_VERSION,
    DEFAULT_CURATOR_MODEL_TEMPERATURE,
    MAX_CURATOR_MODEL_REQUEST_CHARS,
    MAX_CURATOR_MODEL_RESPONSE_BYTES,
    CuratorModelConsent,
    CuratorModelProfile,
    CuratorModelRequest,
    CuratorModelResponse,
    CuratorModelUnavailableError,
    CuratorModelValidationError,
    ensure_curator_request_safe,
)

SYSTEM_PROMPT = (
    "You draft reviewable memory proposals. Reply with a single JSON object and nothing "
    "else, using exactly this schema: "
    '{"relations": [{"memory_id": "<candidate id>", "relation": "same|replaces|different", '
    '"reason": "<short reason>"}], "kind": "<fact|decision|constraint|convention|gotcha|'
    'dead_end|preference>", "topic_key": "<optional topic key>"}. '
    "Reference only candidate ids from the request. Never apply, merge or delete anything. "
    "Answer 'different' when there is no relation."
)


class OpenAiCompatibleCuratorModel:
    """Curator model over an OpenAI-compatible `/chat/completions` endpoint."""

    def __init__(
        self,
        *,
        endpoint: str,
        model_id: str,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
        max_tokens: int = DEFAULT_CURATOR_MODEL_MAX_TOKENS,
        prompt_version: str = DEFAULT_CURATOR_MODEL_PROMPT_VERSION,
        consent: CuratorModelConsent,
        client_factory: Callable[[], httpx.Client] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if consent is None:
            raise ValueError("curator model transport requires a consent store")
        endpoint = validate_curator_endpoint(endpoint)
        self._endpoint = endpoint
        self._profile = CuratorModelProfile(
            provider_id=endpoint,
            model_id=model_id,
            prompt_version=prompt_version,
            temperature=DEFAULT_CURATOR_MODEL_TEMPERATURE,
            max_tokens=max_tokens,
        )
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._consent = consent
        self._client_factory = client_factory
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic

    def __repr__(self) -> str:
        return (
            f"OpenAiCompatibleCuratorModel(endpoint={self._endpoint!r}, "
            f"model_id={self._profile.model_id!r}, profile_id={self._profile.profile_id!r})"
        )

    def get_profile(self) -> CuratorModelProfile:
        return self._profile

    def _payload(self, request: CuratorModelRequest) -> dict[str, object]:
        body: dict[str, object] = {
            "model": self._profile.model_id,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        request.prompt_payload(), ensure_ascii=False, sort_keys=True
                    ),
                },
            ],
            "temperature": self._profile.temperature,
            "max_tokens": self._profile.max_tokens,
            "stream": False,
        }
        return body

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json", "accept": "application/json"}
        if self._api_key is not None:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers

    def _client(self) -> httpx.Client:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.Client(timeout=self._timeout_seconds)

    def draft(self, request: CuratorModelRequest) -> CuratorModelResponse:
        """Send one bounded request and validate the JSON response against the schema."""
        ensure_curator_request_safe(request)
        if request.payload_chars > MAX_CURATOR_MODEL_REQUEST_CHARS:
            raise CuratorModelValidationError("curator model request is too large to send")
        if not self._consent.is_confirmed(
            provider=self._profile.provider_id,
            model=self._profile.model_id,
        ):
            raise CuratorModelUnavailableError(
                "curator model requires explicit one-time confirmation before first use"
            )
        payload = self._payload(request)
        deadline = self._clock() + float(self._timeout_seconds)
        try:
            with self._client() as client:
                stream = getattr(client, "stream", None)
                if stream is None:
                    # Injected clients that only implement `post` still get the
                    # same deadline and byte cap over the decoded body.
                    response = client.post(
                        self._endpoint,
                        headers=self._headers(),
                        json=payload,
                        timeout=self._timeout_seconds,
                    )
                    status_code = response.status_code
                    body = response.content
                    if len(body) > MAX_CURATOR_MODEL_RESPONSE_BYTES:
                        raise CuratorModelValidationError(
                            "curator model response exceeds the size limit"
                        )
                    if self._clock() > deadline:
                        raise CuratorModelUnavailableError(
                            "curator model request exceeded its deadline"
                        )
                else:
                    with stream(
                        "POST",
                        self._endpoint,
                        headers=self._headers(),
                        json=payload,
                        timeout=self._timeout_seconds,
                    ) as response:
                        status_code = response.status_code
                        if status_code < 200 or status_code >= 300:
                            raise CuratorModelUnavailableError(
                                f"curator model returned HTTP {status_code}"
                            )
                        body = self._read_bounded(response, deadline)
        except httpx.HTTPError as exc:
            raise CuratorModelUnavailableError("curator model request failed") from exc
        if status_code < 200 or status_code >= 300:
            raise CuratorModelUnavailableError(f"curator model returned HTTP {status_code}")
        content = self._extract_content(body)
        parsed = self._parse_content(content)
        self._validate_response(parsed, request)
        return parsed

    def _read_bounded(self, response: httpx.Response, deadline: float) -> bytes:
        """Stream the response under one byte cap and one total deadline (S15)."""
        collected = bytearray()
        for chunk in response.iter_bytes():
            if self._clock() > deadline:
                raise CuratorModelUnavailableError("curator model request exceeded its deadline")
            collected.extend(chunk)
            if len(collected) > MAX_CURATOR_MODEL_RESPONSE_BYTES:
                raise CuratorModelValidationError("curator model response exceeds the size limit")
        if self._clock() > deadline:
            raise CuratorModelUnavailableError("curator model request exceeded its deadline")
        return bytes(collected)

    @staticmethod
    def _extract_content(raw_bytes: bytes) -> str:
        try:
            raw = json.loads(raw_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise CuratorModelValidationError("curator model returned a non-JSON body") from exc
        if not isinstance(raw, dict):
            raise CuratorModelValidationError("curator model body must be a JSON object")
        body = cast(dict[str, object], raw)
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise CuratorModelValidationError("curator model body has no choices")
        first = cast(list[object], choices)[0]
        if not isinstance(first, dict):
            raise CuratorModelValidationError("curator model choice must be a JSON object")
        message = cast(dict[str, object], first).get("message")
        if not isinstance(message, dict):
            raise CuratorModelValidationError("curator model choice has no message")
        content = cast(dict[str, object], message).get("content")
        if not isinstance(content, str) or not content.strip():
            raise CuratorModelValidationError("curator model message has no content")
        return content

    @staticmethod
    def _parse_content(content: str) -> CuratorModelResponse:
        try:
            raw = json.loads(content)
        except ValueError as exc:
            raise CuratorModelValidationError("curator model content is not valid JSON") from exc
        if not isinstance(raw, dict):
            raise CuratorModelValidationError("curator model content must be a JSON object")
        try:
            return CuratorModelResponse.model_validate(raw)
        except ValueError as exc:
            raise CuratorModelValidationError(
                "curator model content does not match the fixed schema"
            ) from exc

    @staticmethod
    def _validate_response(response: CuratorModelResponse, request: CuratorModelRequest) -> None:
        allowed = set(request.candidate_ids)
        seen: set[str] = set()
        for relation in response.relations:
            if relation.memory_id not in allowed:
                raise CuratorModelValidationError(
                    "curator model response references an unknown candidate"
                )
            if relation.memory_id in seen:
                raise CuratorModelValidationError(
                    "curator model response repeats a candidate relation"
                )
            seen.add(relation.memory_id)


__all__ = ["OpenAiCompatibleCuratorModel"]
