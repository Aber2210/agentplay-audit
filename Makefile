VENV := python/.venv
# Default pnpm invocation goes through corepack so the pinned packageManager version runs;
# override with e.g. `make PNPM=pnpm ...` when corepack is not installed.
PNPM ?= corepack pnpm
# Windows venvs put the interpreter in Scripts/ (GNU make under Git Bash or MSYS2; `OS` is set by Windows).
ifeq ($(OS),Windows_NT)
PY ?= python
VPY := $(VENV)/Scripts/python.exe
else
PY ?= python3
VPY := $(VENV)/bin/python
endif

.PHONY: setup test test-python test-viewer check lint context-check viewer run clean

setup:
	$(PY) -m venv $(VENV)
	$(VPY) -m pip install -q --upgrade pip
	$(VPY) -m pip install -q -e "python[dev]" "coverage[toml]>=7.18.0"
	cd viewer && $(PNPM) install --frozen-lockfile

test: test-python test-viewer

test-python:
	cd python && ../$(VPY) -m pytest -q

test-viewer:
	cd viewer && $(PNPM) test
	cd viewer && $(PNPM) run test:node-helpers

lint:
	cd python && ../$(VPY) -m ruff check src tests
	cd viewer && $(PNPM) run typecheck

check: lint test
	$(PY) scripts/check_clean.py --strict
	$(PY) scripts/context_gate.py check --repo . --final

context-check:
	$(PY) scripts/context_gate.py check --repo .

# Build the web viewer (writes dist/THIRD_PARTY_LICENSES.txt) and sync it cross-platform
# into the Python package so `agentplay view` serves it (`node scripts/sync-bundled-viewer.mjs`).
viewer:
	cd viewer && $(PNPM) run build:bundled

run:
	cd python && ../$(VPY) -m agentplay

clean:
	rm -rf python/.venv python/dist viewer/dist viewer/node_modules python/src/agentplay/viewer \
		python/.pytest_cache python/.ruff_cache python/.coverage python/htmlcov viewer/coverage viewer/.vite
	find . -name __pycache__ -prune -exec rm -rf {} +
