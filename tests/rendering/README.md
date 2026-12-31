# React empty-state regression tests

From the repository root, run `python -m pytest tests/rendering`. This uses the local
Python rule and the checked-in observations. Hooks never run the renderer, and
the tests require no Node installation, browser or network.

Each synthetic component in `cases.json` gets one static prediction. In
`observations.json`, each character records one browser view in input order.
For each array, read collapsed then expanded. A `B` means the trimmed visible
body text was empty. A `.` means text was present. Any `B` calls for a notice.
The test reports the inputs that produced blank views if the prediction differs.

The 76 components cover guards, filters, slices, row callbacks, hidden fallbacks
and local child props. Zero and negative rows expose a callback that drops
nonpositive values. On singletons, popping through an alias empties the list
while reversing it preserves the row. Each view gets a fresh array.
Paired controls cover conditional children, aliases in both directions,
mutable and destructured bindings, later declarations and parenthesized mappers.

## Recheck or update the recording

Use a trusted checkout and locally installed Chrome and Node modules.
The recording used Chrome 159.0.8154.113, Node 22.21.1, React and React DOM
19.2.3, TypeScript 5.9.3 and Playwright 1.58.1. Run either command from the
repository root. Neither downloads dependencies or modifies files.

```sh
node tests/rendering/oracle.cjs --check
node tests/rendering/oracle.cjs --print
```

`--check` re-renders and compares every state. `--print` emits replacement
JSON on stdout. Review all synthetic TSX and inputs before changing the
SHA-256 in `oracle.cjs` (UTF-8 with LF line endings). The script executes
that fixed code in Node. Never add project code or untrusted inputs.
Review the JSON diff before replacing `observations.json`, then run both
`--check` and pytest.

React generates static markup. An isolated, offline Chrome context reads
`body.innerText` with page JavaScript disabled. The recording contains 196
blank views among 912 states, spanning 39 of 76 components. These observations
cover only this input matrix and visible text. They cannot establish hydration
behavior, accessibility or whether an empty view was intentional.
