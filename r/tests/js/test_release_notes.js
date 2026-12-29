/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Release notes rendering and changelog format. Run: node tests/js/test_release_notes.js */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const U = require('../../www/js/bs-util.js');
let passed = 0;
function test(name, fn) { fn(); passed += 1; console.log('ok -', name); }

test('renders versions, groups and inline formatting without the document title', () => {
  const html = U.renderReleaseNotes('# T\n## v0.1.0 · 2026-10-16\n### Added\n- **A** `x`');
  assert.ok(!html.includes('<h1>'));
  assert.ok(!html.includes('>T<'));
  assert.ok(html.includes('<h3>v0.1.0 · 2026-10-16</h3>'));
  assert.ok(html.includes('<h4>Added</h4>'));
  assert.ok(html.includes('<li><strong>A</strong> <code>x</code></li>'));
});

test('escapes input and only turns HTTP links into anchors', () => {
  const html = U.renderReleaseNotes('<script>alert("x")</script>\n\n[bad](javascript:alert)\n\n[docs](https://example.com/a)');
  assert.ok(html.includes('&lt;script&gt;'));
  assert.ok(!html.includes('<script>'));
  assert.ok(!html.includes('href="javascript:'));
  assert.ok(html.includes('<a href="https://example.com/a" target="_blank" rel="noopener noreferrer">docs</a>'));
});

test('renders fenced code, separators and an unfinished code fence safely', () => {
  const html = U.renderReleaseNotes('```r\n<script>**literal**</script>\n```\n---\n```\n<unfinished>');
  assert.ok(html.includes('<pre><code>&lt;script&gt;**literal**&lt;/script&gt;</code></pre>'));
  assert.ok(html.includes('<hr>'));
  assert.ok(html.includes('<pre><code>&lt;unfinished&gt;</code></pre>'));
});

test('changelog preserves the prior releases and matches Beta 0.3.1 highlights to About', () => {
  const lines = fs.readFileSync(path.join(__dirname, '../../CHANGELOG.md'), 'utf8').split(/\r?\n/);
  assert.strictEqual(lines[0], '# Batch Studio release notes');
  const headings = lines.filter(l => l.startsWith('## '));
  assert.deepStrictEqual(headings, ['## Beta 0.3.1 · 2026-12-29', '## Beta 0.3 · 2026-12-26', '## Beta 0.2 · 2026-10-27', '## Beta 0.1 · 2026-10-23']);
  const current = lines.slice(lines.indexOf('### Highlights')+1,lines.indexOf('### Additional updates'));
  const features = current.filter(l => l.startsWith('- ')).map(l => l.slice(2));
  assert.strictEqual(features.length, 5);
  const about = fs.readFileSync(path.join(__dirname, '../../www/index.html'), 'utf8');
  const list = about.match(/<ul class="about-features">([\s\S]*?)<\/ul>/)[1];
  assert.deepStrictEqual(Array.from(list.matchAll(/<li>(.*?)<\/li>/g), m => m[1]), features);
  assert.ok(about.includes('Build date: 2026-12-29'));
  assert.ok(about.includes('id="aboutVersion">Beta 0.3.1<'));
  const r = fs.readFileSync('R/config.R','utf8'), py = fs.readFileSync('python/batch_studio.py','utf8');
  assert.ok(r.includes('BS_VERSION <- "0.3.1"'));assert.ok(r.includes('BS_DISPLAY_VERSION <- "Beta 0.3.1"'));
  assert.ok(r.includes('BS_BUILD_DATE <- "2026-12-29"'));
  assert.ok(py.includes('VERSION = "0.3.1"'));assert.ok(py.includes('DISPLAY_VERSION = "Beta 0.3.1"'));
  assert.ok(py.includes('BUILD_DATE = "2026-12-29"'));
  const previous = lines.slice(lines.indexOf('## Beta 0.1 · 2026-10-23'));
  assert.strictEqual(previous.filter(l=>l.startsWith('- ')).length,10);
  lines.forEach(line => {
    assert.ok(!/^\s*\|/.test(line), 'no table rows');
    if (line.startsWith('- ')) assert.ok(line.length <= 160, `${line.length}: ${line}`);
    else assert.ok(!line.trim() || /^#{1,3} /.test(line), 'no wrapped bullets or prose: ' + line);
  });
});
console.log(passed + ' passed');
