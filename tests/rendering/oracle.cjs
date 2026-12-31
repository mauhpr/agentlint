'use strict';

// Maintainer-only. Check the reviewed source *before* transpiling anything.
// A VM limits accidental state sharing and hangs. It cannot secure untrusted TSX.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { Script } = require('node:vm');

const mode = process.argv[2];
if (process.argv.length !== 3 || !['--check', '--print'].includes(mode)) {
  console.error('Usage: node tests/rendering/oracle.cjs --check | --print');
  process.exit(2);
}

const raw = readFileSync(join(__dirname, 'cases.json'), 'utf8').replaceAll('\r\n', '\n');
const sha256 = createHash('sha256').update(raw).digest('hex');
assert.equal(sha256, '03eacc16431b2b4224b4c3bc6a809296ba7fef12b44073654bd2d681ec2e7b12',
  'Unreviewed fixture change. Inspect all TSX and inputs before updating the digest.');
const { components, items, expanded } = JSON.parse(raw);

const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const ts = require('typescript');
const { chromium } = require('playwright');

function compile(id, tsx) {
  const fileName = id + '.tsx';
  const result = ts.transpileModule(tsx, {
    fileName, reportDiagnostics: true,
    compilerOptions: { jsx: ts.JsxEmit.React, target: ts.ScriptTarget.ES2022 },
  });
  assert.deepEqual(result.diagnostics, [], fileName);
  return new Script(result.outputText + '\nrenderToStaticMarkup(React.createElement(List, props))',
    { filename: fileName });
}

async function observe() {
  const browser = await chromium.launch({
    channel: 'chrome', headless: true, chromiumSandbox: true,
    args: ['--disable-background-networking', '--disable-component-update', '--no-first-run',
      '--host-resolver-rules=MAP * ~NOTFOUND'],
  });
  try {
    const context = await browser.newContext({
      offline: true, javaScriptEnabled: false, serviceWorkers: 'block',
    });
    let requests = 0;
    await context.route('**/*', route => {
      requests++;
      return route.abort();
    });
    const page = await context.newPage();
    const body = page.locator('body');
    const blank = {};
    for (const [id, tsx] of Object.entries(components)) {
      const render = compile(id, tsx);
      blank[id] = '';
      for (const rows of items) {
        for (const flag of expanded) {
          const props = { items: [...rows], expanded: flag };
          const markup = render.runInNewContext({ React, renderToStaticMarkup, props }, {
            timeout: 1000, contextCodeGeneration: { strings: false, wasm: false },
          });
          await page.setContent('<!doctype html><body>' + markup + '</body>');
          blank[id] += (await body.innerText()).trim() ? '.' : 'B';
        }
      }
    }
    await context.close();
    assert.equal(requests, 0, 'Unexpected browser request');
    const count = Object.keys(blank).length;
    console.error('Chrome %s, React %s, %d components, %d states, %d page requests',
      browser.version(), React.version, count, count * items.length * expanded.length, requests);
    return { sha256, blank };
  } finally {
    await browser.close();
  }
}

observe().then(observed => {
  if (mode === '--print') {
    console.log(JSON.stringify(observed, null, 2));
  } else {
    const recorded = JSON.parse(readFileSync(join(__dirname, 'observations.json'), 'utf8'));
    assert.deepEqual(observed, recorded);
  }
}).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
