/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert'),fs=require('fs'),vm=require('vm');
const source=fs.readFileSync('www/js/bs-app.js','utf8');
assert.ok(source.includes("trendLabel('notes')"));
assert.ok(source.includes('function showLogTab('),'summary mode entry point exists');
const code=source.slice(source.indexOf('  function showLogTab('),source.indexOf('  function openLog('));
const C=require('../../www/js/bs-charts.js'),U=require('../../www/js/bs-util.js');
const LV=require('../../www/js/bs-logview.js'),BSExport=require('../../www/js/bs-export.js');
function setup(){
 const els={},requests=[],opened=[],head={prepend:()=>{}},S={tab:'log',root:'/s',focus:'a.sas',runRows:{},runs:[],logSummaryToken:0,logSummaryCache:{},byName:{'a.sas':{path:'/s/a.sas',log:{modifiedAt:'1'}},'b.sas':{path:'/s/b.sas',log:{modifiedAt:'1'}}}};
 let names=['a.sas','b.sas'];
 function el(id){return els[id]||(els[id]={innerHTML:'',hidden:false,contains:()=>true,querySelectorAll:()=>[],querySelector:()=>null,appendChild:()=>{},addEventListener:()=>{},setAttribute:()=>{},classList:{toggle:()=>{}}});}
 const env={S,U,LV,BSExport,BSCharts:{...C,mount:()=>{},destroyIn:()=>{}},q:encodeURIComponent,runOrder:()=>names,$:el,clearTimeout:()=>{},openLog:(name,kind)=>opened.push({name,kind}),document:{querySelector:()=>head,createElement:()=>({})},api:(method,url)=>{requests.push(url);return Promise.resolve({found:true,actionable:{errors:2,warnings:0},counts:{notes:5}});}};
 vm.createContext(env);vm.runInContext(code,env);return {env,S,els,requests,opened,names:n=>{names=n;}};
}
(async()=>{
 let h=setup();await h.env.showLogTab();assert.strictEqual(h.opened.length,0);assert.strictEqual(h.requests.filter(x=>x.startsWith('/api/log')).length,2);assert.ok(h.els.logSummary.innerHTML.includes('Log summary'));
 const html=h.els.logSummary.innerHTML;
 assert.ok(/data-summary-kind="error"[^>]*>2<\/button>/.test(html));
 assert.ok(/data-summary-kind="note"[^>]*>5<\/button>/.test(html));
 assert.ok(!html.includes('data-summary-kind="warning"'));
 assert.ok(html.includes('</button></td><td>0</td><td>'));
 assert.ok(html.includes('aria-label="Open a.sas at the first error (2)"'));
 await h.env.drillLog('a.sas','warning');
 assert.deepStrictEqual(h.opened.pop(),{name:'a.sas',kind:'warning'});
 h.S.logDrill=null;
 h.names(['b.sas']);await h.env.showLogTab();assert.deepStrictEqual(h.opened.pop(),{name:'b.sas',kind:undefined});
 h.names(['a.sas','b.sas']);h.S.logDrill='b.sas';await h.env.showLogTab();assert.deepStrictEqual(h.opened.pop(),{name:'b.sas',kind:undefined});
 const LV=require('../../www/js/bs-logview.js'),mixed=require('../fixtures/log_payload_mixed.json');
 const logCode=source.slice(source.indexOf('  function openLog('),source.indexOf('  function scheduleTail('));
 for (const [kind,target,counter] of [['warning',20,'2 / 2'],['error',17,'1 / 1'],['note',3,null]]) {
   const els={},scrolled=[];
   const S={byName:{'a.sas':{log:{path:'/s/a.log'}}},runRows:{}};
   const el=id=>els[id]||(els[id]={value:'',checked:false,scrollTop:99});
   const env={S,LV,U,$:el,q:encodeURIComponent,api:()=>Promise.resolve(mixed),
     paintLog:after=>after(),scheduleTail:()=>{},scrollToLine:n=>scrolled.push(n),
     updateLogNav:()=>{if(counter)assert.strictEqual(S.logModel.counter(kind),counter);}};
   vm.createContext(env);vm.runInContext(logCode,env);env.openLog('a.sas',kind);await Promise.resolve();
   assert.deepStrictEqual(scrolled,[target]);assert.strictEqual(S.logModel.state.target,target);
 }
 {
   const els={},S={byName:{'a.sas':{log:{path:'/s/a.log'}}},runRows:{}};
   const env={S,LV,U,$:id=>els[id]||(els[id]={value:'',checked:false,scrollTop:99}),q:encodeURIComponent,
     api:()=>Promise.resolve({...mixed,issues:[],lineNumbers:{}}),paintLog:after=>after(),
     scheduleTail:()=>{},scrollToLine:()=>assert.fail('empty positions must open at top'),updateLogNav:()=>{}};
   vm.createContext(env);vm.runInContext(logCode,env);env.openLog('a.sas','warning');await Promise.resolve();
   assert.strictEqual(els.logView.scrollTop,0);
 }
 for (const previousNotes of [undefined,0]) {
   const trend=setup();trend.S.runs=[{runId:'new'},{runId:'old'}];
   trend.env.api=(method,url)=>Promise.resolve(url.startsWith('/api/runs/')?
     {runId:url.split('/').pop(),programs:[{name:'a.sas',status:'Ran',issues:{errors:0,warnings:1,
       ...(url.endsWith('/new')?{notes:2}:previousNotes===undefined?{}:{notes:previousNotes})}}]}:
     {found:true,actionable:{errors:0,warnings:1},counts:{notes:2}});
   await trend.env.showLogTab();
   assert.ok(trend.els.logSummary.innerHTML.includes(previousNotes===undefined?'Notes —':'Notes ▲ +2'));
   assert.ok(trend.els.logSummary.innerHTML.includes('border-color:#1f4e9c'));
 }
 h=setup();const pending=[];h.env.api=()=>new Promise(r=>pending.push(r));
 const first=h.env.showLogTab();await Promise.resolve();
 const second=h.env.showLogTab();await Promise.resolve();
 const payload=n=>({found:true,actionable:{errors:n,warnings:0},counts:{notes:0}});
 pending.slice(2).forEach(r=>r(payload(9)));await second;const painted=h.els.logSummary.innerHTML;
 pending.slice(0,2).forEach(r=>r(payload(1)));await first;assert.strictEqual(h.els.logSummary.innerHTML,painted);
 console.log('ok - log summary mode, single selection, drill-in and stale response protection');
})().catch(e=>{console.error(e);process.exitCode=1;});
