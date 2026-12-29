/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = [['isRunning', 'loadPlan'], ['updateRunState', 'setTab'], ['submitStudyDialog', 'studyPathChanged']]
  .map(([start, end]) => source.slice(source.indexOf(`  function ${start}(`), source.indexOf(`  function ${end}(`))).join('\n');

const elements = {}, requests = [], toasts = [];
let rejectScan;
const env = {
  S: { root: '/studies/open', programs: [{}, {}], runs: [], browseVersion: 0 }, U,
  $: id => elements[id] || (elements[id] = { value: '', classList: { add() {}, remove() {} },
    setAttribute() {}, removeAttribute() {}, focus() {}, close() { this.open = false; } }),
  window: { addEventListener() {}, removeEventListener() {} }, renderRail() {},
  setTimeout() {}, clearTimeout() {}, toast: message => toasts.push(message),
  api(method, url, body) { requests.push(body.root); return new Promise((resolve, reject) => { rejectScan = reject; }); }
};
vm.createContext(env);
vm.runInContext(code, env);

(async () => {
  const event = { preventDefault() {} };
  env.$('studyDialog').open = true;
  env.$('studyPath').value = '/studies/missing';
  env.updateRunState();
  const before = env.$('runState').textContent;
  const opening = env.submitStudyDialog(event);
  env.submitStudyDialog(event);
  assert.deepStrictEqual(requests, ['/studies/missing']);
  rejectScan(new Error('Folder not found'));
  await opening;
  await new Promise(resolve => setImmediate(resolve));
  assert.strictEqual(env.$('studyDialog').open, true);
  assert.strictEqual(env.$('studyPath').value, '/studies/missing');
  assert.strictEqual(env.$('runState').textContent, before);
  assert.match(env.$('studyError').textContent, /Folder not found/);
  assert.deepStrictEqual(toasts, []);

  env.$('studyPath').value = '  ';
  await env.submitStudyDialog(event);
  assert.strictEqual(env.$('studyError').textContent, 'Type or pick a folder.');
  assert.deepStrictEqual(requests, ['/studies/missing']);
  console.log('2 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
