/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert'), fs = require('fs');
const HI = require('../../www/js/bs-history.js');
const parallelRun = { runId: 'r-waves', options: { executionMode: 'waves' } };
assert.deepStrictEqual(HI.matchRuns([parallelRun], {}, 'parallel'), ['r-waves']);

const detailRecord = {"runId":"r1","user":{"id":"truongs"},"options":{"failurePolicy":"stop","executionMode":"waves","maxWorkers":4},"programs":[{"name":"adsl.sas","wave":2,"status":"Ran","runtime":"3.0s","issues":{"errors":0,"warnings":2}}]};
const detailSnapshot = "<div class=\"detail-title\">r1</div><dl class=\"ctx-lines bs-run-meta\"><div><dt>started</dt><dd class=\"mono\"> · </dd></div><div><dt>options</dt><dd class=\"mono\">Parallel Group · stop · 4 simultaneous jobs</dd></div><div><dt>result</dt><dd>0 ran · 0 errors · 0 skipped · 0 cancelled</dd></div><div><dt>by</dt><dd class=\"mono\">truongs · </dd></div></dl><div class=\"version-actions\"><button type=\"button\" class=\"btn btn-xs primary\" data-rerun=\"failed\">Re-run failed and skipped</button><button type=\"button\" class=\"btn btn-xs\" data-rerun=\"same\">Re-run same selection</button></div><div class=\"table-scroll bs-history-table\"><table class=\"row-grid\"><thead><tr><th>#</th><th>Program</th><th>Group</th><th>Status</th><th>Started</th><th>Runtime</th></tr></thead><tbody><tr><td class=\"mono\">1</td><td class=\"mono\"><button type=\"button\" class=\"bs-link mono\" data-open=\"adsl.sas\">adsl.sas</button></td><td class=\"mono\">g2</td><td><span class=\"bs-done\"><svg class=\"bs-check\" viewBox=\"0 0 16 16\" aria-hidden=\"true\"><path d=\"M3 8.5l3 3 7-7\"/></svg><span class=\"pill pill-warning\">2 warnings</span></span></td><td class=\"mono\"></td><td class=\"mono\">3.0s</td></tr></tbody></table></div>";
const detailRuns = [{runId:'r1',source:'manual',summary:{}}];
for (const query of ['truongs','stop','parallel','g2','2 warnings','3.0s']) {
  assert.deepStrictEqual(HI.matchRuns(detailRuns,{r1:detailRecord},query),['r1'],query);
}
for (const query of ['failed','by','same selection']) {
  assert.deepStrictEqual(HI.matchRuns(detailRuns,{r1:detailRecord},query),[],query+' is fixed UI text');
}
const markedDetail=HI.markHtml(HI.renderDetail(detailRecord),'adsl');
assert.strictEqual(markedDetail.count,1);
assert.strictEqual(HI.markHtml(HI.renderDetail(detailRecord),'Program').count,0);
assert.ok(markedDetail.html.includes('<mark class="log-hit is-current">adsl</mark>'));
assert.ok(markedDetail.html.includes('data-open="adsl.sas"'));
assert.deepStrictEqual(HI.markHtml('<b>a&amp;b</b>','&'),{html:'<b>a<mark class="log-hit is-current">&amp;</mark>b</b>',count:1});
assert.strictEqual(HI.renderDetail(detailRecord).replace(/ data-nosearch/g,''),detailSnapshot);
assert.deepStrictEqual(HI.markHtml('<div data-nosearch><b>hit</b><span>hit</span></div><i title="hit">hit HIT</i>','hit'),
  {html:'<div data-nosearch><b>hit</b><span>hit</span></div><i title="hit"><mark class="log-hit is-current">hit</mark> <mark class="log-hit">HIT</mark></i>',count:2});
assert.strictEqual(HI.markHtml('<b>&lt;&gt;&quot;&#39;&amp;</b>','<>').count,1);
assert.strictEqual(HI.markHtml(detailSnapshot,'').html,detailSnapshot);
assert.ok(!HI.detailText(detailRecord).includes('Re-run'));
console.log('ok - History detail search covers visible values and preserves markup, attributes and fixed labels');

const runs = [
  {runId:'r-1',source:'manual',summary:{total:5,ran:2,skipped:2}},
  {runId:'r-2',source:'schedule:s-1'}
];
const records = {'r-2':{programs:[{name:'adsl.sas',status:'Error',skipReason:'upstream failed'}]}};
assert.deepStrictEqual(HI.matchRuns(runs, records, 'adsl'), ['r-2']);
assert.deepStrictEqual(HI.matchRuns(runs, records, 'MANUAL'), ['r-1']);
assert.deepStrictEqual(HI.matchRuns(runs, records, 'skipped'), ['r-1','r-2']);
assert.deepStrictEqual(HI.matchRuns(runs, records, 'upstream'), ['r-2']);
assert.deepStrictEqual(HI.matchRuns(runs, records, ''), []);
assert.strictEqual(HI.markText('a<b', '<'), 'a<mark class="log-hit">&lt;</mark>b');
assert.strictEqual(HI.markText('Aa & aa', 'aa'), '<mark class="log-hit">Aa</mark> &amp; <mark class="log-hit">aa</mark>');
const list = HI.renderList(runs, null, Date.now(), {query:'manual',matches:['r-1']});
assert.ok(/data-run="r-2"[^>]*\bhidden/.test(list));
assert.ok(list.slice(0,list.indexOf('data-run="r-2"')).includes('<mark class="log-hit">manual</mark>'));
const detail = HI.renderDetail({runId:'r-2',options:{},programs:[
  {name:'adsl.sas',wave:0,status:'Error'}, {name:'dm.sas',wave:0,status:'Ran'}
]}, {query:'adsl'});
assert.strictEqual((detail.match(/<tr class="is-target">/g)||[]).length,1);
assert.ok(detail.includes('<mark class="log-hit">adsl</mark>.sas'));
const source = fs.readFileSync('www/js/bs-app.js','utf8');
const keyboard = source.slice(source.indexOf('    // keyboard'));
assert.ok(keyboard.includes("S.tab === 'history'"));
assert.ok(keyboard.includes('historySearchInput'));
console.log('ok - History search matches runs and programs, escapes highlights and filters rows');

const vm = require('vm');
const appCode = source.slice(source.indexOf('  var historyResizeObserver'), source.indexOf('  /* --------------------------------------------------------------- run */'));
function harness() {
  const scrolls = [], elements = {}, S = {root:'/study',runs:[],historyOpen:{},historyRecords:{},historyQuery:'adsl',historyMatches:[],historySearchToken:0};
  const el = id => elements[id] || (elements[id] = {hidden:true,innerHTML:'',value:'',
    setAttribute:()=>{},focus:()=>{},querySelector:selector=>({scrollIntoView:opts=>scrolls.push({id,selector,...opts})})});
  const env = {S,HI:{...HI,markOverflow:()=>[]},$:el,window:{},clearTimeout:()=>{},q:encodeURIComponent,
    U:require('../../www/js/bs-util.js'),toast:message=>assert.fail(message)};
  vm.createContext(env);vm.runInContext(appCode,env);
  return {env,S,elements,el,scrolls};
}
(async () => {
  const h=harness();
  let active=0,maximum=0,requests=0;
  h.S.runs=Array.from({length:8},(_,i)=>({runId:'r-'+i,source:'manual'}));
  h.env.api=(method,url)=>{
    requests++;active++;maximum=Math.max(maximum,active);
    return new Promise(resolve=>queueMicrotask(()=>{active--;resolve({runId:url.split('/').pop(),status:'finished',options:{},
      programs:[{name:'adsl.sas',status:'Ran',wave:0}]});}));
  };
  await h.env.searchHistory();await Promise.resolve();
  assert.strictEqual(maximum,4);assert.strictEqual(requests,8);
  assert.strictEqual(h.el('historySearchCounter').textContent,'1 of 8 runs · 1 in details');
  assert.ok(h.el('historyDetail').innerHTML.includes('class="log-hit is-current"'));
  assert.deepStrictEqual(h.scrolls[0],{id:'historyDetail',selector:'.log-hit.is-current',block:'nearest'});
  h.S.historyRecords['r-0'].source='adsl';
  h.env.renderHistory();await Promise.resolve();
  assert.strictEqual(h.el('historySearchCounter').textContent,'1 of 8 runs · 2 in details');
  assert.strictEqual((h.el('historyDetail').innerHTML.match(/<mark class="log-hit/g)||[]).length,2);
  assert.strictEqual(h.scrolls.length,2,'re-render reapplies marks and scrolls the first detail hit');
  await h.env.searchHistory();assert.strictEqual(requests,8);
  h.S.historyRecords['r-7'].status='running';
  await h.env.searchHistory();assert.strictEqual(requests,9);
  h.env.stepHistorySearch(1);assert.strictEqual(h.S.historySel,'r-1');
  h.env.stepHistorySearch(-1);assert.strictEqual(h.S.historySel,'r-0');
  h.env.toggleHistorySearch(false);await Promise.resolve();
  assert.strictEqual(h.S.historyQuery,'');assert.strictEqual(h.el('historySearchCounter').textContent,'');
  assert.ok(!h.el('historyList').innerHTML.includes(' hidden'));
  assert.ok(!h.el('historyDetail').innerHTML.includes('<mark'));
  assert.strictEqual(h.S.historyDetailHits,0);

  const stale=harness(),pending=[];
  stale.S.runs=[{runId:'r-1'}];
  stale.env.api=()=>new Promise(resolve=>pending.push(resolve));
  stale.S.historyQuery='alpha';const old=stale.env.searchHistory();
  stale.S.historyQuery='beta';const fresh=stale.env.searchHistory();
  pending[1]({runId:'r-1',status:'finished',programs:[{name:'beta.sas',status:'Ran'}]});
  await fresh;await Promise.resolve();const painted=stale.el('historyList').innerHTML;
  pending[0]({runId:'r-1',status:'finished',programs:[{name:'alpha.sas',status:'Ran'}]});
  await old;assert.strictEqual(stale.el('historyList').innerHTML,painted);
  assert.strictEqual(stale.S.historyRecords['r-1'].programs[0].name,'beta.sas');
  stale.S.historyQuery='absent';await stale.env.searchHistory();
  assert.strictEqual(stale.el('historySearchCounter').textContent,'No results');
  console.log('ok - History search batches four requests, caches, refetches active runs, navigates and ignores stale replies');
})().catch(err=>{console.error(err);process.exitCode=1;});
