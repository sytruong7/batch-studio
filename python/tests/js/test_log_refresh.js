/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const fs=require('fs');
const path=require('path');
const vm=require('vm');
const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
const refresh=source.slice(source.indexOf('  function refreshStudy('),source.indexOf('  /* ------------------------------------------------------------ render */'));
const log=source.slice(source.indexOf('  function openLog('),source.indexOf('  function scheduleTail('));
let passed=0;
async function test(name,fn) { await fn();passed++;console.log('ok - '+name); }
function setup(tab='log',opened=true,remove=false) {
  const busy=new Set(),calls=[],toasts=[];
  const elements={btnRefreshStudy:{classList:{contains:c=>busy.has(c),add:c=>busy.add(c),remove:c=>busy.delete(c)}},
    logView:{innerHTML:'old log',scrollTop:180},logCounts:{innerHTML:'old counts'},logMeta:{textContent:'old meta'}};
  const S={root:'/study',tab,focus:'dm.r',logFor:'dm.r',logModel:{old:true},programs:[{name:'dm.r'}]};
  let nav=0;
  const env={S,$:id=>elements[id],openStudy:async()=>{if(remove)S.focus=null;return opened;},
    openLog:(name,kind,opts)=>calls.push({name,kind,opts,logFor:S.logFor}),toast:text=>toasts.push(text),updateLogNav:()=>nav++};
  vm.createContext(env);vm.runInContext(refresh,env);
  return {env,S,elements,calls,toasts,busy,nav:()=>nav};
}
(async()=>{
  await test('Log Refresh rescans and reloads the open log with scroll preservation',async()=>{
    const h=setup();await h.env.refreshStudy();assert.equal(h.calls.length,1);
    assert.deepStrictEqual(JSON.parse(JSON.stringify(h.calls[0])),{name:'dm.r',kind:null,opts:{keepScroll:true},logFor:null});
    assert.deepStrictEqual(h.toasts,['Refreshed: 1 programs']);assert.equal(h.elements.btnRefreshStudy.disabled,false);assert.equal(h.busy.size,0);
  });
  await test('other tabs retain the existing Refresh behaviour',async()=>{
    const h=setup('order');await h.env.refreshStudy();assert.equal(h.calls.length,0);assert.deepStrictEqual(h.toasts,['Refreshed: 1 programs']);
  });
  await test('a removed program clears the open log and navigation',async()=>{
    const h=setup('log',true,true);await h.env.refreshStudy();assert.equal(h.calls.length,0);assert.equal(h.S.logModel,null);
    assert.ok(h.elements.logView.innerHTML.includes('Select a program to see its log.'));
    assert.equal(h.elements.logCounts.innerHTML,'');assert.equal(h.elements.logMeta.textContent,'');assert.equal(h.nav(),1);
  });
  await test('a failed scan does not reload the log',async()=>{
    const h=setup('log',false);await h.env.refreshStudy();assert.equal(h.calls.length,0);assert.equal(h.toasts.length,0);assert.equal(h.busy.size,0);
  });
  await test('openLog restores scrolling without overriding jumps or running tails',async()=>{
    async function check(running,kind,keepScroll,expected,jumpExpected) {
      const elements={logView:{scrollTop:180,scrollHeight:900},logMeta:{},logCounts:{},logOnlyIssues:{checked:false},logSearchInput:{value:''}};
      let seeks=0;
      const env={S:{byName:{'dm.r':{path:'/study/dm.r',log:{path:'/study/dm.log'}}},runRows:running?{'dm.r':{status:'Running'}}:{}},
        $:id=>elements[id],q:encodeURIComponent,location:{hash:'#L4'},
        api:async()=>({found:true,logPath:'/study/dm.log',lineCount:50}),
        LV:{create:()=>({onlyIssues:()=>{},firstIssue:()=>17,seek:(kind,n)=>{assert.equal(kind,'error');assert.equal(n,17);seeks++;}}),countsHtml:()=>''},U:{baseName:()=> 'dm.log',shortTime:()=>''},
        paintLog:after=>{elements.logView.scrollTop=0;after();},scheduleTail:()=>{},
        updateLogNav:()=>{},scrollToLine:()=>{elements.logView.scrollTop=60;}};
      vm.createContext(env);vm.runInContext(log,env);env.openLog('dm.r',kind,{keepScroll});
      await Promise.resolve();await Promise.resolve();
      assert.equal(elements.logView.scrollTop,expected);assert.equal(seeks,jumpExpected);
    }
    await check(false,null,true,180,0);await check(true,null,true,900,0);
    await check(false,'error',true,60,1);await check(false,null,false,60,0);
  });
  console.log(passed+' passed');
})().catch(err=>{console.error(err);process.exitCode=1;});
