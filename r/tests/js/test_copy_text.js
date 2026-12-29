/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-util.js'), 'utf8');

function alreadyOpen(clipboard, copyWorks, modal = true) {
  const calls = [], children = [];
  const parent = label => ({ appendChild(node) { calls.push(label); children.push(node); } });
  const dialog = parent('dialog');
  const document = {
    activeElement: { focus() { calls.push('restore focus'); } }, body: parent('body'),
    querySelector: selector => selector === 'dialog[open]' && modal ? dialog : null,
    createElement(tag) {
      assert.strictEqual(tag, 'textarea');
      return { style: {}, setAttribute() {}, focus() {}, select() { calls.push('select'); },
        remove() { children.splice(children.indexOf(this), 1); } };
    },
    execCommand(command) {
      assert.strictEqual(command, 'copy');
      assert.strictEqual(children[0].value, 'Sample text');
      return copyWorks;
    }
  };
  const window = { navigator: { clipboard }, document };
  vm.runInNewContext(source, { window, document });
  return { copy: () => window.BSUtil.copyText('Sample text'), calls, children };
}

(async () => {
  const modern = alreadyOpen({ async writeText(text) { assert.strictEqual(text, 'Sample text'); } }, true);
  assert.strictEqual(await modern.copy(), true);
  assert.deepStrictEqual(modern.calls, []);
  const rejecting = { async writeText() { throw new Error('blocked'); } };
  for (const [clipboard, parent] of [[undefined, 'dialog'], [rejecting, 'body']]) {
    const fallback = alreadyOpen(clipboard, true, parent === 'dialog');
    assert.strictEqual(await fallback.copy(), true);
    assert.deepStrictEqual(fallback.calls, [parent, 'select', 'restore focus']);
    assert.deepStrictEqual(fallback.children, []);
  }
  const blocked = alreadyOpen(rejecting, false);
  assert.strictEqual(await blocked.copy(), false);
  assert.deepStrictEqual(blocked.children, []);
  assert.strictEqual(blocked.calls.at(-1), 'restore focus');
  console.log('4 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
