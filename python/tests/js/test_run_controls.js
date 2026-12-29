/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = [['isRunning', 'openStudy'], ['updateRunOptions', 'renderWorkHead'],
  ['cancelRun', 'setMode'], ['openDomainOrder', 'saveDomainOrder']]
  .map(([start, end]) => source.slice(source.indexOf(`  function ${start}(`), source.indexOf(`  function ${end}(`))).join('\n');

function fixture() {
  const elements = {}, requests = [], toasts = [], modeButtons = [{}, {}];
  const state = { root: '/study', plan: { edges: [], cycles: [] }, programs: [{ name: 'dm.sas' }],
    run: { runId: 'run-a', status: 'running' }, runPending: false, execMode: 'sequential' };
  const env = {
    S: state, U, q: encodeURIComponent,
    RL: { renderTable: () => '', violations: () => [], missingProducers: () => [] },
    order: () => ['dm.sas'], runOrder: () => ['dm.sas'], subfoldersShown: () => true,
    document: { querySelector: () => null, querySelectorAll: selector => selector.includes('data-mode') ? modeButtons : [] },
    $: id => elements[id] || (elements[id] = {
      querySelector: () => ({}), setAttribute() {}, removeAttribute() {}, addEventListener() {}
    }),
    answer: 'cancel',
    confirmDialog() { return Promise.resolve(env.answer); },
    toast(message, kind) { toasts.push({ message, kind }); },
    api(method, url) {
      requests.push({ method, url });
      return url.startsWith('/api/config/domain-order') ? Promise.reject(new Error('disconnected')) : Promise.resolve({});
    }
  };
  vm.createContext(env);
  vm.runInContext(code, env);
  return { env, state, requests, toasts, modeButtons };
}

(async () => {
  const { env, state, requests, toasts, modeButtons } = fixture();
  await env.cancelRun();
  assert.deepStrictEqual(requests, []);
  env.answer = 'ok';
  await env.cancelRun();
  assert.deepStrictEqual(requests, [{ method: 'POST', url: '/api/runs/run-a/cancel' }]);
  const stale = env.cancelRun();
  state.run = { runId: 'run-b', status: 'running' };
  await stale;
  assert.strictEqual(requests.length, 1);

  const controlIds = ['optPolicy', 'optProduction', 'optDeleteLogs'];
  env.renderOrder();
  assert.strictEqual(env.$('runBar').title, 'These apply to the next run');
  assert.ok(modeButtons.every(button => button.disabled));
  assert.ok(controlIds.every(id => env.$(id).disabled));
  assert.strictEqual(env.$('optWorkers').disabled, true);
  state.run.status = 'finished';
  env.renderOrder();
  assert.ok(modeButtons.every(button => !button.disabled));
  assert.ok(controlIds.every(id => !env.$(id).disabled));
  assert.strictEqual(env.$('optWorkers').disabled, true);

  await env.openDomainOrder();
  assert.deepStrictEqual(toasts.at(-1), { message: 'Could not open domain order: disconnected', kind: 'err' });
  console.log('3 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
