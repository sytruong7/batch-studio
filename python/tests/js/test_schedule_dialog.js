/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const U = require('../../www/js/bs-util.js');
const SC = require('../../www/js/bs-schedule.js');
const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
const code = source.slice(source.indexOf('  function openScheduleDialog('), source.indexOf('  function showOsCommand(')) +
  source.slice(source.indexOf("    $('schRemove').addEventListener"), source.indexOf("    $('schOsCommand').addEventListener"));

const fields = {}, calls = [];
const env = {
  S: { root: '/study', name: 'Study', chips: {}, execMode: 'sequential' }, U, SC,
  q: encodeURIComponent, document: { querySelectorAll: () => [] }, runOrder: () => ['dm.sas'],
  $: id => fields[id] || (fields[id] = {
    value: '', close() {}, showModal() {}, focus() {},
    addEventListener(type, listener) { this[type] = listener; }
  }),
  toast() {}, loadSchedules() {}, answer: 'cancel',
  confirmDialog() { return Promise.resolve(env.answer); },
  api(method, url) { calls.push({ method, url }); return Promise.resolve({}); }
};
vm.createContext(env);
vm.runInContext(code, env);

(async () => {
  env.openScheduleDialog(null);
  fields.schName.value = '   ';
  await env.saveSchedule();
  assert.deepStrictEqual(calls, []);
  assert.strictEqual(fields.schError.textContent, 'Give the schedule a name.');
  fields.schName.value = 'Nightly';
  fields.schInterval.value = '0';
  await env.saveSchedule();
  assert.deepStrictEqual(calls, []);
  assert.strictEqual(fields.schError.textContent, 'Every (days) must be 1 or more.');

  const schedule = { id: 's-1', name: 'Nightly', recurrence: SC.defaults(), selection: { mode: 'programs' } };
  env.openScheduleDialog(schedule);
  assert.strictEqual(fields.schSubmit.textContent, 'Save');
  await fields.schRemove.click();
  assert.deepStrictEqual(calls, []);
  env.answer = 'ok';
  await fields.schRemove.click();
  assert.deepStrictEqual(calls, [{ method: 'DELETE', url: '/api/schedules/s-1' }]);

  schedule.enabled = true;
  // Saved in winter, shown for a summer run, and read in another zone: still the server's 2:00 AM.
  schedule.recurrence.timezone = 'EST';
  schedule.nextRunAt = '2027-07-01T02:00:00-04:00';
  process.env.TZ = 'Asia/Tokyo';
  assert.match(SC.renderList([schedule]), /next: [^<]*Jul 1 0?2:00 AM · UTC-04:00</);
  process.env.TZ = 'America/New_York';
  assert.match(SC.renderList([schedule]), /next: [^<]*Jul 1 0?2:00 AM · EDT</);
  schedule.nextRunAt = '<b>';
  assert.match(SC.renderList([schedule]), /next: &lt;b&gt;/);
  console.log('3 passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
