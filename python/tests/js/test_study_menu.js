/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const read = file => fs.readFileSync(path.join(__dirname, '../../www', file), 'utf8');
let passed = 0;
function test(name, fn) { fn(); passed++; console.log('ok - ' + name); }

test('study menu opens right with a viewport width cap and ellipsis', () => {
  const css = read('css/bs-shiny.css');
  const rule = (css.match(/#studyMenu\s*\{([^}]+)\}/) || [])[1] || '';
  ['left:0', 'right:auto', '640px', '100vw'].forEach(text => assert.ok(rule.includes(text), text));
  const label = (css.match(/#studyMenu \.menu-label\s*\{([^}]+)\}/) || [])[1] || '';
  assert.ok(label.includes('overflow:hidden'));
  assert.ok(label.includes('text-overflow:ellipsis'));
});
test('shared menu remains right aligned', () => {
  const rule = read('css/batch-studio.css').match(/\.menu\s*\{([^}]+)\}/)[1];
  assert.ok(rule.includes('right:0'));
});
test('recent study tooltips escape names and paths without changing the empty-state list', () => {
  const source = read('js/bs-app.js');
  const elements = {};
  const env = { S: {}, U, $: id => elements[id] || (elements[id] = { innerHTML: '' }) };
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  function renderRecent('), source.indexOf('  function toggleMenu(')), env);
  env.renderRecent([{ name: 'A<b>', root: '/very/long/path' }]);
  assert.ok(elements.studyMenu.innerHTML.includes('title="A&lt;b&gt; — /very/long/path"'));
  assert.ok(!elements.emptyRecent.innerHTML.includes('title='));
  env.renderRecent([{ name: 'A"&', root: '/study/"<path>' }]);
  assert.ok(elements.studyMenu.innerHTML.includes('title="A&quot;&amp; — /study/&quot;&lt;path&gt;"'));
  env.renderRecent([]);
  assert.ok(elements.studyMenu.innerHTML.includes('No recent studies'));
});
console.log(passed + ' passed');
