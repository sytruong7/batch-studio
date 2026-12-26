/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Which study opens at start-up. Run: node tests/js/test_first_open.js */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = source.slice(source.indexOf('  function lastStudyKey('), source.indexOf('  function loadPlan(')) +
  source.slice(source.indexOf('  function init('), source.indexOf('  window.BatchStudio ='));
let passed = 0;

// Start the app from one install folder against a browser storage that all copies share.
async function start(storage, sampleRoot, options) {
  const { search = '', missing = [], versionFails = false } = options || {};
  const opened = [];
  const element = () => ({ classList: { toggle() {} }, setAttribute() {}, after() {} });
  const elements = {};
  const env = {
    S: {}, LS_STUDY: 'bs-last-study', URLSearchParams, location: { search },
    localStorage: { getItem: k => (k in storage ? storage[k] : null), setItem: (k, v) => { storage[k] = v; },
      removeItem: k => { delete storage[k]; } },
    $: id => elements[id] || (elements[id] = element()),
    document: { querySelector: element, createElement: element },
    bind() {}, updateHistoryScope() {}, checkRunScript() {}, renderRecent() {},
    api: (method, url) => {
      if (url === '/api/version') return versionFails ? Promise.reject(new Error('offline')) : Promise.resolve({ os: 'macos', version: '1', sampleRoot });
      return Promise.resolve(url === '/api/whoami' ? { id: 'u' } : []);
    },
    openStudy: root => {
      opened.push(root);
      if (missing.includes(root)) return Promise.resolve(false);
      env.S.root = root;
      env.localStorage.setItem(env.lastStudyKey(), root);
      return Promise.resolve(true);
    }
  };
  vm.createContext(env);
  vm.runInContext(code, env);
  env.init();
  await new Promise(resolve => setImmediate(resolve));
  return opened;
}

(async () => {
  const storage = { 'bs-last-study': '/other/sample' };
  assert.deepStrictEqual(await start(storage, '/a/sample'), ['/a/sample']);
  assert.deepStrictEqual(await start(storage, '/b/sample'), ['/b/sample']);
  passed++; console.log('ok - each copy first opens its own sample, whatever another copy opened last');

  storage['bs-last-study:/a/sample'] = '/studies/x';
  assert.deepStrictEqual(await start(storage, '/a/sample'), ['/studies/x']);
  assert.deepStrictEqual(await start(storage, '/b/sample'), ['/b/sample']);
  passed++; console.log('ok - a copy reopens its own last study');

  assert.deepStrictEqual(await start(storage, '/a/sample', { missing: ['/studies/x'] }), ['/studies/x', '/a/sample']);
  assert.strictEqual(storage['bs-last-study:/a/sample'], '/a/sample');
  passed++; console.log('ok - a last study that is gone falls back to the sample');

  assert.deepStrictEqual(await start(storage, '/a/sample', { search: '?root=/studies/y' }), ['/studies/y']);
  assert.deepStrictEqual(await start({}, '', {}), []);
  assert.deepStrictEqual(await start({}, '/a/sample', { versionFails: true }), []);
  passed++; console.log('ok - ?root= wins, and no sample or a failed version reply opens nothing');
  console.log(passed + ' passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
