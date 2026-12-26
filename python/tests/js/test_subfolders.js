/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const RL=require('../../www/js/bs-runlist.js');
let passed=0;
function test(name,fn){fn();passed++;console.log('ok - '+name);}
test('subfolder detection ignores top-folder and empty studies',()=>{
  assert.strictEqual(RL.hasSubfolders([{folder:'.'},{folder:'.'}]),false);
  assert.strictEqual(RL.hasSubfolders([{folder:'.'},{folder:'pgm/adam'}]),true);
  assert.strictEqual(RL.hasSubfolders([]),false);
  assert.strictEqual(RL.hasSubfolders([{folder:''}]),false);
});
test('Hide keeps only top-folder programs and Show restores nested programs',()=>{
  assert.strictEqual(RL.railVisible({name:'dm.sas',folder:'.'},'',false),true);
  assert.strictEqual(RL.railVisible({name:'adsl.sas',folder:'adam'},'',false),false);
  assert.strictEqual(RL.railVisible({name:'adsl.sas',folder:'adam'},'',true),true);
  assert.strictEqual(RL.railVisible({name:'dm.sas',folder:''},'',false),true);
});
test('subfolder visibility combines with case-insensitive name and folder search',()=>{
  const nested={name:'adsl.sas',folder:'adam'};
  assert.strictEqual(RL.railVisible(nested,'ads',true),true);
  assert.strictEqual(RL.railVisible(nested,'ADAM',true),true);
  assert.strictEqual(RL.railVisible(nested,'zz',true),false);
  assert.strictEqual(RL.railVisible({name:'dm.sas',folder:'.'},'zz',false),false);
  assert.strictEqual(RL.railVisible(nested,'ads',false),false);
});
console.log(passed+' passed');
