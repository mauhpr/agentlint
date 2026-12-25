# AgentLint release process

This repo publishes the `agentlint` Python package to PyPI from GitHub Actions.
Do not publish from a local machine.

## Release owner checklist

1. Merge all required product/API/dashboard dependencies first.
   - If the release depends on AgentChute server behavior, merge and deploy
     AgentChute before publishing AgentLint.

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
   uv run pytest -q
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

4. Open the PR and wait for required GitHub checks.
   - Python matrix must pass.
   - Codecov patch must pass.
   - Resolve conflicts by merging `origin/main` into the release branch.

5. Merge the PR into `main`.

6. Create the GitHub Release from the final `main` commit.

   ```bash
   git fetch origin main --tags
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
   uv tool install --upgrade --reinstall agentlint
   agentlint --version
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
