/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const read = file => fs.readFileSync(path.join(__dirname, '../../www', file), 'utf8');
const css = read('css/batch-studio.css');
const phone = css.slice(css.indexOf('@media (max-width:760px)'), css.indexOf('@media (max-width:640px)'));
assert.match(phone, /\.nav-cta[^\{]*:not\(#btnCancelRun\)/);
assert.match(phone, /\.work-title\s*\{[^}]*flex:\s*0\s+0\s+100%/);

const html = read('index.html');
assert.match(html, /<button[^>]*data-action="schedule"[^>]*><span class="menu-label">Schedule…<\/span>/);
const app = read('js/bs-app.js');
const methods = app.slice(app.indexOf('  var STUDY_ACTIONS'), app.indexOf('  function setExpanded('));
let opened = 0;
const scheduleButton = { disabled: false };
const vmState = {
  S: { root: '/studies/sample' }, $: () => scheduleButton, closeMenus() {},
  openScheduleDialog(record) { assert.strictEqual(record, null); opened++; }
};
vm.runInNewContext(methods, vmState);
vmState.menuAction('schedule');
assert.strictEqual(opened, 1);
scheduleButton.disabled = true;
vmState.menuAction('schedule');
assert.strictEqual(opened, 1);
console.log('2 passed');
