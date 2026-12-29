/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const fs=require('fs');
const path=require('path');
const vm=require('vm');
const U=require('../../www/js/bs-util.js');
const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
const code=source.slice(source.indexOf('  function openStudy('),source.indexOf('  function loadPlan('))+
  source.slice(source.indexOf('  function openStudyDialog('),source.indexOf('  function loadDir('));
const elements={},calls=[],timers=[],listeners={},browsed=[];
const S={root:'/s/a',recent:[{root:'/s/a',name:'Nightly'},{root:'/s/b',name:'b'}]};
function element(id) {
  if (!elements[id]) {
    const classes=new Set(),attributes={};
    elements[id]={value:'',textContent:'',hidden:false,
      classList:{add:name=>classes.add(name),remove:name=>classes.delete(name),contains:name=>classes.has(name)},
      setAttribute:(name,value)=>{attributes[name]=value;},removeAttribute:name=>{delete attributes[name];},getAttribute:name=>attributes[name],
      showModal:()=>{},focus:()=>{}};
  }
  return elements[id];
}
const env={S,U,setTimeout:(fn,ms)=>{timers.push({fn,ms});return timers.length;},clearTimeout:()=>{},window:{addEventListener:(name,fn)=>{listeners[name]=fn;},removeEventListener:(name)=>{delete listeners[name];}},$:element,
  api:(method,url,body)=>{calls.push({method,url,body});return new Promise(()=>{});},browseTo:root=>{browsed.push(root);},toast:()=>{},updateRunState:()=>{}};
vm.createContext(env);vm.runInContext(code,env);
let passed=0;
function test(name,fn){fn();passed++;console.log('ok - '+name);}
function body(){return JSON.parse(JSON.stringify(calls[calls.length-1].body));}
test('plain scans omit the optional name',()=>{env.openStudy('/s/a');assert.deepStrictEqual(body(),{root:'/s/a'});});
test('named scans include the Batch Name',()=>{env.openStudy('/s/a','Nightly');assert.deepStrictEqual(body(),{root:'/s/a',name:'Nightly'});});
test('opening the dialog prefills the saved name',()=>{env.openStudyDialog();assert.strictEqual(elements.studyBatchName.value,'Nightly');assert.strictEqual(S.batchNameEdited,false);});
test('path changes leave the folder list in place while a button is pressed',()=>{
  elements.studyPath.value='/s/b';
  S.studyPointerDown=false;
  env.studyPathChanged();
  assert.deepStrictEqual(browsed,['/s/a','/s/b']);
  S.studyPointerDown=true;
  elements.studyPath.value='/s/a';
  env.studyPathChanged();
  assert.deepStrictEqual(browsed,['/s/a','/s/b']);
  assert.strictEqual(elements.studyBatchName.value,'Nightly');
  S.studyPointerDown=false;
});
test('default and unknown folder names leave the field blank',()=>{
  elements.studyPath.value='/s/b';env.syncBatchName();assert.strictEqual(elements.studyBatchName.value,'');
  elements.studyPath.value='/s/new';env.syncBatchName();assert.strictEqual(elements.studyBatchName.value,'');
});
test('browsing does not overwrite a name edited by the user',()=>{
  S.batchNameEdited=true;elements.studyBatchName.value='Typed name';elements.studyPath.value='/s/a';env.syncBatchName();assert.strictEqual(elements.studyBatchName.value,'Typed name');
});
test('dialog submission trims the name',()=>{
  elements.studyBatchName.value='  My batch ';env.submitStudyDialog();assert.deepStrictEqual(body(),{root:'/s/a',name:'My batch'});
  // The scan above stays pending in this fixture. Start a separate submission.
  elements.studySubmit.disabled=false;
  elements.studyBatchName.value='  ';env.submitStudyDialog();assert.deepStrictEqual(body(),{root:'/s/a'});
});
test('Batch Name is an optional capped field above Folder path',()=>{
  const html=fs.readFileSync(path.join(__dirname,'../../www/index.html'),'utf8');
  assert.ok(html.indexOf('id="studyBatchName"')>=0);
  assert.ok(html.indexOf('id="studyBatchName"')<html.indexOf('id="studyPath"'));
  const input=html.match(/<input[^>]*id="studyBatchName"[^>]*>/)[0];
  assert.ok(input.includes('maxlength="80"'));assert.ok(!input.includes('required'));
});
test('dialog scans show delayed Loading Programs and react to progress',()=>{
  elements.studySubmit.disabled=false;
  elements.studyPath.value='/s/a';elements.studyBatchName.value='Nightly';env.submitStudyDialog();
  const timer=timers[timers.length-1];assert.strictEqual(timer.ms,250);timer.fn();
  assert.ok(elements.railTree.innerHTML.includes('Loading Programs...'));assert.ok(elements.railTree.innerHTML.includes('1.0%'));
  listeners['bs-scan-progress']({detail:{done:63,total:1000}});assert.ok(elements.railTree.innerHTML.includes('6.3%'));
  listeners['bs-scan-progress']({detail:{done:62,total:1000}});assert.ok(elements.railTree.innerHTML.includes('6.3%'),'progress never goes backwards');
  listeners['bs-scan-progress']({detail:{done:63,total:1000,logsDone:1,logsTotal:4}});
  assert.ok(elements.railTree.innerHTML.includes('Parsing Log Dependencies...'));assert.ok(elements.railTree.innerHTML.includes('25.0%'));
  listeners['bs-scan-progress']({detail:{done:63,total:1000,logsDone:0,logsTotal:4}});assert.ok(elements.railTree.innerHTML.includes('25.0%'),'log progress never goes backwards');
});
async function savedNamePrefills() {
  Object.assign(env,{api:async()=>({root:'/s/new',name:'New nightly',programs:[]}),loadPlan:async()=>{},
    renderAll:()=>{},loadSchedules:()=>{},loadRuns:()=>{},document:{},localStorage:{setItem:()=>{}},LS_STUDY:'study'});
  await env.openStudy('/s/new','New nightly');env.openStudyDialog();
  assert.strictEqual(elements.studyBatchName.value,'New nightly','newly saved names prefill without opening the recent menu');
  passed++;console.log('ok - reopening the dialog immediately keeps a newly saved name');
  let resolveScan,resolvePlan,rendered=0;
  env.api=()=>new Promise(resolve=>{resolveScan=resolve;});
  env.loadPlan=()=>new Promise(resolve=>{resolvePlan=resolve;});
  env.renderAll=()=>{rendered++;};
  const opening=env.openStudy('/s/done','',{showLoading:true});
  timers[timers.length-1].fn();
  listeners['bs-scan-progress']({detail:{done:8,total:8,logsDone:4,logsTotal:4}});
  assert.strictEqual(elements.railTree.innerHTML.split('class="bs-check"').length-1,2);
  resolveScan({root:'/s/done',name:'Done study',programs:[]});
  await Promise.resolve();
  const hold=timers[timers.length-1];assert.strictEqual(hold.ms,600);
  resolvePlan();await Promise.resolve();await Promise.resolve();
  assert.strictEqual(rendered,0,'programs stay hidden until the checks have been displayed');
  hold.fn();await opening;assert.strictEqual(rendered,1);
  passed++;console.log('ok - completed loading rows remain visible until the 600 ms hold finishes');
  const slowOpening=env.openStudy('/s/slow','',{showLoading:true});
  timers[timers.length-1].fn();
  resolveScan({root:'/s/slow',name:'Slow study',programs:[]});await Promise.resolve();
  const slowHold=timers[timers.length-1];assert.strictEqual(slowHold.ms,600);
  slowHold.fn();await Promise.resolve();await Promise.resolve();
  assert.strictEqual(rendered,1,'finishing the hold still waits for the plan');
  const timerCount=timers.length;
  resolvePlan();await slowOpening;
  assert.strictEqual(rendered,2);assert.strictEqual(timers.length,timerCount,'no extra hold after a slow plan');
  passed++;console.log('ok - loading hold runs in parallel with a slower plan');
  env.loadPlan=async()=>{};
  const fastOpening=env.openStudy('/s/fast','',{showLoading:true});
  const fastTimerCount=timers.length;
  resolveScan({root:'/s/fast',name:'Fast study',programs:[]});await fastOpening;
  assert.strictEqual(timers.length,fastTimerCount,'fast scans do not create a completion hold');
  assert.strictEqual(rendered,3);
  passed++;console.log('ok - scans finishing before the loader appears have no completion delay');
  S.root='/s/a';elements.navLabel.textContent='Original';
  env.loadPlan=()=>new Promise(resolve=>{resolvePlan=resolve;});
  const switching=env.openStudy('/s/b');
  assert.ok(element('btnStudyMenu').classList.contains('is-loading'));
  assert.strictEqual(elements.btnStudyMenu.disabled,true);
  assert.strictEqual(elements.navLabel.getAttribute('aria-busy'),'true');
  assert.strictEqual(elements.navLabel.textContent,'Original');
  resolveScan({root:'/s/b',name:'B',programs:[]});await Promise.resolve();
  assert.strictEqual(elements.navLabel.textContent,'Original','keep the old name while the plan loads');
  env.renderAll=()=>{assert.strictEqual(elements.navLabel.textContent,'Original','redraw before swapping the name');};
  resolvePlan();await switching;
  assert.strictEqual(elements.navLabel.textContent,'B');assert.strictEqual(elements.navLabel.title,'/s/b');
  assert.ok(!elements.btnStudyMenu.classList.contains('is-loading'));assert.strictEqual(elements.btnStudyMenu.disabled,false);
  assert.strictEqual(elements.navLabel.getAttribute('aria-busy'),undefined);
  passed++;console.log('ok - study switch shows a spinner immediately and swaps the name after rendering');
  env.renderAll=()=>{};env.loadPlan=async()=>{};
  const sameStudy=env.openStudy(S.root);
  assert.ok(!elements.btnStudyMenu.classList.contains('is-loading'));
  assert.strictEqual(elements.navLabel.getAttribute('aria-busy'),undefined);
  resolveScan({root:S.root,name:'B',programs:[]});await sameStudy;
  passed++;console.log('ok - same-study reloads show no study switch spinner');
  for (const planFails of [false,true]) {
    env.api=planFails?async()=>({root:'/s/plan-error',name:'Loaded scan',programs:[]}):()=>Promise.reject(new Error('scan failed'));
    env.loadPlan=()=>Promise.reject(new Error('plan failed'));
    assert.strictEqual(await env.openStudy(planFails?'/s/plan-error':'/s/missing'),false);
    assert.strictEqual(elements.navLabel.textContent,planFails?'Loaded scan':'B');
    assert.ok(!elements.btnStudyMenu.classList.contains('is-loading'));assert.strictEqual(elements.btnStudyMenu.disabled,false);
    assert.strictEqual(elements.navLabel.getAttribute('aria-busy'),undefined);
  }
  passed++;console.log('ok - scan failures retain the old name and plan failures match the loaded root; both clear the spinner');
  for (const hadStudy of [false,true]) {
    let reject,removed=0,restored=0;
    S.root=hadStudy?'/s/a':'';
    env.api=()=>new Promise((resolve,no)=>{reject=no;});
    env.renderRail=()=>{restored++;};
    env.window.removeEventListener=()=>{removed++;};
    const opening=env.openStudy('/s/missing','',{showLoading:true});
    timers[timers.length-1].fn();reject(new Error('missing study'));await opening;
    assert.strictEqual(removed,1);assert.strictEqual(restored,hadStudy?1:0);
    if(!hadStudy){assert.strictEqual(elements.emptyState.hidden,false);assert.strictEqual(elements.appFrame.hidden,true);}
  }
  passed++;console.log('ok - failed dialog scans clean up and restore the previous or empty view');
  console.log(passed+' passed');
}
savedNamePrefills().catch(err=>{console.error(err);process.exitCode=1;});
