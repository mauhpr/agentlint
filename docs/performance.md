# Hook performance and regression testing

AgentLint runs locally without inference or network waits. Starting Python,
reading a policy, inspecting files and updating a session all take time.
Count the time from launching the installed command to receiving its answer.

## What a release must pass

Compare the candidate with the reference on the same idle host. Run at
least 30 samples for every combination of project size, action and session
state. Check every row independently. The slowest cases cannot disappear
into an average.

| Timed action | Expected behavior | Maximum p95 on the reference host |
| --- | --- | --- |
| Codex read | Accept a status query | 250 ms |
| Claude write | Accept a TSX proposal with an empty state | 250 ms |
| Claude denial | Reject a file copy under the security pack | 250 ms |
| Passive observation | Record a completed tool event | 200 ms |
| Passive observation through the plugin | Resolve the installed engine and record the event | 200 ms |

For each row the candidate p95 must also stay within the larger of
20 milliseconds or 20 percent of the reference p95. For example, a
100 ms reference allows 120 ms, while a 240 ms reference for a guard
still has a 250 ms ceiling.

The reference host uses an Apple M3 Ultra, macOS 27.0.1, Python 3.14.5 and
Git 2.50.1. The figures describe these fixtures and this hardware.
Slower storage, a busy host, additional packs, complex Git configuration
and user checks can all change the result. An external check can take
longer than an entire built-in evaluation. Keep slow verification in
[CI](ci.md) or run it explicitly with [verify](impact.md).

## AgentLint 3.0.1 measurements

The [3.0.1 release review](https://github.com/mauhpr/agentlint/pull/111)
compared 2.18.4 and 3.0.1 on the same reference Mac. Across 4,000 launches,
all 20 final p95 comparisons passed. The table gives the range of medians
and the largest tail values across the four fixture combinations for each
action, in milliseconds. These are measured results for this run.

| Operation | 2.18.4 median | 3.0.1 median | 2.18.4 slowest p95 | 3.0.1 slowest p95 | 3.0.1 slowest p99 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Codex read | 150.06–178.32 | 140.53–158.49 | 204.53 | 192.50 | 226.94 |
| Claude write | 151.56–179.05 | 144.34–161.39 | 207.28 | 176.51 | 240.62 |
| Claude denial | 149.65–177.85 | 141.56–158.48 | 211.56 | 176.62 | 183.30 |
| Passive observation | 116.71–120.00 | 95.15–98.39 | 134.73 | 117.33 | 185.16 |
| Observation via plugin | 222.82–229.02 | 106.61–109.96 | 273.56 | 124.52 | 162.52 |

The plugin observation measurement includes its executable resolver. It
uses a single observation call. The figures include process startup and
show why a local hook still needs a realistic timeout.

## AgentLint 3.0.0 measurements

We measured 4,000 process launches on the reference Mac. Each table row covers four combinations of fixture size and session state. The median columns show the range for each version. The p95 and p99 columns show the largest value among those combinations. Times are in milliseconds.

| Operation | 2.18.4 median | 3.0.0 median | 2.18.4 slowest p95 | 3.0.0 slowest p95 | 3.0.0 slowest p99 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Codex read | 138.72–177.03 | 131.45–157.31 | 198.16 | 170.70 | 183.24 |
| Claude write | 140.06–180.64 | 135.11–162.39 | 203.33 | 177.09 | 184.09 |
| Claude denial | 139.76–178.77 | 133.07–157.72 | 198.46 | 169.13 | 195.03 |
| Passive observation | 107.47–112.77 | 87.60–91.73 | 126.40 | 99.95 | 113.59 |
| Observation via plugin | 206.39–216.16 | 97.82–102.37 | 236.22 | 110.88 | 134.32 |

All 20 p95 comparisons passed. An individual call can take longer, as the p99 measurements show.

An earlier build exceeded 16 of 20 p95 limits during heavy CPU and disk activity. Both versions slowed down. See the release PR for each measurement. Choose a timeout using your own host and policy.

## Reproduce the measurements

Prepare separate installations of the two released wheels and two matching
plugin checkouts. Use trusted local executables and an idle machine. The
script installs nothing and never runs the proposed tools.

```sh
python scripts/benchmark_hooks.py \
  --engine "$CANDIDATE/bin/agentlint" \
  --plugin "$CANDIDATE_PLUGIN/bin/resolve-and-run.sh" \
  --baseline "$REFERENCE/bin/agentlint" \
  --baseline-plugin "$REFERENCE_PLUGIN/bin/resolve-and-run.sh" \
  --samples 100 --check
```

Use separate engine installations and pass actual plugin launchers. The
release gate rejects the same executable in both engine slots or an engine
in a resolver slot, even through a link.

The test creates separate temporary homes and Git checkouts with one and
1,000 synthetic source files plus a policy. Each policy selects the universal,
quality, React and security packs. A fresh call has a new session and cache
directory. A repeated call uses a session primed once before measurement.
Every call starts a new process. A seeded shuffle interleaves both engines
and both session states to reduce order bias. OS caches may be warm.

The JSON includes the median and nearest-rank p95 and p99 in milliseconds.
An exit code of 1 indicates a failed budget or a broken control. Inspect
`regressions` and stderr. Without `--check` the run is exploratory and
`regressions` is null. The harness rejects a missing session update, a
resolver version mismatch, a lost denial or an unexpected error. After the
timer stops, the harness checks that the session evaluation count advanced
once for each active hook. For passive observations it confirms the expected
Claude completion, session, event and tool invocation in the local database.
These checks are independent of file timestamps. Public CI tests the controls
separately from the reference-host timing gate.

## How detection quality is checked

Every shipped rule has a seeded finding, near miss, disabled case, scope
control and unsupported event. A change to enforcement must preserve its
dangerous controls. New reports should include a safe counterexample, a
small change that flips the outcome and all affected host formats.

For visual checks, pytest compares the parser with recorded visible text
from 76 synthetic React components. The 912 views include empty, singleton,
zero and negative rows, filters, aliases, mutations and hidden ancestors.
Chrome and WebKit observed 196 blank views across 39 components. A component warrants
a warning if at least one tested view was blank. These examples test a
specific behavior. They cannot establish accessibility or general accuracy.

Run `node tests/rendering/oracle.cjs --check` in a trusted development
checkout with the [documented local dependencies](https://github.com/mauhpr/agentlint/tree/main/tests/rendering).
It re-renders the fixed cases offline and checks the observations. The
installed package needs no browser, Node runtime or test data.
