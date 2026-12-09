# agentDashboard developer tasks. The virtualenv lives in the state directory, never in the project.
DATA_HOME := $(or $(XDG_DATA_HOME),$(HOME)/.local/share)
VENV ?= $(DATA_HOME)/agentDashboard/venv
PY := $(VENV)/bin/python
NPM := npm --prefix frontend
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: setup setup-backend setup-frontend check test test-backend test-frontend lint build types run dev clean-venv e2e

setup: setup-backend setup-frontend

setup-backend:
	test -x $(PY) || python3.12 -m venv $(VENV)
	$(PY) -m pip install --quiet --upgrade pip
	$(PY) -m pip install --quiet -e '.[dev]'

setup-frontend:
	$(NPM) install --no-fund --no-audit

check: lint test

test: test-backend test-frontend

test-backend:
	$(PY) -m pytest -q

test-frontend:
	$(NPM) run test

lint:
	$(PY) -m ruff check src tests
	$(PY) -m ruff format --check src tests
	$(NPM) run lint
	$(NPM) run typecheck

format:
	$(PY) -m ruff format src tests
	$(PY) -m ruff check --fix src tests

build:
	$(NPM) run build

# End-to-end walk-through in headless Chromium against the built app on the fake runtime
# (port 8750, fresh state in a temp dir; not part of `check`). E2E_SHOTS=<dir> also saves
# screenshots of the main screens in both themes. First time: npx --prefix frontend playwright
# install chromium-headless-shell
e2e: build
	$(NPM) run e2e

# Regenerate frontend/src/api/schema.d.ts from the backend's OpenAPI schema (no server needed).
types:
	$(PY) -m agent_dashboard.openapi frontend/src/api/openapi.json
	$(NPM) run gen-types

run:
	bin/agentDashboard

dev:
	bin/agentDashboard --dev

clean-venv:
	rm -rf $(VENV)
