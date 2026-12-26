/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const GR=require('../../www/js/bs-graph.js');
let passed=0;
function test(name,fn){fn();passed++;console.log('ok - '+name);}
const byName={
  'adsl.sas':{reads:[{label:'SDTM.DM'}],writes:[{label:'ADAM.ADSL'}]},
  'ae.sas':{reads:[],writes:[{label:'SDTM.AE'}]}
};
const order=Object.keys(byName);
test('search matches program names and dataset labels case insensitively',()=>{
  [['dm',['adsl.sas']],['ADSL',['adsl.sas']],['ae',['ae.sas']],['',order],['zzz',[]],['  DM ',['adsl.sas']],['reads',[]]].forEach(([q,result])=>assert.deepStrictEqual(GR.matchOrder(order,byName,q),result));
  assert.strictEqual(GR.matchOrder(order,byName,'  '),order);
});
test('highlight escapes text and treats the query literally',()=>{
  assert.strictEqual(GR.highlight('A<b>dm','DM'),'A&lt;b&gt;<mark class="dep-hit">dm</mark>');
  assert.strictEqual(GR.highlight('DM dm','dm'),'<mark class="dep-hit">DM</mark> <mark class="dep-hit">dm</mark>');
  assert.strictEqual(GR.highlight('a.b','.'),'a<mark class="dep-hit">.</mark>b');
  assert.strictEqual(GR.highlight('<img>','img'), '&lt;<mark class="dep-hit">img</mark>&gt;');
  assert.strictEqual(GR.highlight('<b>',' '),'&lt;b&gt;');
});
test('list highlights names and dataset matches, retains all tags and plain titles',()=>{
  const lay=GR.listLayout(['dm.sas'],[],null,{'dm.sas':{reads:[{label:'DM'}],writes:[{label:'OTHER'}]}});
  const html=GR.renderList(lay,{query:'dm'});
  assert.ok(html.includes('reads <mark class="dep-hit">DM</mark>'));
  assert.ok(html.includes('<mark class="dep-hit">dm</mark>.sas'));
  assert.ok(html.includes('writes OTHER'));
  Array.from(html.matchAll(/title="([^"]*)"/g)).forEach(m=>assert.ok(!m[1].includes('<mark')));
  const empty=GR.renderList({rows:[]},{query:'<zzz>'});
  assert.ok(empty.includes('No dependencies match'));assert.ok(empty.includes('&lt;zzz&gt;'));assert.ok(!empty.includes('<zzz>'));
});
console.log(passed+' passed');
