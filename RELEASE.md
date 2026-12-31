# AgentLint release process

This repo publishes the `agentlint` Python package to PyPI from GitHub Actions.
Do not publish from a local machine.

## Release owner checklist

1. Check the local execution boundary, cached policy compatibility and migration notes.
   The Python package and plugin must work without a server or model.

2. Prepare a release PR from a branch like `release/vX.Y.Z-description`.
   Update these files together:
   - `pyproject.toml`
   - `src/agentlint/__init__.py`
   - `uv.lock`
   - `CHANGELOG.md`

3. Run local verification before opening or updating the PR.

   ```bash
   uv lock --check
   uv sync --extra dev --frozen
   uv run ruff format --check .
   uv run ruff check .
   uv run pytest -q --cov=agentlint --cov-report=term-missing
   uv build
   uv run --frozen python scripts/verify_wheel.py dist/*.whl
   uv venv --seed .release-wheel-venv
   uv pip install --python .release-wheel-venv/bin/python dist/*.whl
   .release-wheel-venv/bin/agentlint --version
   ```

   Use a clean distribution directory containing just this release. Run the
   full test suite and the wheel check. The latter installs the wheel with
   locked test dependencies into a temporary Python 3.14 environment and runs
   pack, policy and adapter tests with the checkout removed from the import path.

   Run the [regression and timing gates](docs/performance.md) before tagging.
   Include the coverage result, browser and adapter controls, measured p95
   and reference version in the release evidence. Check these locally on
   the release source and repeat them if the implementation changes.

   - Keep coverage at or above the configured floor. Verify the installed wheel
     handles valid, denied and incomplete proposals. Run the full suite on
     Linux and macOS for changes to process or network isolation.
   - Re-render the synthetic browser fixtures with
     `node tests/rendering/oracle.cjs --check`. Review unexpected differences
     using safe and dangerous controls before accepting a recording update.
   - Run `scripts/benchmark_hooks.py --check` with both engines and resolvers
     on the reference host. Investigate any over-budget row. Report all failed
     measurements when repeating a run under corrected conditions.

4. Open the PR and wait for required GitHub checks.
   - Python matrix must pass.
   - Codecov patch must pass.
   - Resolve conflicts by merging `origin/main` into the release branch.

5. Merge the PR into `main`.

6. Create the GitHub Release from the final `main` commit.

   ```bash
   git fetch --no-tags origin main
   TARGET_SHA="$(git rev-parse origin/main)"
   gh release create vX.Y.Z \
     --target "$TARGET_SHA" \
     --title "AgentLint vX.Y.Z" \
     --notes-file /path/to/release-notes.md
   ```

7. Let GitHub Actions publish to PyPI.
   - The workflow is `.github/workflows/publish.yml`.
   - It runs on `release.published`.
   - It builds with `uv build`.
   - It publishes with trusted publishing through `pypa/gh-action-pypi-publish`.

   Check it with:

   ```bash
   gh run list --limit 5
   ```

8. Verify the package after the publish workflow succeeds.

   ```bash
   uv venv .release-published-venv
   uv pip install --refresh-package agentlint --python .release-published-venv/bin/python 'agentlint==X.Y.Z'
   .release-published-venv/bin/agentlint --version
   ```

   Expected output:

   ```text
   agentlint X.Y.Z
   ```

9. Bump the Claude Code plugin in
   [mauhpr/agentlint-plugin](https://github.com/mauhpr/agentlint-plugin).
   - Follow that repository's `RELEASE.md`: update the version in
     `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`,
     `README.md` and `CHANGELOG.md`.
   - Plugin CI installs the exact AgentLint version from PyPI
     (`uv tool install "agentlint==X.Y.Z"`). For about 10 minutes after a
     publish, uv's index cache may not see the new version yet; if the install
     step cannot find the version, wait and re-run the job.

## Important rules

- Do not run `uv publish` locally. PyPI credentials are intentionally owned by
  GitHub trusted publishing.
- Do not move an already published release tag. If a release is wrong after
  publishing, create a follow-up patch version.
- Keep release notes focused on user-visible behavior, fixes, and migration
  notes.
- Always release AgentLint first, verify PyPI, then release the plugin.
