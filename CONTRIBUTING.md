# Contributing to agentplay

Thanks for helping. This page covers the most useful kinds of contribution, the rules every change has to keep, and how to run everything locally.

## Before you build a feature

agentplay is maintained by Entelligence on a product roadmap. Parsers for new agents, bug fixes and documentation are always welcome as pull requests. For a new feature, please open an issue first so we can agree it fits before you spend time on it; we may decline a good feature that doesn't.

## Ground rules

1. **Privacy is the product.** A change must never cause a map, a log line, or the viewer to contain prompt text, model output, tool input or output, file contents, or command arguments. The full rules are in [docs/format.md](docs/format.md#redaction-contract). If you are not sure, ask in the PR.
2. **No new network calls.** The only one is the opt-in email signup in `account.py`, and the README promises that. Session data never goes over the network, and a feature that needs the network does not belong in the core tool. `tests/test_account.py` fails if `urllib.request` appears in any other file.
3. **No runtime dependencies** for the Python package. It runs on the standard library so that `uvx agentplay` starts instantly and installs cleanly everywhere. Dev and test dependencies are fine.
4. **Keep internal references out.** `make check` runs `scripts/check_clean.py`, which rejects ticket ids, private links and credential shapes; CI runs it with `--strict` so a checkout without git cannot skip the guard.

## Setup

```bash
make setup        # python/.venv (pytest, ruff, jsonschema, coverage) + viewer/node_modules (corepack pnpm --frozen-lockfile)
make lint test    # code-only checks: ruff + tsc + pytest/vitest + E2E helper tests
make check        # lint + tests + strict hygiene guard + final context-ledger gate (CI adds coverage gates, a benchmark and E2E)
```

**On Windows**, `make` works under Git Bash or MSYS2, or in WSL. Without `make`, follow the PowerShell steps under "Windows" in the [README](README.md#install). To run the Python tests directly:

```powershell
cd python
.venv\Scripts\python -m pytest -q
```

Notes on `make setup` and `make check`:

- `make setup` runs `pip install -e "python[dev]" "coverage[toml]>=7.18.0"`; `coverage[toml]>=7.18.0` is declared in both the `python[dev]` extra (`[project.optional-dependencies].dev`, kept in sync in `python/uv.lock`) and the PEP 735 `[dependency-groups].dev` group (installed by default `uv sync`). It installs viewer dependencies with `corepack pnpm install --frozen-lockfile` via the Makefile `PNPM` variable (default `corepack pnpm`); override with `make PNPM=pnpm ...` when corepack is unavailable.
- Context ledger gates: `make check` and the CI `push` (`main`) jobs run `python scripts/context_gate.py check --repo . --final`, which passes only when every task in `docs/context/LEDGER.json` is `done` or `deferred`. CI on `pull_request` instead runs the non-final `python scripts/context_gate.py check --repo .` (still validating the ledger schema, task fields and that `LEDGER.md` is in sync with `LEDGER.json`), so an external PR is not blocked by maintainer tasks that are legitimately `in_progress`. For external code-only PRs locally, `make lint test` plus `python3 scripts/check_clean.py --strict` (and `python3 scripts/context_gate.py check --repo .` for non-final ledger consistency) is enough. `docs/context/` and `AGENTS.md` are maintainer/agent session-continuity files — do not edit them in an unrelated code PR.

Python code lives in `python/src/agentplay`, and its tests are in `python/tests`, with parser tests in `python/tests/core`. The viewer lives in `viewer/`; see [viewer/README.md](viewer/README.md). For the full tracked directory tree, per-module responsibilities and every command, see [docs/layout.md](docs/layout.md).

Performance baselines run in CI and locally: `python3 scripts/benchmark.py --check` times synthetic 600-turn Claude Code and Codex sessions; the viewer's 3000-event model/layout baseline lives in `viewer/src/core/perf.test.ts` and runs with `pnpm test`.

Coverage gates run in CI: `coverage run -m pytest` in `python/` (77% line floor) and `pnpm run test:coverage` in `viewer/` (92/80/90/93 floors). The real-browser smoke test is `pnpm e2e` in `viewer/` and needs a synced bundle (`pnpm run build:bundled`, `make viewer`, or the one-shot `pnpm run e2e:full` from a clean checkout) plus `python/.venv`. Smoke preflight refuses to run when the bundled copy differs from `viewer/dist`.

## Adding an agent

A parser turns one agent's transcript into the shared span shape: a root Session span, one Turn span per turn, and one tool span per tool call. Everything downstream (the builder, the viewer) then works without further changes.

1. **Get real transcripts.** Use two or three real sessions from the agent, and include one with a failed tool call if you can. Strip personal content before committing them as fixtures — `python scripts/sanitize_fixture.py --agent <agent_id> --input <explicit file or dir> --out <dir>` scrubs home paths, non-example emails, tokens and private keys and writes a `manifest.json` (never run it against whole home directories you do not intend to read). Keep fixtures small. If adding contract-style synthetic replay fixtures, place them under `python/tests/contract_fixtures/` with its `manifest.json` (do not drop manifest files into `python/tests/fixtures/`, which is globbed by `test_fixtures.py`).
2. **Write the parser** as `python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/<agent>.py`, exposing `parse_<agent>(data, trace_id, user_id=None, project_name=None) -> (TraceData, list[SpanData])`. [`codex.py`](python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/codex.py) is a good one to copy. Map the agent's tool names onto the canonical taxonomy in [`tool_taxonomy.py`](python/src/agentplay/_core/ingestion/coding_agent/tool_taxonomy.py) so that reads, edits and shell calls are classified correctly.
3. **Register it in the parser/index layer:**
   - add a value to `AgentType` and a sniffing rule to `detect_agent` in `parsers/base.py` — **order matters**: earlier broad rules can claim your format and return an existing `AgentType`, which the indexer then silently drops as `different_agent`;
   - register it in `parsers/__init__.py` (add the name to `__all__` and add its branch in the PEP 562 lazy `__getattr__` facade so submodule imports never loop through the package init) and import the function in `source.py`, adding the agent-to-parser entry to the module-level `_PARSER_BY_AGENT` mapping (a missing entry raises `NoParserError` at runtime and is counted as skip reason `no_parser`, not silent `no messages`);
   - add the home attribute to `_LOCAL_HOME_ATTRS` and the explicit `*_homes` parameter to `LocalSource.__init__` in `source.py` (in addition to the walker below).
4. **If the agent stores sessions in a database** rather than files, add a decoder module to the [`materialize/`](python/src/agentplay/materialize) package (one module per agent, following [`_opencode.py`](python/src/agentplay/materialize/_opencode.py)) and re-export its `find_*_candidates` finder from `__init__.py`. It must write one NDJSON transcript per session into the cache. Copy a live WAL-mode database together with its `-wal`/`-shm` files to a temporary directory and open the copy with `mode=ro` **without** `immutable=1` (`_opencode.py` does this so uncheckpointed WAL rows are not missed); static snapshots may be opened `mode=ro`. Also add an `AgentKind` value in `materialize/_common.py`, re-export the `find_*_candidates` finder in `materialize/__init__.py` (`__all__` plus its PEP 562 `__getattr__` branch so submodule imports do not loop through package init), and add a `_MaterializeSpec` row to the declarative table **`discover._MATERIALIZE_SPECS`** in `discover.py` — `discover.materialize_all` and `discover._cache_dirs` are both generated from this table (no `if` ladders to hand-edit). Also add a `(kwarg, label, raw_attr, use_cache)` row in `discover._LS_HOME_SOURCES` with `use_cache=True` and `raw_attr=None` if it only reads decoded cache dirs, so `local_source()` receives the decoded cache paths. Where practical, clean stale per-session NDJSON files for sessions deleted from the source DB (Trae and OpenCode currently prune orphans via `prune_orphan_jsonl`; OpenCode also keeps a WAL-aware stamp and cross-process lock — leaving orphans makes deleted sessions keep reappearing).
5. **Tell discovery where it lives.** Home lists are table-driven so a new agent cannot be silently omitted from one parallel list:
   - add the `<field>` list field to `Homes` and its default / `AGENTPLAY_<AGENT>_HOMES` override in `Homes.default()` in [`discover.py`](python/src/agentplay/discover.py), and add `("<field>", "<agent-label>")` to `_AGENT_HOME_FIELDS` (this single table drives `AGENTS` and `Homes.present()`);
   - add the `<ls_kwarg>` `*_homes` keyword parameter to `LocalSource.__init__` and its name to `_LOCAL_HOME_ATTRS` in `source.py` (optional params are assigned in one loop; keep the explicit signature for keyword compatibility), and add a row to `_LS_HOME_SOURCES` in `discover.py` describing whether `local_source()` feeds it raw `Homes` dirs, decoded cache dirs, or both;
   - add an indexer method `_index_<agent>_file` to `_LocalIndexersMixin` in `_indexers.py` and a corresponding entry in the ordered `walks` table inside `LocalSource._build_index()` (`source.py` — keep the declared walk order stable), register the parser in `_PARSER_BY_AGENT` in `source.py`, and update the agent tables in the README;
   - `test_agent_home_tables_cover_all_homes_fields_and_local_source_params` asserts set equality between `Homes` fields, `_AGENT_HOME_FIELDS`, `LocalSource` `*_homes` signature params and the **first column** of `_LS_HOME_SOURCES`. Additional guards in `tests/test_remediation_t21_fixes.py` check that module-level `_PARSER_BY_AGENT` covers every `AgentType`, that `_build_index()` walks every `_LOCAL_HOME_ATTRS` attribute, and that non-null `_LS_HOME_SOURCES` `raw_attr` values match the row's `Homes` field and label. Still verify yourself (guards cannot prove these statically): `detect_agent` rule-order routing on your real fixtures, and the DB-specific `materialize_all`/`_cache_dirs` ladders above. Additional guards in `tests/test_remediation_m_source_pipeline.py` verify `_MATERIALIZE_SPECS` alignment and `detect_agent` routing, and `tests/test_remediation_t28_imports.py` enforces zero module import cycles and the mixin method signatures. Missing a parser at runtime logs a warning naming the session and records skip reason `no_parser`.
6. **Test it end to end, not only at the parser.** Add parser tests in `python/tests/core/` **and** an integration test that runs `detect_agent` on your fixture (expecting your own `AgentType`) and builds through `LocalSource` / `pipeline.build_all` into a map validated by `schema/agentplay-v1.schema.json`. Assert on map-level `totals.errors`, `errClass`, `outcome` and event kinds (unit tests on span attributes alone can pass while the span-to-map bridge drops errors or outcomes — see [docs/architecture-and-beta-review.md](docs/architecture-and-beta-review.md)). Also add one test that asserts no transcript free text appears in the map (see `test_builder_never_leaks_free_text`). Keep golden `content_hash` changes reviewable: run `tests/test_map_contenthash_baseline.py` and inspect which goldens moved and why.

## Changing the format

`agentplay/v1` only grows:

- add fields, never rename or repurpose one;
- update [docs/format.md](docs/format.md), [schema/agentplay-v1.schema.json](schema/agentplay-v1.schema.json) and the viewer's zod schema (`viewer/src/core/schema.ts`) in the same PR;
- keep new fields optional for readers, since older maps will not have them.

## Pull requests

- Keep each PR to one change, and include tests.
- Run `make lint test` and `python3 scripts/check_clean.py --strict` before pushing (or `make check` if the context ledger is all `done`/`deferred` so the final ledger gate passes).
- For UI changes, attach before and after screenshots in light and dark (`pnpm screenshots` in `viewer/`).
- By contributing, you agree that your contribution is licensed under the Apache License 2.0.

## Releasing

Maintainers: see [docs/RELEASING.md](docs/RELEASING.md) for the release steps.

## Code of conduct

Participation in this project is governed by the [Code of Conduct](CODE_OF_CONDUCT.md).
