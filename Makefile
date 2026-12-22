.PHONY: backend-test web-test web-e2e evaluation adapter-lint adapter-typecheck adapter-test adapter-e2e contracts check install doctor install-test

backend-test:
	cd backend && uv run pytest

web-test:
	pnpm test

web-e2e:
	pnpm --filter @mnemora/web test:e2e

evaluation:
	cd backend && uv run python -m mnemora.evaluation run --out /tmp/mnemora-evaluation

adapter-lint:
	pnpm --filter @mnemora/pi-adapter lint

adapter-typecheck:
	pnpm --filter @mnemora/pi-adapter typecheck

adapter-test:
	pnpm --filter @mnemora/pi-adapter test

adapter-e2e:
	pnpm --filter @mnemora/pi-adapter test:e2e

contracts:
	cd backend && uv run python -m mnemora.contracts.export
	pnpm contracts:generate

install:
	./tools/install.sh

doctor:
	./tools/install.sh doctor

install-test:
	./tools/test_install.sh

check:
	cd backend && uv run ruff check
	cd backend && uv run ruff format --check
	cd backend && uv run mypy
	cd backend && uv run pytest
	cd backend && uv run python -m mnemora.contracts.export --check
	cd backend && uv run python ../tools/secret-catalog/generate.py --check
	pnpm lint
	pnpm format:check
	pnpm typecheck
	pnpm test
	pnpm build
	pnpm contracts:check
