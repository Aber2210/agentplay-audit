# Project layout and usage

This page is the repository map: the tracked directory tree, what each file is
for, how the pieces run together, and the commands for using, developing and
testing agentplay. For the user-facing overview see [README.md](../README.md);
for the session-map contract see [format.md](format.md).

## Repository tree

```
.
├── .github/
│   ├── dependabot.yml              # weekly dependency update PRs for pip, npm and github-actions
│   └── workflows/
│       ├── ci.yml                  # CI: Ubuntu lint/coverage/build/wheel smoke/E2E, Windows Python+viewer, Python 3.11–3.14 matrix, macOS job
│       └── release.yml             # tag v* release: version/tag gate, checks, sdist-rebuilt wheel check, OIDC publish
├── .gitattributes                  # LF normalization; binary markers for images
├── .gitignore                      # deps, build output, caches, local workspace notes
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md                 # ground rules, setup, adding an agent, changing the format
├── LICENSE / NOTICE / THIRD_PARTY_NOTICES.md
├── Makefile                        # setup / test / check / viewer / run / clean (PNPM defaults to corepack pnpm)
├── AGENTS.md                       # agent session-continuity ledger rules (human contributor code rules: CONTRIBUTING.md)
├── README.md                       # overview, install, privacy, CLI, configuration, development
├── SECURITY.md
├── install.md                      # step-by-step setup instructions written for a coding agent
├── docs/
│   ├── format.md                   # agentplay/v1 spec and redaction contract
│   ├── layout.md                   # this file
│   ├── architecture-and-beta-review.md  # feature-map, architecture health & pre-beta gap assessment
│   ├── reviews/                    # archived independent review reports + index
│   ├── RELEASING.md               # release runbook, external one-time setup and SHA pinning
│   ├── signup-endpoint.md          # opt-in email signup (off by default) and reference endpoint
│   ├── context/                    # durable context ledger: STRATEGY.md, LEDGER.json/.md
│   └── images/                     # explorer-light.png, explorer-dark.png
├── schema/
│   ├── agentplay-v1.schema.json    # JSON Schema for a map document
│   └── differential-cases.json     # cross-language JSON Schema vs zod differential cases
├── scripts/
│   ├── benchmark.py                # synthetic 600-turn parse benchmark (--check gate)
│   ├── check_clean.py              # hygiene guard: private refs, credentials, personal paths
│   ├── context_gate.py             # mandatory context-ledger checkpoint/validation gate
│   ├── verify_package_bundle.py     # pre-package bundle and wheel/sdist content + HTTP smoke checker
│   ├── collect_viewer_licenses.mjs # writes viewer/dist/THIRD_PARTY_LICENSES.txt during build
│   ├── sanitize_fixture.py         # user-run redaction tool (explicit --input/--out, writes manifest.json)
│   └── fake_signup_endpoint.py     # local echo endpoint for the signup card
├── python/
│   ├── pyproject.toml / uv.lock    # package metadata, console script, ruff/pytest/coverage config
│   ├── README.md / LICENSE / NOTICE / THIRD_PARTY_NOTICES.md
│   ├── src/agentplay/              # the stdlib-only Python package (see below)
│   └── tests/                      # pytest suites, core/ parsers, fixtures/ and contract_fixtures/
└── viewer/
    ├── index.html                  # Vite entry template (served by `pnpm dev` or built to dist/)
    ├── package.json / pnpm-lock.yaml
    ├── vite.config.ts              # base './', /api dev proxy, vitest + coverage thresholds
    ├── tailwind.config.ts / postcss.config.js
    ├── tsconfig.json / tsconfig.app.json / tsconfig.node.json
    ├── public/
    │   ├── entelligence-logo.svg
    │   └── demo/                   # deterministic synthetic demo sessions (make-demo.mjs)
    ├── e2e/smoke.mjs               # real-browser smoke: server, static hosting + cross-origin (byte-sync preflight)
    ├── e2e/smokeHelpers.mjs        # smoke helpers (visibility, process lifecycle) with node:test suites
    ├── scripts/
    │   ├── make-demo.mjs           # regenerate public/demo
    │   ├── screenshots.mjs         # regenerate docs/images/explorer-*.png after a build
    │   └── sync-bundled-viewer.mjs  # cross-platform sync of dist/ into python/src/agentplay/viewer
    └── src/                        # React app (see below)
```

## Python package (`python/src/agentplay/`)

The package has no runtime dependencies. `agentplay` reads local transcripts,
never uploads session data, and the only network call is the optional signup in
`account.py`.

| Path | Responsibility |
|---|---|
| `__init__.py` | Package docstring and `__version__` (keep in sync with `pyproject.toml`). |
| `__main__.py` | `python -m agentplay` entry; calls `cli.main()`. |
| `cli.py` | Argument parsing and the commands `view`, `build`, `list`, `export`, `import`, `agents`, `reindex`, `cache` (`status`/`clear` on `cache/` only) plus `--json`/validation. |
| `discover.py` | Resolves agent homes (`AGENTPLAY_*_HOMES` overrides), detects which agents exist, and builds the local source. |
| `pipeline.py` | Incremental build loop: discover sessions, parse, call the builder, save through the store. |
| `builder.py` | Spans or Claude Code JSONL to a redacted `agentplay/v1` map: paths, outcomes, tasks, retries, delays, PR detection. Re-exports `summary`/`content_hash`/`canonical_bytes` from `_map_document.py` and sets `MAP_BUILD_REVISION`. |
| `_map_document.py` | Pure canonical JSON bytes, `content_hash` and `summary` helpers shared by `builder` and `store` (keeps `store` decoupled from `builder`; `allow_nan=False`). |
| `_builder_claude.py` | Claude Code transcript to map reader (extracted from `builder.py`); shares record decoding/usage cleaning with the core parser via `claude_common.py`. |
| `_builder_outputs.py` | Output-intent extraction/confirmation, outcome labels and signal totals (split from `_builder_rules.py`). |
| `_builder_document.py` | Map document assembly helpers: event numbering/file counters, agent summaries, PR states and totals (split from `builder.py`). |
| `_builder_rules.py` | Rule helpers shared by the builder (input classification, PR intents, file ops). |
| `_builder_shell.py` | Shell command analysis (verbs, paths, verification) shared by the builder rules. |
| `_claude_role.py` | Claude Code transcript role detection. |
| `store.py` | Local map store at `AGENTPLAY_HOME` (default `~/.agentplay`): `maps/`, `index.json`, atomic writes and cross-process locking. |
| `server.py` | `127.0.0.1` HTTP server: JSON API (keyset pagination, ETag/304, bounded JSON errors, graceful 503 load-shedding, origin-checked cross-origin images) plus the bundled viewer. |
| `account.py` | Email signup / disconnect (disabled by default; opt-in via `AGENTPLAY_SIGNUP_OPT_IN` or `AGENTPLAY_SIGNUP_URL`); local state in `account.json`; the package's only `urllib` call. |
| `hook_detail.py` | Reads failed-hook message/command on demand from local transcripts; never persisted. |
| `prompt_images.py` | Reads pasted prompt images on demand from Claude Code transcripts; never persisted. |
| `_util.py` | Small shared helpers. |
| `materialize/__init__.py` | Public facade for DB-backed agent decoders (PEP 562 lazy attribute exports so submodules never circular-import package state). |
| `materialize/_common.py` | Cache root, source-pinned cache mtimes, permissioned atomic temp writes, digest/warning de-duplication, orphan JSONL pruning and `materialize_lock` cross-process file lock. |
| `materialize/_opencode.py` | OpenCode (`opencode.db`) to per-session NDJSON cache with WAL-aware `.agentplay-stamp.json` fast path, orphan pruning and lock-guarded single-flight decode. |
| `materialize/_cursor_store.py` | Cursor CLI/agent `store.db` to per-session NDJSON cache. |
| `materialize/_cursor_composer.py` | Cursor IDE composer `state.vscdb` to per-chat NDJSON cache. |
| `materialize/_kiro.py` | Kiro session directories merged to one NDJSON transcript. |
| `materialize/_trae.py` | Trae `state.vscdb` to per-session NDJSON cache. |
| `_core/` | Pure compute: `pricing.py` (model rate card and model-key normalization) plus the `ingestion/` tree below. |
| `_core/ingestion/coding_agent/` | Shared span model and parsing helpers: `spans.py`, `tool_taxonomy.py`, `claude_common.py`, `native_operations.py`, `produced.py`, `skill_names.py`, `_paths.py`. |
| `_core/ingestion/coding_agent/_sources/_base.py`, `_jsonl_utils.py` | `_base.py`: single session byte cap source (`MAX_SESSION_BYTES`), `OversizedSessionError` and `NoParserError`; `_jsonl_utils.py`: shared JSONL decode, record anchoring, timestamp/count cleaning and turn grouping helpers. |
| `_core/ingestion/coding_agent/_sources/local/source.py`, `_indexers.py`, `_local_support.py`, `_head_scan.py` | `LocalSource` (inherits `_LocalIndexersMixin` from `_indexers.py` holding the 13 `_index_*` methods) with table-driven home walks plus Claude/Codex/ZCode special handling, span parsing and LRU span cache; `_head_scan.py` and `_local_support.py` own head metadata extraction and index/manifest bookkeeping. |
| `_core/ingestion/coding_agent/_sources/local/parsers/` | One parser per agent (`claude_code.py`, `codex.py`, `copilot.py`, `copilot_vscode.py`, `cursor_agent_transcript.py`, `cursor_store.py`, `opencode.py`, `kiro.py`, `antigravity.py`, `zed.py`, `workbuddy.py`, `zcode.py`, `trae.py`, `qoder.py`), plus `base.py` (detection), `_common.py` (shared span/tool/finite-int helpers) and private helpers `_claude_code_support.py`, `_codex_usage.py`, `_cursor_store_tools.py`, `_cursor_store_usage.py`. |

### Python tests (`python/tests/`)

| Path | Covers |
|---|---|
| `tests/core/` | Per-agent parser tests and pure-model regressions (tool taxonomy, discovery stats, cursor usage, PR creation, skill call attributes, robustness). |
| `tests/fixtures/<agent>/` | Small **synthesized** transcript fixtures for antigravity, qoder, trae, workbuddy, zcode and zed (fabricated text; other agents use inline synthetic fixtures). |
| `tests/contract_fixtures/` | Cross-language contract fixtures: `manifest.json` + two synthetic replay cases each for `claude-code`, `codex` and `cursor` (`synthetic: true`) plus `zod_contract_inputs.json` generated from live builder output for zod verification; real redacted samples can be produced locally with `scripts/sanitize_fixture.py`. |
| `tests/test_builder*.py` | Builder redaction, shape, stage-2 behaviour and PR outcomes. |
| `tests/test_local_tool.py`, `test_cli_output.py`, `test_launch_regressions.py` | CLI, pipeline, server and store end to end. |
| `tests/test_store_processes.py` | Cross-process concurrent saves. |
| `tests/test_materialize_*.py` | DB materializers (Cursor store/composer, Kiro, OpenCode, warnings). |
| `tests/test_account.py`, `test_prompt_images.py`, `test_robustness.py` | Signup contract, on-demand reads, environment edge cases. |
| `tests/test_check_clean.py`, `test_license_copies.py`, `test_context_gate.py` | Repository hygiene, packaged license copies and infinite-context gate contract. |
| `tests/test_remediation_*.py` | Remediation regression suites (redaction, store concurrency, CLI/server, materialize, parsers, outcome/index, dead-code cleanup and golden map `content_hash` baseline). |
| `tests/test_tpir_*_regressions.py` | Historical regression batches kept as permanent guards. |

## Viewer (`viewer/src/`)

| Path | Responsibility |
|---|---|
| `src/main.tsx` | Mounts React, sets up TanStack Query and the nuqs adapter. |
| `src/App.tsx` | Picks the data source (server, demo or dropped files), theme and top-level layout. |
| `src/app/` | Account gate (signup card), platform banner, theme handling, sample mode, file drag-and-drop. |
| `src/core/` | Pure TypeScript with tests: schema (zod), map loading, radial layout/geometry, playback, scope/signals/window, `sessionMapModel.ts` barrel over pure split modules `treeLayout.ts`, `lensTotals.ts`, `eventDescribe.ts` and `sessionEventBasics.ts`, `telemetry.ts` (agent and per-group unrecorded token/cost detection), `totalsOutcomeDifferential.json` (20-sample Python↔TS totals/outcome corpus), timeline drawing, event colours, prompt images, palette, `perf.test.ts` 3k/20k baselines. |
| `src/data/` | `source.ts` interface; `httpSource.ts`, `demoSource.ts`, `fileSource.ts`; `parse.ts`, `hooks.ts`, `account.ts`, `errors.ts`, `SourceContext.tsx`, `memoryListing.ts`. |
| `src/explorer/` | The explorer UI: `SessionExplorer.tsx`, `SessionMapSvg.tsx`, `TimelineDock.tsx`, `TimelineEvents.tsx`, `TimelineTooltip.tsx`, `SidePanels.tsx`, `SessionSidebar.tsx`, `SessionHeader.tsx`, `SessionList.tsx`, `ExplorerToolbar.tsx`, `PlaybackControls.tsx`, `MapPlayerParts.tsx`, `HookDetail.tsx`, `PromptImages.tsx`, `FixNowDialog.tsx`, `ReviewLoopBlock.tsx`, hooks (`useExplorerScope`, `usePlaybackWindow`, `useEventCategories`), and `reviewSample.ts`. |
| `src/components/` | Shared UI: `EmptyState`, `ErrorBoundary`, `LockedBlock`; `ui/` primitives (Base UI style: badge, button, command, dialog, input, popover, select, skeleton, toggle-group). |
| `src/hooks/`, `src/lib/`, `src/styles/`, `src/assets/` | `useDebounce`, `cn` utilities, design tokens/CSS, GitHub mark icon. |

## Runtime storage (`AGENTPLAY_HOME`, default `~/.agentplay`)

```
~/.agentplay/
├── maps/                  # one agentplay/v1 JSON map per session (built or imported)
├── index.json             # session list metadata, titles, task labels (local only)
├── cache/<agent>/         # materialized NDJSON transcripts for DB-backed agents (0600 in 0700)
└── account.json           # signup install id / email state (only if you opt in)
```

Titles, task labels, prompt images and hook details stay local and are never
written into a map. Delete `cache/` at any time; the next run rebuilds it.

## Usage

### Run the tool

```bash
agentplay [view]          # build maps incrementally and serve the viewer on 127.0.0.1:7317
agentplay build           # build maps only
agentplay list            # list built sessions
agentplay export <id>     # write one map to a .json or .json.gz file
agentplay import <file>   # add a map file to the local store
agentplay agents          # show which agents and folders were found
agentplay reindex         # rebuild index.json from maps/
```

Useful flags: `--since 30d`, `--agents claude-code,codex`, `--rebuild`,
`--path-mode relative|dirs_only|hashed`, `--limit N`, `--no-titles`,
`--json` (build/list), and for `view`: `--port 7317`, `--no-open`,
`--no-build`. `import` adds `--title` and `--force`; `export` adds `--path-mode` (in-memory path redaction copy) and `--strip-remote`.

### Develop from a checkout

```bash
make setup        # python/.venv (dev extra + coverage) + viewer/node_modules via corepack pnpm --frozen-lockfile
make test         # pytest + vitest + E2E helper node tests
make lint test    # code-only lint, typecheck and tests
make check        # lint + tests + strict hygiene guard + final context-ledger gate
make viewer       # build viewer/dist (with licenses) and sync cross-platform to python/src/agentplay/viewer
make run          # run the CLI from the checkout
make clean        # remove venv, node_modules, build outputs and test caches
```

`make setup` installs `coverage[toml]>=7.18.0` alongside `-e "python[dev]"` and runs `corepack pnpm install --frozen-lockfile`. Override the pnpm command with `PNPM` (for example `make PNPM=pnpm setup`) when corepack is unavailable. `make check` still enforces `context_gate.py check --repo . --final`; use `make lint test` for code-only checks.

Without `make`:

```bash
cd python && uv sync --frozen --extra dev
.venv/Scripts/python -m pytest -q                  # Windows
.venv/bin/python -m pytest -q                      # macOS / Linux
.venv/Scripts/python -m coverage run -m pytest -q  # 77% line-coverage floor in CI
.venv/Scripts/python -m ruff check src tests
python3 scripts/benchmark.py --check               # parse-speed gate
```

Viewer commands (from `viewer/`):

```bash
corepack pnpm install --frozen-lockfile
corepack pnpm dev                     # http://localhost:5173, demo data
corepack pnpm test                    # vitest
corepack pnpm run test:coverage       # 92/80/90/93 coverage floors in CI
corepack pnpm run typecheck           # tsc -b --noEmit
corepack pnpm run build               # tsc -b && vite build -> dist/
corepack pnpm run build:bundled        # cross-platform build + sync into python/src/agentplay/viewer
corepack pnpm run test:node-helpers    # node --test E2E helper and bundle-sync unit tests
corepack pnpm e2e                     # headless Chromium smoke (requires bundle byte-identical to dist/ + python/.venv)
corepack pnpm run e2e:full             # one clean-checkout command: build:bundled + e2e
```

For live data in the dev server, run `AGENTPLAY_DEV_ORIGINS=http://localhost:5173
agentplay view --no-open` in one terminal and
`AGENTPLAY_SERVER=http://127.0.0.1:7317 corepack pnpm dev` in `viewer/`.

`viewer/index.html` is a Vite template; opening it as a plain file shows a blank
page. Use the dev server or serve the built `viewer/dist/` over HTTP
(`pnpm preview`, or `agentplay view --no-build` with the bundled copy).

## Generated and ignored files

| Path | What it is |
|---|---|
| `python/.venv/`, `viewer/node_modules/` | Local dependencies (recreate with `make setup`). |
| `viewer/dist/` | Built viewer (`base: './'`), writes `THIRD_PARTY_LICENSES.txt`. |
| `python/src/agentplay/viewer/` | Copy of `viewer/dist/` bundled into the Python package; CI checks `diff -r` and `smoke.mjs` preflight checks byte parity. `make viewer` or `pnpm run build:bundled` refreshes it via cross-platform `viewer/scripts/sync-bundled-viewer.mjs`. |
| `viewer/coverage/`, `python/.coverage`, `.pytest_cache/`, `.ruff_cache/`, `__pycache__/` | Test and lint caches (safe to delete). |
| `python/dist/`, `*.egg-info/` | Packaging output. |
| `.workbuddy/` | Local workspace notes; not part of the project. |
| `.remediation-work/` | Local scratch scripts, repro logs and temporary test/stress directories (gitignored). Safe to clean once needed reports are archived into tracked `docs/`; never recurse into directory junctions when deleting. |
| `.audit/`, `_tpir/` | Local phase review ledgers and evidence (gitignored, not task state; see `docs/reviews/` for archived review summaries). Warning: `_tpir/round-01/work/` may contain Windows Junctions to `node_modules` — do not run recursive deletion or unguarded recursive scans through them. |

## Where to look next

- Privacy and redaction contract: [format.md](format.md#redaction-contract) and [README.md](../README.md#privacy).
- Contributing and adding an agent: [CONTRIBUTING.md](../CONTRIBUTING.md).
- Viewer development and embedding: [viewer/README.md](../viewer/README.md).
- Releases: [RELEASING.md](RELEASING.md); signup endpoint: [signup-endpoint.md](signup-endpoint.md).
- Feature-map fidelity, architecture health and launch-readiness review: [architecture-and-beta-review.md](architecture-and-beta-review.md).
