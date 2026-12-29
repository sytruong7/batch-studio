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
const code = source.slice(source.indexOf('  function lastStudyKey('), source.indexOf('  function loadPlan(')) +
  source.slice(source.indexOf('  function renderRail('), source.indexOf('  function renderOrder('));
const fields = {}, storage = new Map();
const element = id => fields[id] || (fields[id] = { value: '', classList: { toggle() {} }, setAttribute() {} });
const programs = [{ name: 'dm.sas', class: 'sdtm' }];
const state = { root: '/studies/a', sampleRoot: '/samples', railFilter: '', programs,
  byName: { 'dm.sas': programs[0] }, chips: { sdtm: false }, selected: { 'dm.sas': true }, runRows: {} };
const env = { S: state, U, RL, LS_STUDY: 'bs-last-study', $: element, document: { querySelectorAll: () => [] },
  localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) },
  order: () => ['dm.sas'], subfoldersShown: () => true, statusOf: () => 'idle', isRunning: () => false };
vm.createContext(env);
vm.runInContext(code, env);

element('optWorkers').options = Array.from({ length: 8 }, (_, i) => ({ value: String(i + 1) }));
element('optPolicy').options = ['skip-dependents', 'stop', 'continue'].map(value => ({ value }));
state.execMode = 'waves';
element('optWorkers').value = '7';
element('optPolicy').value = 'stop';
element('optProduction').checked = true;
element('optDeleteLogs').checked = true;
assert.strictEqual(typeof env.saveRunOptions, 'function');
env.saveRunOptions();
const value = JSON.parse(storage.values().next().value);
assert.ok(!Object.hasOwnProperty.call(value, 'deleteOldLogs'));

state.root = '/studies/b';
env.restoreRunOptions();
assert.strictEqual(state.execMode, 'sequential');
assert.strictEqual(element('optWorkers').value, '2');
assert.strictEqual(element('optProduction').checked, false);
assert.strictEqual(element('optDeleteLogs').checked, false);

state.root = '/studies/a';
env.restoreRunOptions();
assert.strictEqual(state.execMode, 'waves');
assert.strictEqual(element('optWorkers').value, '7');
assert.strictEqual(element('optPolicy').value, 'stop');
assert.strictEqual(element('optProduction').checked, true);
assert.strictEqual(element('optDeleteLogs').checked, false);

storage.set(storage.keys().next().value, JSON.stringify({ ...value, maxWorkers: 98, failurePolicy: 'bad', deleteOldLogs: true }));
env.restoreRunOptions();
assert.strictEqual(element('optWorkers').value, '2');
assert.strictEqual(element('optPolicy').value, 'skip-dependents');
assert.strictEqual(element('optDeleteLogs').checked, false);

env.renderRail();
assert.match(element('railTree').innerHTML, /class="rail-item[^\"]*is-run-excluded[^\"]*"/);
assert.match(element('railTree').innerHTML, /title="Not in the run: SDTM is switched off"/);
assert.match(element('railTree').innerHTML, /data-check="dm\.sas" checked/);
console.log('2 passed');
