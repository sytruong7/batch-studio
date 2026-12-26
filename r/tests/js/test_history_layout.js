/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert'), fs = require('fs');
const css = fs.readFileSync('www/css/batch-studio.css', 'utf8');
const html = fs.readFileSync('www/index.html', 'utf8');
const source = fs.readFileSync('www/js/bs-app.js', 'utf8');
function rule(selector) {
  const start = css.indexOf(selector + '{');
  assert.ok(start >= 0, selector);
  return css.slice(start, css.indexOf('}', start));
}
assert.ok(rule('.version-head').includes('flex-wrap:wrap'));
assert.ok(rule('.version-details').includes('flex:1 1 100%'));
assert.ok(/flex:none|flex-shrink:0/.test(rule('.version-row')));
assert.ok(rule('.history-split.is-stacked').includes('grid-template-columns:1fr'));
const history = html.slice(html.indexOf('data-panel="history"'), html.indexOf('</section>', html.indexOf('data-panel="history"')));
for (const id of ['btnHistorySplit', 'btnHistoryExpand']) {
  const button = history.match(new RegExp('<button[^>]*id="' + id + '"[^>]*>'));
  assert.ok(button, id);
  assert.ok(button[0].includes('class="sas-icon-btn"'));
  if (id === 'btnHistorySplit') assert.ok(button[0].includes('aria-pressed="true"'));
}
const expanded = source.slice(source.indexOf('  function setExpanded('), source.indexOf('\n  }', source.indexOf('  function setExpanded(')));
assert.ok(expanded.includes('bs-expanded'));
['btnExpand', 'btnLogExpand', 'btnHistoryExpand'].forEach(id => assert.ok(expanded.includes(id)));
const split = source.slice(source.indexOf("$('btnHistorySplit').addEventListener"), source.indexOf("$('btnHistoryExpandAll').addEventListener"));
assert.ok(split.includes('is-stacked'));
assert.ok(split.includes('bs-history-split'));
const vm = require('vm'), classes = new Set(), elements = {}, handlers = {}, stored = {};
const el = id => elements[id] || (elements[id] = {
  setAttribute: (key, value) => elements[id][key] = value,
  addEventListener: (event, fn) => { handlers[id] = fn; }
});
const layout = { classList: { toggle: (key, on) => on ? classes.add(key) : classes.delete(key) } };
const env = { S: { historySplit: true }, $: el,
  document: { body: { classList: layout.classList }, querySelector: () => layout },
  localStorage: { setItem: (key, value) => { stored[key] = value; }, getItem: key => stored[key] || null }
};
vm.createContext(env);
vm.runInContext(expanded + '\n  }', env);
env.setExpanded(true);
['btnExpand', 'btnLogExpand', 'btnHistoryExpand'].forEach(id => assert.strictEqual(el(id)['aria-pressed'], 'true'));
assert.ok(classes.has('bs-expanded'));
env.setExpanded(false);
['btnExpand', 'btnLogExpand', 'btnHistoryExpand'].forEach(id => assert.strictEqual(el(id)['aria-pressed'], 'false'));
assert.ok(!classes.has('bs-expanded'));
vm.runInContext(split, env);
handlers.btnHistorySplit.call(el('btnHistorySplit'));
assert.strictEqual(stored['bs-history-split'], 'false');
assert.ok(classes.has('is-stacked'));
assert.strictEqual(el('btnHistorySplit')['aria-pressed'], 'false');
const restoreStart = source.indexOf("    try { S.historySplit = localStorage.getItem");
const restore = source.slice(restoreStart, source.indexOf('    bind();', restoreStart));
env.S.historySplit = true;
vm.runInContext(restore, env);
assert.strictEqual(env.S.historySplit, false);
handlers.btnHistorySplit.call(el('btnHistorySplit'));
assert.strictEqual(stored['bs-history-split'], 'true');
assert.ok(!classes.has('is-stacked'));
env.localStorage.getItem = () => { throw new Error('storage unavailable'); };
vm.runInContext(restore, env);
assert.strictEqual(env.S.historySplit, true);
console.log('ok - History summary layout, controls and shared expansion');
