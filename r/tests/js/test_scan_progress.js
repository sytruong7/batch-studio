/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const U=require('../../www/js/bs-util.js');
let passed=0;
function test(name,fn){fn();passed++;console.log('ok - '+name);}
test('scan percentages start at one and stay below completion',()=>{
  [[0,0,1],[0,40,1],[10,40,25],[40,40,99.9],[50,40,99.9],[10,160,6.2],[63,1000,6.3],[999,1000,99.9],[5,0,1]].forEach(([done,total,expected])=>assert.strictEqual(U.scanPercent(done,total),expected));
});
test('loading markup is accessible and includes a spinner and percentage',()=>{
  const html=U.loadingProgramsHtml(25);
  ['Loading Programs...','25.0%','role="status"','aria-live="polite"','class="spinner" aria-hidden="true"'].forEach(text=>assert.ok(html.includes(text)));
});
test('loading percentages are floored and clamped through one hundred',()=>{
  [[0,'1.0'],[1,'1.0'],[6.3,'6.3'],[100,'100'],[250,'100'],[25.9,'25.9']].forEach(([value,expected])=>assert.ok(U.loadingProgramsHtml(value).includes('>'+expected+'%</span>')));
});
test('two-line loading markup shows programs and log parsing',()=>{
  const html=U.loadingProgramsHtml(25,75);
  ['Loading Programs...','Parsing Log Dependencies...','25.0%','75.0%','rail-loading-stack'].forEach(text=>assert.ok(html.includes(text),text));
  assert.strictEqual(html.split('role="status"').length-1,1);
  assert.ok(U.loadingProgramsHtml(25,'none').includes('no logs'));
  const done=U.loadingProgramsHtml(25,100);
  assert.ok(done.includes('>100%</span>'));assert.strictEqual(done.split('class="spinner"').length-1,1);
  assert.ok(!U.loadingProgramsHtml(25).includes('Parsing Log'));
});
test('log scan percentages',()=>{
  assert.strictEqual(U.logScanPercent(0,0),'none');assert.strictEqual(U.logScanPercent(4,4),100);assert.strictEqual(U.logScanPercent(1,4),25);
});
test('completed loading rows show checks and Done instead of spinners',()=>{
  [[100,100,2,0],[40,100,1,1],[100,'none',2,0],[100,undefined,1,0]].forEach(([programs,logs,checks,spinners])=>{
    const html=U.loadingProgramsHtml(programs,logs);
    assert.strictEqual(html.split('class="bs-check"').length-1,checks);
    assert.strictEqual(html.split('>Done<').length-1,checks);
    assert.strictEqual(html.split('class="spinner"').length-1,spinners);
    assert.strictEqual(html.split('role="status"').length-1,1);
    assert.strictEqual(html.split('aria-live="polite"').length-1,1);
    if(logs==='none') assert.ok(html.includes('no logs'));
  });
});
assert.ok(!U.loadingProgramsHtml(100).includes('100.0%'));
console.log(passed+' passed');
