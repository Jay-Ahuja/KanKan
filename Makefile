# Every command this project needs. `make check` is the one to run before calling work done.
PYTHON ?= python3
BIN := .venv/bin
# Development state. Never the real registry in ~/.local/state/kankan.
STATE ?= $(CURDIR)/.kankan-dev
ARGS ?= --help

.PHONY: install check test e2e live seed run lint format format-check typecheck build

install:
	$(PYTHON) -m venv .venv
	$(BIN)/python -m pip install --quiet --disable-pip-version-check -r requirements-dev.txt
	git config core.hooksPath .githooks

check: format-check lint typecheck test

# In groups, side by side. One file: .venv/bin/pytest tests/unit/test_logs.py
test:
	$(BIN)/python scripts/run_tests.py

# Runs the built copy with a temporary state folder and a stand-in tailscale.
e2e: build
	$(BIN)/pytest tests/e2e

# Uses the real Tailscale on this machine. Never part of check, e2e or CI.
live: build
	$(BIN)/pytest tests/live

seed:
	PYTHONPATH=src $(BIN)/python scripts/seed.py "$(STATE)"

run:
	KANKAN_STATE_DIR="$(STATE)" PYTHONPATH=src $(BIN)/python -m kankan $(ARGS)

lint:
	$(BIN)/ruff check .

format:
	$(BIN)/ruff check --select I --fix .
	$(BIN)/ruff format .

format-check:
	$(BIN)/ruff format --check .

typecheck:
	$(BIN)/mypy

build:
	$(BIN)/python scripts/build.py
