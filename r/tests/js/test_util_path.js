/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Study dialog path helpers. Run: node tests/js/test_util_path.js */
'use strict';
const assert = require('assert');
const U = require('../../www/js/bs-util.js');

let passed = 0;
function test(name, fn) { fn(); passed += 1; console.log('ok -', name); }

test('splits folder paths, roots and partial names', () => {
  assert.deepStrictEqual(U.splitPath('/studies/xy'), { dir: '/studies', partial: 'xy', sep: '/' });
  assert.deepStrictEqual(U.splitPath('/stu'), { dir: '/', partial: 'stu', sep: '/' });
  assert.deepStrictEqual(U.splitPath('C:\\st'), { dir: 'C:\\', partial: 'st', sep: '\\' });
  assert.strictEqual(U.splitPath('xyz'), null);
});

test('completes the common prefix ignoring case', () => {
  assert.deepStrictEqual(U.completeDir('x', ['adam', 'xyz101', 'xyz102']), {
    matches: ['xyz101', 'xyz102'], fill: 'xyz10'
  });
  assert.deepStrictEqual(U.completeDir('XYZ1', ['xyz101']), { matches: ['xyz101'], fill: 'xyz101' });
  assert.deepStrictEqual(U.completeDir('q', ['adam']), { matches: [], fill: '' });
});

test('joins POSIX and Windows folder paths', () => {
  assert.strictEqual(U.joinPath('/', 'a'), '/a');
  assert.strictEqual(U.joinPath('C:\\studies', 'a'), 'C:\\studies\\a');
});

test('formats program file sizes', () => {
  assert.strictEqual(U.formatBytes(null), '—');
  assert.strictEqual(U.formatBytes(999), '999 B');
  assert.strictEqual(U.formatBytes(1536), '1.5 KB');
  assert.strictEqual(U.formatBytes(1048576), '1.0 MB');
});

test('finds parent folders for POSIX and Windows program paths', () => {
  assert.strictEqual(U.dirName('/a/b/c.sas'), '/a/b');
  assert.strictEqual(U.dirName('C:\\s\\pgm\\x.R'), 'C:\\s\\pgm');
  assert.strictEqual(U.dirName('/x.sas'), '/');
  assert.strictEqual(U.dirName('x.sas'), '');
  assert.strictEqual(U.dirName('C:\\x.R'), 'C:\\');
  assert.strictEqual(U.dirName(''), '');
});

test('friendly times use local English dates and plain AM/PM spaces', () => {
  const now = new Date('2026-12-01T00:00:00');
  assert.strictEqual(U.friendlyTime('2026-10-23T21:25:00', now), 'Oct 23, 9:25 PM');
  assert.strictEqual(U.friendlyTime('2026-01-05T00:05:00', now), 'Jan 5, 12:05 AM');
  assert.strictEqual(U.friendlyTime('2026-06-01T12:30:00', now), 'Jun 1, 12:30 PM');
  assert.strictEqual(U.friendlyTime('2025-10-23T09:07:00', now), 'Oct 23, 2025, 9:07 AM');
  assert.strictEqual(U.friendlyTime('', now), '');
  assert.strictEqual(U.friendlyTime('not a date', now), 'not a date');
  assert.strictEqual(U.shortTime('2026-10-23T21:25:00'), '10-23 21:25');
});

console.log(passed + ' passed');
