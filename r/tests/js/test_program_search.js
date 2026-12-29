/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const RL = require('../../www/js/bs-runlist.js');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = [['renderRail', 'updateRunOptions'], ['renderSplitLog', 'showLogTab'], ['setExpanded', 'historyRunKey']]
  .map(([start, end]) => source.slice(source.indexOf(`  function ${start}(`), source.indexOf(`  function ${end}(`))).join('\n');
const keyStart = source.indexOf("    document.addEventListener('keydown'", source.indexOf('    // keyboard'));
const elements = {}, handlers = {};
const state = { tab: 'program', railFilter: '', programs: [{ name: 'dm.sas', class: 'sdtm' }],
  byName: { 'dm.sas': { name: 'dm.sas', class: 'sdtm' } }, selected: {}, chips: {}, runRows: {} };
let expanded = true, dialogOpen = false;
const env = {
  S: state, U, RL, order: () => ['dm.sas'], subfoldersShown: () => true,
  statusOf: () => 'idle', isRunning: () => false,
  document: { body: { classList: { contains: () => expanded, toggle(name, value) { expanded = value; } } },
    querySelector: selector => selector === 'dialog[open]' && dialogOpen,
    addEventListener: (name, listener) => { handlers[name] = listener; } },
  $: id => elements[id] || (elements[id] = { hidden: false, classList: { toggle() {} },
    setAttribute() {}, focus() { this.focused = true; } })
};
vm.createContext(env);
vm.runInContext(code + '\n' + source.slice(keyStart, source.indexOf('    });', keyStart) + 7), env);
const pressEscape = () => handlers.keydown({ key: 'Escape', target: {}, preventDefault() {} });

const original = '<span class="kw">proc</span> sql';
const marked = { innerHTML: '<mark>proc</mark> sql' };
let outlined = true;
env.programSearchHit = { code: marked, original, line: { classList: { remove() { outlined = false; } } } };
env.$('programSearchInput').value = 'proc';
env.$('programSearchCounter').textContent = '1 of 2';
pressEscape();
assert.strictEqual(env.$('programSearch').hidden, true);
assert.strictEqual(env.$('programSearchInput').value, '');
assert.strictEqual(env.$('programSearchCounter').textContent, '');
assert.strictEqual(marked.innerHTML, original);
assert.strictEqual(outlined, false);
assert.strictEqual(env.$('btnProgramSearch').focused, true);
assert.strictEqual(expanded, true);
dialogOpen = true;
pressEscape();
assert.strictEqual(expanded, true);
dialogOpen = false;
pressEscape();
assert.strictEqual(expanded, false);

env.renderRail();
assert.match(env.$('railTree').innerHTML, /data-group="sdtm" aria-expanded="true"/);
state.collapsed_sdtm = true;
env.renderRail();
assert.match(env.$('railTree').innerHTML, /data-group="sdtm" aria-expanded="false"/);
console.log('3 passed');
