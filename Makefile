.PHONY: docker-build docker-test docker-lint lint lint-code lint-docs

PYTHON_SOURCES := server scripts tests roomsctl

docker-build:
	ENV_NAME=dev bash docker/scripts/compose.sh run --build --rm builder

docker-test:
	ENV_NAME=test bash docker/scripts/compose.sh run --build --rm tests
	ENV_NAME=test bash docker/scripts/compose.sh run --rm --user 0:0 tests python3 -m unittest tests.test_peer_identity -v

docker-lint:
	ENV_NAME=test bash docker/scripts/compose.sh run --build --rm lint

lint: lint-code lint-docs

lint-code lint-docs: export PATH := $(CURDIR)/.venv/bin:$(PATH)

lint-code:
	ruff check $(PYTHON_SOURCES)
	mypy $(PYTHON_SOURCES)
	extension/node_modules/.bin/tsc --project extension/tsconfig.json
	extension/node_modules/.bin/biome lint --error-on-warnings extension tests contracts config.example.json
	shellcheck docker/scripts/*.sh
	sh -n deploy/openchamber-rooms.initd
	yamllint --strict docker .github/workflows

lint-docs:
	rumdl check --no-cache --deny-config-warnings *.md docs
	codespell --skip=docs/wip/backups *.md docs
