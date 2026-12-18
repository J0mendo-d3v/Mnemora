.PHONY: backend-test web-test contracts check

backend-test:
	cd backend && uv run pytest

web-test:
	pnpm test

contracts:
	cd backend && uv run python -m mnemora.contracts.export
	pnpm contracts:generate

check:
	cd backend && uv run ruff check
	cd backend && uv run ruff format --check
	cd backend && uv run mypy
	cd backend && uv run pytest
	cd backend && uv run python -m mnemora.contracts.export --check
	pnpm lint
	pnpm format:check
	pnpm typecheck
	pnpm test
	pnpm build
	pnpm contracts:check
