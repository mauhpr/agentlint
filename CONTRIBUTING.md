# Contributing to AgentLint

## Code of Conduct

By participating, you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).
Report conduct concerns privately using the contact method documented there.

## First time here?

1. Fork and clone the repository.
2. Install and run the tests (see [Development setup](#development-setup)).
   Everything should pass.
3. Read a small rule. `src/agentlint/packs/universal/no_env_commit.py` shows the
   full pattern: class attributes, `evaluate()`, and handling of both file
   tools and shell commands.
4. Add a test case for an existing rule, for example in
   `tests/packs/test_universal_pre.py`.
5. Run the full checks again.

Then pick an issue or propose a new rule.

## Development setup

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/mauhpr/agentlint.git
cd agentlint
uv sync --extra dev
```

## Checks

CI runs these on every PR. Run them before pushing:

```bash
uv run ruff format --check .
uv run ruff check .
uv run pytest -q
```

Use `uv run ruff format .` to apply formatting. For a coverage report:

```bash
uv run pytest --cov=agentlint --cov-report=term-missing
```

Coverage must stay at or above 95% (`fail_under` in `pyproject.toml`).

## Code style

- Python 3.11+ with `from __future__ import annotations`.
- Type hints on function signatures.
- Docstrings on public classes and functions.
- `ruff` formatting and linting are required; configuration is in
  `pyproject.toml`.

## Adding a rule

1. Create `src/agentlint/packs/<pack>/<rule_name>.py`.
2. Subclass `Rule` from `agentlint.models`.
3. Set `id`, `description`, `severity`, `events` and `pack`.
4. Implement `evaluate(self, context: RuleContext) -> list[Violation]`.
5. Add an instance to the pack's `RULES` list in its `__init__.py`.
6. Add tests in `tests/packs/`.
7. Document it in `docs/rules.md` (see [Documentation](#documentation)).

### Choosing the event

| Event | Use when |
|-------|----------|
| `PRE_TOOL_USE` | You need to **block** an action before it happens |
| `POST_TOOL_USE` | You need to **analyze** file content after a write or edit |
| `USER_PROMPT_SUBMIT` | You need to check the user's prompt |
| `SUB_AGENT_START` | You need to inject context into a starting subagent |
| `SUB_AGENT_STOP` | You need to audit a finished subagent |
| `STOP` | You need to report session-level results or scan changed files |

See [docs/custom-rules.md](docs/custom-rules.md#events) for all events and the
`RuleContext` fields.

### Rule guidelines

- Keep rules fast (under 10 ms per evaluation).
- Return an empty list to pass, a list of `Violation` to fail.
- Read options with `get_rule_setting(context.config, self.id, key, default)`
  to honor per-rule values, including `false` and empty lists, before global ones.
- Use `context.proposed_content` for full-file analysis. Use
  `context.content_or_fragment` only when a partial edit is meaningful.
  Python rules should share `context.analysis.python_tree` and report partial or
  skipped analysis when parsing fails.
- Add a case to `tests/packs/test_contracts.py`. Each rule needs a violation
  and a similar valid input. The suite checks rule selection, disabled and
  unsupported events, and parity between full writes and deterministic edits.
  Add focused tests for exact locations, decisions and incomplete analysis.
- Avoid I/O in `PreToolUse` rules; they are on the critical path.
- Use `session_state` for state across calls.
- Built-in rules match Claude Code tool names (`Bash`, `Write`, `Edit`). Test
  with payloads from the agents you claim to support.

## Adding a pack

1. Create `src/agentlint/packs/<pack_name>/`.
2. Add `__init__.py` with a `RULES` list.
3. Register it in `PACK_MODULES` in `src/agentlint/packs/__init__.py`.
4. Update auto-detection in `src/agentlint/detector.py` if applicable.
5. Add it to `PACK_ORDER` and `PACK_ACTIVATION` in `scripts/gen_docs.py`.
6. Add tests in `tests/packs/`.

## Adding an agent

Follow [docs/custom-adapters.md](docs/custom-adapters.md). An adapter has to be
registered in several places; the page lists all of them.

## Documentation

User docs live in [`docs/`](docs/README.md). `tests/test_docs.py` enforces:

- `docs/rules.md` has a section headed `` ### `<rule-id>` `` for every
  built-in rule.
- The generated parts of `docs/rules.md` (pack tables) and `docs/cli.md` are
  current. Regenerate them after changing rules or CLI commands:

  ```bash
  uv run python scripts/gen_docs.py
  ```

- Relative links and `#anchors` in every Markdown file resolve.

Update the docs in the same PR as the behavior change, and add an entry to
`CHANGELOG.md`.

Choose the right home for the change:

- The root README explains the product and routes a first-time user to setup. Use absolute published URLs there so links work on GitHub and PyPI.
- `docs/quickstart.md` takes a user through installation, observation, a first check, and a useful correction.
- `docs/guides/` solves one concrete task. Include prerequisites, the change to make, the expected outcome, and a link to the owning reference.
- `docs/coverage.md` owns the overview of integration and enforcement boundaries. Each agent page owns its precise tool matchers and response protocol.
- `docs/rules.md` owns rule behavior. Preserve generated blocks and existing rule anchors; add examples and explain defaults outside generated sections.

For a rule example, state the pack, event and default severity, show what triggers it, and show a correction or legitimate alternative. Distinguish warnings from blocks and post-tool feedback from prevention. Use synthetic data, never real credentials. Do not add host-version, speed, or detection guarantees without evidence.

Add new user-facing pages to `mkdocs.yml` and `docs/llms.txt`. Keep planning artifacts out of version control; `docs/plans/` is ignored and excluded from the public site. Keep `docs/cli.md` generated; task walkthroughs belong in guides rather than edits to generated help text.

### Preview the documentation site

The [documentation site](https://mauhpr.github.io/agentlint/) uses MkDocs Material.
Its dependencies are isolated from the Python package and hash-locked:

```bash
uv venv --python 3.13 .docs-venv
uv pip sync --python .docs-venv/bin/python --require-hashes requirements-docs.txt
.docs-venv/bin/mkdocs build --strict
.docs-venv/bin/mkdocs serve
```

When changing documentation dependencies, update `requirements-docs.in`, then
regenerate the lock:

```bash
uv pip compile --universal --python-version 3.13 --generate-hashes --output-file requirements-docs.txt requirements-docs.in
```

The Documentation workflow builds pull requests with strict link validation.
Only builds from `main` deploy to GitHub Pages. Generated `site/` output and the
local docs environment are not committed. The editorial font in `docs/assets/`
is self-hosted under its included SIL Open Font License.

## Pull requests

- One feature or fix per PR.
- Include tests for new code.
- Update docs and `CHANGELOG.md` if behavior changes.
- Keep commits focused.

Maintainers: the release process is in [RELEASE.md](RELEASE.md).
