# Releasing

This checkout carries both `.github/workflows/ci.yml` (pull-request / branch CI)
and `.github/workflows/release.yml` (tag-driven `v*` release with PyPI trusted
publishing). The notes below describe those files as they exist here.

## Build prerequisites (verify before building locally)

`python/src/agentplay/viewer/` is **gitignored** and hatchling `artifacts` only includes it when the directory already exists on disk. Hatch does **not** build the viewer, so running `pip wheel .` / `uv build` / `python -m build` on a clean checkout that has not built the viewer can silently produce a wheel without the UI (`agentplay view` then serves a 404 JSON on `/`). Before building any wheel or sdist locally:

```bash
cd viewer
corepack pnpm install --frozen-lockfile
corepack pnpm run build:bundled   # tsc + vite build + licenses + verified byte-identical sync into python/src/agentplay/viewer
cd ..
python scripts/verify_package_bundle.py --check-bundled   # hard exit 1 if index.html / licenses / JS assets are missing
```

`scripts/verify_package_bundle.py` also validates archive contents (`--wheel` / `--sdist`) and runs a real `GET /` HTTP smoke against an isolated install (`--smoke-installed`).

## External one-time setup (maintainer, on GitHub / PyPI — not done by local commits)

These items live in external account settings and cannot be completed by files in this repository:

1. **PyPI project & Trusted Publisher** (`https://pypi.org`):
   - Confirm the `agentplay` project name is controlled by Entelligence before announcing `uvx agentplay` (supply-chain check).
   - Under the PyPI project's **Settings → Publishing** (or **Add a new pending publisher** before first publish), register a GitHub OIDC publisher with values matching this workflow:
     - PyPI Project Name: `agentplay`
     - Owner: `Entelligence-AI` (must be the GitHub owner of the repository that runs `release.yml`)
     - Repository name: `agentplay` (must be the repository name that runs `release.yml`)
     - Workflow name: `release.yml`
     - Environment name: `pypi`
   - Enable **2FA** (required) on all maintainer PyPI accounts.
2. **GitHub `pypi` environment & tag protection**:
   - In the releasing repository on GitHub: **Settings → Environments → New environment** named `pypi`, add **Required reviewers** (maintainer approval). The `pypi` job waits for that approval before publishing and downloads the already-tested `dist` artifact (nothing is rebuilt).
   - In **Settings → Rules → Rulesets** (or tag protection rules), protect `v*` tags so only authorized maintainers can create them.
3. **GitHub repository security & required checks**:
   - **Settings → Security**: enable Dependabot alerts and Dependabot security updates (`.github/dependabot.yml` is included for `pip` in `/python`, `npm` in `/viewer` and `github-actions` at `/`; it does not itself toggle the account-level alert switches) and Private vulnerability reporting (see `SECURITY.md`).
   - Update branch-protection / ruleset **required status checks** to match the current `ci.yml` jobs (`lint + test + build (ubuntu)`, `lint + python & viewer tests (windows)`, the four `python … pytest` checks from the `python-versions` matrix for Python 3.11–3.14, and `lint + test + viewer build (macos)`). If an older `python 3.11 compatibility floor` check name is listed, replace it with the matrix check names so merges neither hang forever pending nor bypass tests.
   - CI trigger policy: `ci.yml` triggers on pushes to any branch, on `pull_request`, and on manual `workflow_dispatch`, so tests can be run on a test branch in GitHub Actions without pushing to `main`. `ops-audit.yml` runs the online/ops audit in GitHub Actions on pushes to any branch, on a weekly schedule, or on `workflow_dispatch` (`strict`, `smoke_pypi_wheel` inputs) and writes its report to the run summary; push and schedule runs always pass `--strict` (exit 1 on objective check failures).
- Ledger gate policy: local `make check`, `main` branch push CI, and release tag CI run `context_gate.py check --repo . --final`; `pull_request` CI and non-`main` branch push / `workflow_dispatch` CI run the non-`--final` `context_gate.py check --repo .` consistency/sync check so an external PR or test branch is not blocked by unrelated in-progress ledger tasks. A release tag must still point at a commit whose ledger is all `done` (enforced by `release.yml` `checks`).

### Pinning third-party Actions to commit SHAs (online step)

Workflows currently reference official moving major tags (`actions/checkout@v4`, `astral-sh/setup-uv@v5`, `actions/setup-node@v4`, `pnpm/action-setup@v4`, `actions/upload-artifact@v4`, `actions/download-artifact@v4`) with top-level `permissions: contents: read`. Pinning to full commit SHAs requires looking up the current SHA of each tag online — never hardcode an unverified SHA offline. To pin with verified SHAs on a networked maintainer machine:

```bash
for spec in actions/checkout:v4 astral-sh/setup-uv:v5 actions/setup-node:v4 pnpm/action-setup:v4 actions/upload-artifact:v4 actions/download-artifact:v4; do
  repo=${spec%%:*}; tag=${spec##*:}
  echo "$repo ($tag): $(gh api "repos/$repo/commits/refs/tags/$tag" --jq .sha)"
done
```

Replace each `uses:` ref with `<owner>/<repo>@<full-sha> # <tag>` and re-run CI.

## Cutting a release

1. Bump and sync all package version fields together:
   - `python/pyproject.toml` → `project.version`
   - `python/src/agentplay/__init__.py` → `__version__`
   - `viewer/package.json` → `version` (`private: true`, never published to npm, kept equal by release check)
   - `python/uv.lock` → run `uv lock` (or update offline consistently) so the `agentplay` package entry in the lockfile also has the new version and `uv sync --frozen` stays valid.

   For a rehearsal / pre-release use a PEP 440 pre-release version, e.g. `0.3.0b1` with tag `v0.3.0b1`.
2. Open a PR to `main`, get CI green, merge, and make sure the context ledger on `main` has all tasks `done` (`python scripts/context_gate.py check --repo . --final`). Tag-driven `release.yml` runs `checks` which enforces this `--final` gate.
3. From an up-to-date local `main`, tag and push **only that tag**:

   ```bash
   git tag vX.Y.Z
   git push origin vX.Y.Z    # never `git push --tags`
   ```

4. What `release.yml` runs on `v*`:
   - `checks` (job name `release gates`): verifies the `v…` tag matches `pyproject.toml`, `__version__`, `uv.lock` and `viewer/package.json`; runs ruff, Python coverage pytest + 77% report gate, `benchmark.py --check`, viewer typecheck and coverage gates, installs Chromium **before** browser-dependent node-helper tests, runs `test:node-helpers`, builds and byte-compares the bundled viewer (`diff -r`), runs the real Chromium E2E smoke, `check_clean.py --strict` and `context_gate.py check --repo . --final`.
   - `package` (job name `build, verify and smoke distributions`, `needs: checks`): in a clean checkout builds `build:bundled`, verifies `diff -r` and `--check-bundled`, runs `uv build`, checks both wheel and sdist archives with `verify_package_bundle.py --wheel … --sdist …`, installs the built wheel into an isolated venv and runs `--smoke-installed` (`GET /` must return 200 `text/html`), **rebuilds a wheel from the `.tar.gz` sdist** (`uv build --wheel`) and verifies that sdist-derived wheel also carries the exact same set of `agentplay/viewer/` files as the direct wheel, stages exactly one `.whl` + one `.tar.gz` and uploads the `dist` artifact.
   - `pypi` (job name `publish to PyPI (trusted publishing)`, `needs: package`, `environment: pypi`): waits for maintainer environment approval, downloads the tested `dist` artifact (does not rebuild), verifies it contains exactly one `.whl` and one `.tar.gz`, and runs `uv publish --trusted-publishing automatic dist/*.whl dist/*.tar.gz` with GitHub OIDC and default PEP 740 attestations.
5. After publishing (or in a pre-release rehearsal such as `v0.3.0b1`), on a clean networked machine verify:
   - PyPI project page shows PEP 740 provenance / attestations for the new files.
   - `uvx --from agentplay==<version> agentplay --version` and a clean `uvx` run open a viewer that serves the UI (`GET /` returns HTML, not 404 JSON). Alternatively download the wheel with `pip download` and run `python scripts/verify_package_bundle.py --wheel <downloaded.whl>` plus an isolated install smoke.

## Notes on CI, hygiene and docs

- `.github/workflows/ci.yml` **does** build `build:bundled`, check the bundle with `verify_package_bundle.py --check-bundled`, build wheel and sdist with `uv build`, verify both archives and install the wheel into an isolated venv for HTTP smoke. The sdist `include` list bundles `tests/` without `schema/`/`docs/`/`scripts/`: tests that depend on repo-root scripts skip gracefully when unpacked from sdist (e.g. `test_context_gate.py` checks `is_file()`), but running the full developer test suite is supported from a git checkout, not from an unpacked sdist.
- Python coverage gate in `pyproject.toml` is `fail_under = 77`; viewer coverage gates are 92/80/90/93.
- `agentplay` email signup is disabled by default (opt-in); see `docs/signup-endpoint.md` for opt-in, local testing and external endpoint compliance requirements before enabling signup for a public release.
