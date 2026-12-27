/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* The theme follows the system setting or the pinned choice. Run: node tests/js/test_theme.js */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const html = fs.readFileSync(path.join(__dirname, '../../www/index.html'), 'utf8');
const start = html.indexOf('<script>', html.indexOf('<!-- Theme:')) + '<script>'.length;
const code = html.slice(start, html.indexOf('</script>', start));

function page(dark, saved) {
  const attrs = {}, listeners = {}, store = saved ? { 'bs-theme': saved } : {};
  const query = { matches: dark, addEventListener: (type, fn) => { listeners[type] = fn; } };
  const window = { matchMedia: () => query, addEventListener: (type, fn) => { listeners[type] = fn; } };
  const document = { documentElement: { getAttribute: k => attrs[k], setAttribute: (k, v) => { attrs[k] = v; } } };
  vm.runInNewContext(code, { window, document, localStorage: { getItem: k => store[k] || null }, Date, Intl });
  return { theme: () => attrs['data-theme'], store, window, system: value => { query.matches = value; listeners.change(); } };
}

assert.strictEqual(page(true).theme(), 'dark');
assert.strictEqual(page(false).theme(), 'light');
assert.strictEqual(page(true, 'light').theme(), 'light');
assert.strictEqual(page(false, 'dark').theme(), 'dark');
const p = page(false);
p.system(true);
assert.strictEqual(p.theme(), 'dark', 'follows a change while the page is open');
assert.ok(!/Pacific|Los_Angeles/.test(html), 'no fixed time zone');
const css = fs.readFileSync(path.join(__dirname, '../../www/css/batch-studio.css'), 'utf8');
const fonts = Array.from(css.matchAll(/url\(\.\.\/(fonts\/[^)]+)\)/g), m => m[1]);
assert.strictEqual(fonts.length, 7);
fonts.forEach(f => assert.strictEqual(fs.readFileSync(path.join(__dirname, '../../www', f)).toString('latin1', 0, 4), 'wOF2', f));
assert.ok(!/fonts\.(googleapis|gstatic)/.test(html), 'nothing loaded from Google');
console.log('ok theme: system setting, pinned choice, live change');
