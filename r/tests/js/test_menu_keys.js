/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const start = source.indexOf('  function closeMenus(');
const code = source.slice(start, source.indexOf('  function menuAction('));

const document = { activeElement: null, querySelectorAll: selector => selector === '.menu' ? [main, recent] : [mainButton, recentButton] };
function element(attrs = {}, props = {}) {
  const handlers = {};
  return { ...props, addEventListener(name, fn) { handlers[name] = fn; },
    focus() { document.activeElement = this; },
    getAttribute: name => attrs[name] ?? null,
    setAttribute(name, value) { attrs[name] = value; },
    key(key) { return handlers.keydown?.({ key, preventDefault() {}, stopPropagation() {} }); }
  };
}
const mainButton = element(), recentButton = element();
const open = element({ 'data-action': 'open-study' });
const hidden = element({ 'data-action': 'save-script' }, { hidden: true });
const studyAction = element({ 'data-action': 'domain-order' });
const settings = element({ 'data-action': 'settings' });
const mainItems = [open, hidden, studyAction, settings];
const main = element({}, { hidden: true, querySelectorAll: () => mainItems });
const recentItems = [];
const recent = element({}, { hidden: true, querySelectorAll: () => recentItems });
const env = { document, S: { root: '' } };
vm.createContext(env);
vm.runInContext(code, env);

(async () => {
  assert.strictEqual(typeof env.wireMenuKeys, 'function', 'menu buttons must share keyboard handling');
  env.wireMenuKeys(mainButton, main, () => env.prepareMainMenu(main));
  mainButton.focus();
  await mainButton.key('ArrowDown');
  assert.strictEqual(main.hidden, false);
  assert.strictEqual(document.activeElement, open);
  assert.strictEqual(studyAction.disabled, true);
  assert.ok(!settings.disabled);
  main.key('ArrowDown');
  assert.strictEqual(document.activeElement, settings);
  main.key('Escape');
  assert.strictEqual(main.hidden, true);
  assert.strictEqual(document.activeElement, mainButton);
  env.S.root = '/study';
  await mainButton.key('ArrowDown');
  main.key('ArrowDown');
  assert.strictEqual(document.activeElement, studyAction);

  const firstStudy = element();
  let finish;
  env.wireMenuKeys(recentButton, recent, () => new Promise(resolve => { finish = resolve; }));
  recentButton.focus();
  const pending = recentButton.key('ArrowDown');
  assert.strictEqual(document.activeElement, recentButton);
  recentItems.push(firstStudy);
  finish();
  await pending;
  assert.strictEqual(recent.hidden, false);
  assert.strictEqual(document.activeElement, firstStudy);
  recent.key('Escape');
  assert.strictEqual(recent.hidden, true);
  assert.strictEqual(document.activeElement, recentButton);
  console.log('4 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
