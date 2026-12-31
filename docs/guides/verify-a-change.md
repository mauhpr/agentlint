# Verify a staged change

Try AgentLint's evidence checks in a temporary Git repository. You will see
a missing test, a matching result and an edit that makes the result stale.
No agent, remote repository, model, hosted job or third-party test runner
is required. Use Git, Python 3.11+, an installed AgentLint and a POSIX shell
on a [supported system](../offline.md).

## Create the fixture

Run the following blocks in order in one fresh shell. The first creates
a temporary directory, prints its path and makes one local commit there. Stop on
any error. If you use a workspace policy, it still applies.

```bash
demo=$(mktemp -d) && cd "${demo:?}" || exit 1
pwd
git init -q
mkdir catalog
cat > agentlint.yml <<'YAML'
projects:
  catalog/: {}
evidence:
  suites:
    - command: &tests python3 -B -m unittest discover -s catalog
      projects: [catalog]
  requirements:
    - name: catalog-tests
      paths: ["catalog/*"]
      commands: [*tests]
YAML
cat > catalog/items.py <<'PY'
def available(quantity):
    return quantity > 0
PY
cat > catalog/test_items.py <<'PY'
import unittest
from items import available


class StockTest(unittest.TestCase):
    def test_availability(self):
        self.assertFalse(available(0))
        self.assertTrue(available(1))
PY
git add agentlint.yml catalog
git -c user.name=Example -c user.email=example@example.invalid commit -qm "Add catalog"
```

## Stage one edit

```bash
printf '\n# Quantities are whole numbers.\n' >> catalog/items.py
git add catalog/items.py
agentlint impact --staged
```

Expect `Local evidence · incomplete` and `catalog-tests · outstanding`.
The preview reads Git and local evidence. It never starts the suite.

The preview can also say `Expected CI unknown` and `Scan unavailable`.
This fixture provides neither a CI forecast nor a separate scan report.

## Record the result

```bash
agentlint verify -- python3 -B -m unittest discover -s catalog
agentlint evidence --explain
agentlint impact --staged
```

Look for `Ran 1 test`, `OK` and `Local evidence · matched`. The command after `--`
matches the declared suite exactly. The `-B` flag keeps Python from
creating bytecode inside the project.

## Change the input

```bash
printf '# Negative values are unavailable.\n' >> catalog/items.py
git add catalog/items.py
agentlint impact --staged
agentlint evidence --explain
```

The result now shows `changed_inputs` and `Local evidence · incomplete`.
The earlier pass is still visible, but it no longer covers the current files. Run the exact verification
command again to refresh it. A match covers the configured checks only.
See [change impact](../impact.md) for multiple components, shared inputs
and review requirements.

When finished, close this shell and remove only the temporary directory
printed in the first step. The local receipt store retains the run history.
