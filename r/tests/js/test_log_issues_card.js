/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert'),fs=require('fs');
const LV=require('../../www/js/bs-logview.js'),E=require('../../www/js/bs-export.js');
const payload=require('../fixtures/log_payload_mixed.json');
// Obtain the existing export rows before the shared builder is exposed.
const rows=E.logSheets({mode:'single',name:'adsl.sas',payload}).find(s=>s.name==='Issues').rows;
const table=LV.issuesTableHtml(rows);
const body=table.html.split('<tbody>')[1].split('</tbody>')[0];
assert.strictEqual((body.match(/<tr>/g)||[]).length,8);
assert.strictEqual((body.match(/pill-error/g)||[]).length,1);
assert.strictEqual((body.match(/pill-warning/g)||[]).length,2);
assert.strictEqual(table.shown,8);assert.strictEqual(table.total,8);assert.strictEqual(table.matched,8);
const hit=LV.issuesTableHtml(rows,{query:'TRT01A'});
assert.strictEqual(hit.matched,1);assert.ok(hit.html.includes('<mark class="log-hit">TRT01A</mark>'));
const unsafe=LV.issuesTableHtml([['<script>','NOTE',1,'a<b & "quoted"','']],{query:'<'});
assert.ok(!unsafe.html.includes('<script>'));assert.ok(!unsafe.html.includes('a<b'));
assert.ok(unsafe.html.includes('<mark class="log-hit">&lt;</mark>'));
const capped=LV.issuesTableHtml(rows,{limit:3});
assert.strictEqual(capped.shown,3);assert.ok(capped.html.includes('Showing 3 of 8'));
assert.strictEqual(LV.issuesTableHtml(Array.from({length:1001},()=>rows[0])).shown,1000);
['adsl','warning','20','TRT01A','Yes'].forEach(query=>assert.ok(LV.issuesTableHtml(rows,{query}).matched>0,query));
assert.strictEqual(LV.issuesTableHtml(rows,{query:'absent'}).shown,0);
const source=fs.readFileSync('www/js/bs-app.js','utf8');
const summary=source.slice(source.indexOf('  function renderLogSummary('),source.indexOf('  function drillLog('));
['logIssuesCard','btnLogIssuesSearch','btnLogIssuesExpand'].forEach(id=>assert.ok(summary.includes(id),id));
const keyboard=source.slice(source.indexOf('    // keyboard'));
assert.ok(keyboard.includes('logIssuesSearchInput'));
assert.ok(keyboard.includes('toggleLogIssuesSearch(true)'));
console.log('ok - Log Issues table matches exported rows, escapes highlights and caps rendering');

const U=require('../../www/js/bs-util.js'),HI=require('../../www/js/bs-history.js'),vm=require('vm');
assert.strictEqual(HI.markText,U.markText,'History retains the shared highlighting alias');
const elements={},classes=new Set(),handlers={},S={tab:'log',logIssueRows:rows,logIssuesQuery:'',logIssuesExpanded:false};
function el(id) {return elements[id]||(elements[id]={hidden:false,value:'',focusCount:0,
  focus(){this.focusCount++;},setAttribute(key,value){this[key]=value;},
  classList:{toggle:(key,on)=>on?classes.add(key):classes.delete(key)}});}
const env={S,LV,U,$:el,clearTimeout:()=>{},document:{querySelector:()=>null,
  addEventListener:(kind,handler)=>handlers[kind]=handler}};
vm.createContext(env);
const start=source.indexOf('  var logIssuesSearchTimer');
vm.runInContext(source.slice(start,source.indexOf('  function renderLogSummary(',start)),env);
env.renderLogIssues();assert.strictEqual(el('logIssuesCounter').textContent,'8 of 8 issues');
env.toggleLogIssuesSearch(true);assert.strictEqual(el('logIssuesSearch').hidden,false);
S.logIssuesQuery='TRT01A';env.renderLogIssues();assert.strictEqual(el('logIssuesCounter').textContent,'1 of 8 issues');
env.setLogIssuesExpanded(true);assert.ok(classes.has('is-expanded'));
assert.strictEqual(el('btnLogIssuesExpand')['aria-pressed'],'true');
const keyStart=source.indexOf("    document.addEventListener('keydown',",source.indexOf('    // keyboard'));
vm.runInContext(source.slice(keyStart,source.indexOf('    });',keyStart)+7),env);
const press=(key,ctrlKey=false)=>handlers.keydown({key,ctrlKey,preventDefault:()=>{},target:{tagName:'INPUT'}});
press('Escape');assert.strictEqual(S.logIssuesExpanded,false);assert.ok(!classes.has('is-expanded'));
assert.strictEqual(el('btnLogIssuesExpand')['aria-pressed'],'false');
press('Escape');assert.strictEqual(S.logIssuesQuery,'');assert.strictEqual(el('logIssuesSearch').hidden,true);
press('f',true);assert.strictEqual(el('logIssuesSearch').hidden,false);assert.ok(el('logIssuesSearchInput').focusCount>0);
let singleSearch=0;env.toggleLogSearch=on=>{if(on)singleSearch++;};el('logSummary').hidden=true;
press('f',true);assert.strictEqual(singleSearch,1,'single log search remains unchanged');
console.log('ok - Issues card filters and counts, expands/restores, and routes keyboard search by view');
