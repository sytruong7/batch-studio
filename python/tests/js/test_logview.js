/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Log viewer model. Run: node tests/js/test_logview.js */
'use strict';
const assert = require('assert');
const path = require('path');
const LV = require(path.join(__dirname, '../../www/js/bs-logview.js'));
const payload = require(path.join(__dirname, '../fixtures/log_payload_mixed.json'));

let passed = 0;
function test(name, fn) { fn(); passed += 1; console.log('ok -', name); }

test('rendering a log row directly uses the main log line ids by default', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  const html = model.rowHtml(model.items()[0]);
  assert.ok(html.includes('id="L1"'));
  assert.ok(html.includes('href="#L1"'));
  assert.ok(!html.includes('undefined'));
});

test('a second view of the same log gets its own line ids', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  const main = model.renderHtml(), split = model.renderHtml({ idPrefix: 'S' });
  assert.ok(/ id="L1"/.test(main) && / href="#L1"/.test(main));
  assert.ok(/ id="SL1"/.test(split) && / href="#SL1"/.test(split));
  assert.ok(!/ id="L\d+"/.test(split), 'split view reuses the Log tab ids');
});

test('error lines include the two continuation lines', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  const html = model.renderHtml();
  const errorLines = (html.match(/level-error/g) || []).length;
  assert.strictEqual(errorLines, 3);
});

test('next error wraps and counts', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  const first = model.next('error');
  assert.strictEqual(model.counter('error'), '1 / 1');
  assert.strictEqual(model.next('error'), first);
  assert.strictEqual(model.counter('warning'), '2');
  model.prev('warning');
  assert.strictEqual(model.counter('warning'), '2 / 2');
});

test('first issues use actionable heads and seek synchronizes navigation', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  assert.strictEqual(model.firstIssue('warning'), 20);
  assert.strictEqual(model.firstIssue('error'), 17);
  assert.strictEqual(model.firstIssue('note'), 3);
  model.seek('warning', 20);
  assert.strictEqual(model.state.target, 20);
  assert.strictEqual(model.counter('warning'), '2 / 2');
  assert.ok(model.renderHtml().includes('is-target" data-n="20"'));
  assert.strictEqual(model.prev('warning'), 4);
  assert.strictEqual(model.next('warning'), 20);
});

test('first issues fall back to available positions or null', () => {
  const fallback = JSON.parse(JSON.stringify(payload));
  delete fallback.issues;
  const model = LV.create(fallback);
  assert.strictEqual(model.firstIssue('warning'), 4);
  assert.strictEqual(model.firstIssue('error'), 17);
  assert.strictEqual(model.firstIssue('note'), 3);
  const empty = LV.create({});
  ['error', 'warning', 'note'].forEach(kind => assert.strictEqual(empty.firstIssue(kind), null));
});

test('search counter wording follows DoLoup', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  assert.strictEqual(model.counterText(), '');
  model.search('uninitialized');
  assert.strictEqual(model.counterText(), '1 of 1');
  model.search('UNINITIALIZED', { caseSensitive: true });
  assert.strictEqual(model.counterText(), 'No results');
  model.search('warning|error', { regex: true });
  assert.ok(/^1 of \d+$/.test(model.counterText()));
  model.search('(', { regex: true });
  assert.strictEqual(model.counterText(), 'Invalid expression');
});

test('only issues hides plain lines behind gaps', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  model.onlyIssues('warning');
  const items = model.items();
  assert.ok(items.some((i) => i.type === 'gap'));
  assert.ok(items.filter((i) => i.type === 'line').length < payload.lines.length);
  const html = model.renderHtml();
  assert.ok(html.indexOf('bs-log-gap') > 0);
});

test('notable span is underlined with its criterion', () => {
  const model = LV.create(JSON.parse(JSON.stringify(payload)));
  const html = model.renderHtml();
  assert.ok(/class="log-notable" title="SAS-01 · Uninitialized variable">uninit</.test(html));
});

test('html is escaped', () => {
  const model = LV.create({ lines: [{ n: 1, t: 'NOTE: <script>alert(1)</script>', l: 'note' }], lineNumbers: {} });
  assert.ok(model.renderHtml().indexOf('&lt;script&gt;') > 0);
});

test('count buttons', () => {
  const html = LV.countsHtml(payload);
  assert.ok(html.indexOf('● Errors 1') > 0);
  assert.ok(html.indexOf('Actionable: 2') > 0);
});

console.log(passed + ' passed');
