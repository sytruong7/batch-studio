/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = source.slice(source.indexOf('  function loadIssues('), source.indexOf('  function renderLastRunCard(')) +
  source.slice(source.indexOf('  function toggleDepsFocus('), source.indexOf('  function depsNodeClick(')) +
  source.slice(source.indexOf('  function setExpanded('), source.indexOf('  function bind('));
const keyStart = source.indexOf("    document.addEventListener('keydown'", source.indexOf('    // keyboard'));
const elements = {}, handlers = {};
const state = { tab: 'deps', depsFocus: 'dm.sas', focus: 'dm.sas' };
let renders = 0, nodeFocused = 0, historyRendered = 0;
const node = { getAttribute: () => 'dm.sas', focus() { nodeFocused++; } };
const env = {
  S: state, U, q: encodeURIComponent,
  document: { querySelector: () => null, activeElement: { tagName: 'BODY' },
    addEventListener(name, handler) { handlers[name] = handler; } },
  $: id => elements[id] || (elements[id] = { querySelector: () => null, querySelectorAll: () => [node] }),
  renderGraph() { renders++; }, renderHistory() { historyRendered++; },
  api: () => Promise.resolve({ actionable: { errors: 1, warnings: 0 }, counts: { notable: 0 },
    issues: [{ kind: 'error', line: 7, text: 'ERROR: Sample issue' }] })
};
vm.createContext(env);
vm.runInContext(code + '\n' + source.slice(keyStart, source.indexOf('    });', keyStart) + 7), env);

(async () => {
  env.loadIssues({ name: 'dm.sas', log: { path: '/study/dm.log' } });
  await new Promise(resolve => setImmediate(resolve));
  assert.match(elements.issueList.innerHTML, /<li[^>]*data-issue-line="7"[^>]*><button type="button"/);

  const row = { getAttribute: () => 'run-1' };
  const key = { key: 'Enter', preventDefault() {} };
  env.historyRunKey({ ...key, target: { matches: () => true, closest: () => row } });
  assert.strictEqual(state.historySel, 'run-1');
  assert.strictEqual(historyRendered, 1);
  env.historyRunKey({ ...key, target: { matches: () => false, closest: () => row } });
  assert.strictEqual(historyRendered, 1);

  handlers.keydown({ key: 'Escape', target: env.document.activeElement, preventDefault() {} });
  assert.strictEqual(state.depsFocus, null);
  assert.strictEqual(renders, 1);
  assert.strictEqual(nodeFocused, 1);

  // A mouse press focuses the row; drawing the table again at that moment would cancel a drag.
  const at = source.indexOf('    var rowPressed = false;');
  const table = {}, page = {}, focused = [];
  vm.runInNewContext(source.slice(at, source.indexOf("    $('runTable').addEventListener('keydown'", at)), {
    S: {}, $: () => ({ addEventListener(name, handler) { table[name] = handler; } }),
    document: { addEventListener(name, handler) { page[name] = handler; } }, focus: name => focused.push(name)
  });
  const target = { matches: () => true, getAttribute: () => 'ae.sas' };
  table.pointerdown();
  table.focusin({ target });
  assert.deepStrictEqual(focused, []);
  page.pointercancel();
  table.focusin({ target });
  assert.deepStrictEqual(focused, ['ae.sas']);
  console.log('4 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
