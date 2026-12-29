/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = source.slice(source.indexOf('  function selectSettingsLanguage('), source.indexOf('  function openDomainOrder('));

function fixture(rejectSave) {
  const posts = [], elements = {};
  const env = {
    S: { root: '/study', me: { isAdmin: true } }, q: encodeURIComponent,
    document: { querySelectorAll: () => [] }, localStorage: { setItem() {} },
    window: { MXTheme: { preference: () => 'auto', apply() {} } },
    refreshStudy() {}, toast() {},
    $: id => elements[id] || (elements[id] = {
      value: '', close() { this.open = false; }, showModal() { this.open = true; }
    }),
    api(method, url, body) {
      if (method === 'GET') return Promise.resolve({ language: 'r', sasExecutable: 'sas' });
      posts.push({ url, body });
      if (rejectSave) return Promise.reject(new Error('Timeout must be 0 or more minutes'));
      return Promise.resolve({ sasInfo: { found: true } });
    }
  };
  vm.createContext(env);
  vm.runInContext(code, env);
  return { env, posts };
}

async function flush() { await new Promise(resolve => setImmediate(resolve)); }

(async () => {
  const failing = fixture(true).env;
  failing.openSettings();
  await flush();
  failing.$('setTimeout').value = '-1';
  failing.saveSettings({ preventDefault() {} });
  await flush();
  assert.strictEqual(failing.$('settingsDialog').open, true);
  assert.strictEqual(failing.$('settingsError').hidden, false);
  assert.match(failing.$('settingsError').textContent, /Timeout must be 0 or more minutes/);
  assert.strictEqual(failing.$('setTimeout').value, '-1');

  const { env, posts } = fixture(false);
  env.openSettings();
  await flush();
  assert.strictEqual(env.$('setLanguage').value, 'r');
  env.saveSettings({ preventDefault() {} });
  await flush();
  assert.deepStrictEqual(posts.map(post => post.url), ['/api/config/settings']);

  env.openSettings();
  await flush();
  env.selectSettingsLanguage('python');
  assert.strictEqual(env.$('setLanguage').value, 'python');
  env.saveSettings({ preventDefault() {} });
  await flush();
  assert.deepStrictEqual(posts.filter(post => post.url.startsWith('/api/config/language')).map(post => post.body.language), ['python']);
  assert.strictEqual(env.$('settingsDialog').open, false);

  // Someone who may not change Settings can look at each tab; the study's language stays shown.
  env.S.me.isAdmin = false;
  env.openSettings();
  await flush();
  env.selectSettingsLanguage('python');
  assert.strictEqual(env.$('setLanguage').value, 'r');
  env.S.me.isAdmin = true;
  console.log('4 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
