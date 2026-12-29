/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Study changes clear run state. Run: node tests/js/test_study_switch.js */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = source.slice(source.indexOf('  function isRunning('), source.indexOf('  function loadPlan(')) +
  source.slice(source.indexOf('  function renderLastRunCard('), source.indexOf('  /* -------------------------------------------------------------- tabs */')) +
  source.slice(source.indexOf('  function loadRuns('), source.indexOf('  var historyResizeObserver'));

const elements = {};
const run = { runId: 'run-a', studyRoot: '/studies/a', status: 'finished', summary: { errors: 1 } };
const state = { root: '', programs: [], runs: [], runRows: {}, tab: 'order', logSummaryToken: 0 };
const env = {
  S: state, U, q: encodeURIComponent, LS_STUDY: 'bs-last-study', document: {},
  localStorage: { setItem() {} },
  $: id => elements[id] || (elements[id] = { classList: { add() {}, remove() {} }, setAttribute() {}, removeAttribute() {} }),
  loadPlan: () => Promise.resolve(), loadSchedules() {}, attachRun() {}, clearTimeout() {},
  renderAll() { env.updateRunState(); env.renderLastRunCard(); },
  toast: message => { throw new Error(message); },
  api: (method, url, body) => {
    if (url === '/api/scan') {
      return Promise.resolve({ root: body.root, name: body.root, programs: [{ name: 'dm.sas' }, { name: 'ae.sas' }] });
    }
    if (url.startsWith('/api/runs?')) return Promise.resolve({ runs: [] });
    throw new Error('Unexpected API call: ' + url);
  }
};
vm.createContext(env);
vm.runInContext(code, env);

(async () => {
  await env.openStudy('/studies/a');
  state.run = run;
  state.runRows = { 'dm.sas': { status: 'Error' } };
  await env.openStudy('/studies/a');
  assert.strictEqual(state.run, run);
  assert.strictEqual(elements.runState.textContent, 'last run 1 error');
  console.log('ok - refreshing the same study keeps its last run');

  await env.openStudy('/studies/b');
  assert.match(elements.lastRunLines.innerHTML, /No runs yet/);
  assert.strictEqual(elements.runState.textContent, '2 programs');
  assert.strictEqual(state.run, null);
  assert.strictEqual(Object.keys(state.runRows).length, 0);
  console.log('ok - a study that never ran opens without the previous study run');
  console.log('2 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
