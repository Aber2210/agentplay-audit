# Releasing

> Note: this checkout carries only `.github/workflows/ci.yml`. The tag-driven
> `release.yml` workflow described below lives in the canonical
> [Entelligence-AI/agentplay](https://github.com/Entelligence-AI/agentplay)
> repository; a mirror without it should run the `ci.yml` checks and build or
> publish the wheel manually.

## Build prerequisites (verify before publishing)

`python/src/agentplay/viewer/` is **gitignored** and hatchling `artifacts` only includes it when the directory already exists on disk. Hatch does **not** build the viewer, so running `pip wheel .` / `python -m build` on a clean checkout that has not built the viewer can silently produce a wheel without the UI (`agentplay view` then serves a 404 JSON on `/` and still opens the browser). Before building any wheel or sdist locally:

```bash
cd viewer
corepack pnpm install --frozen-lockfile
corepack pnpm run build:bundled   # tsc + vite build + licenses + verified byte-identical sync into python/src/agentplay/viewer
cd ..
python - <<'PY'
from pathlib import Path
v = Path('python/src/agentplay/viewer')
assert (v / 'index.html').is_file() and (v / 'THIRD_PARTY_LICENSES.txt').is_file(), 'viewer not bundled'
PY
```

## Cutting a release

1. Bump the version in both `python/pyproject.toml` and `python/src/agentplay/__init__.py`.
2. Merge to `main`, then tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. Pushing the tag starts `release.yml` (it triggers on tags matching `v*`). It first checks that the tag, `pyproject.toml` and `__version__` agree.
4. It then runs the full CI workflow, the same checks as every PR. Its `package` job builds the viewer (which also writes `THIRD_PARTY_LICENSES.txt`), builds the wheel and sdist, smoke-tests both, and uploads them as the `dist` artifact.
5. The `pypi` job waits for a maintainer to approve the `pypi` environment. Once approved, it downloads that `dist` artifact (nothing is rebuilt) and publishes it to PyPI with attestations through trusted publishing.

Also note:

- After building, inspect the wheel contents (`unzip -l` or `zipfile`) for `agentplay/viewer/index.html`, `agentplay/viewer/THIRD_PARTY_LICENSES.txt` and `assets/*.js`, and install the wheel into an isolated venv to smoke-test `GET /` returning 200 HTML. The `ci.yml` in this checkout does **not** currently build or install a wheel (it runs editable `agentplay --version` only), and the sdist `include` list bundles `tests/` without `schema/`/`docs/`/`scripts/` (so running pytest inside an unpacked sdist is not supported and fails on tests that expect repo-root paths).
- `make check` and `ci.yml` run `context_gate.py check --repo . --final`; make sure ledger tasks are all `done`/`deferred` on a release commit.
- Keep `python/pyproject.toml`, `python/src/agentplay/__init__.py` and `uv.lock` versions in sync (and update `uv.lock` via `uv lock` if dependency metadata changed; `viewer/package.json` is `private: true` and not published to npm). For the full release-readiness review see [architecture-and-beta-review.md](architecture-and-beta-review.md).

Push only the tag you are releasing (`git push origin vX.Y.Z`, never `git push --tags`).
