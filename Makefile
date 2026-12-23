WEB_TARGETS := test-web-up test-web test-web-down test-web-access dev-demo-up dev-demo-access dev-demo-down
.PHONY: docker-build docker-test docker-lint lint lint-code lint-docs $(WEB_TARGETS)

PYTHON_SOURCES := server scripts tests roomsctl docker/test/web deploy/*.py

$(WEB_TARGETS):
	bash docker/scripts/web.sh $@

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
	for file in extension/panel/main.js extension/service/main.js deploy/*.mjs docker/test/web/*.mjs; do \
		node --check "$$file" || exit 1; \
	done
	extension/node_modules/.bin/biome lint --error-on-warnings extension tests contracts config.example.json docker/test/web/*.mjs deploy/*.mjs
	shellcheck docker/scripts/*.sh
	sh -n deploy/openchamber-rooms.initd
	yamllint --strict docker .github/workflows

lint-docs:
	rumdl check --no-cache --deny-config-warnings *.md docs
	codespell *.md docs
	python3 -m unittest tests.test_config.ExampleConfigTests
