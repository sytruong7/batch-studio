/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Run progress helpers. Run: node tests/js/test_run_progress.js */
'use strict';
const assert = require('assert');
const U = require('../../www/js/bs-util.js');
let passed = 0;
function test(name, fn) { fn(); passed += 1; console.log('ok -', name); }

test('queued and just-started runs begin at one percent', () => {
  assert.strictEqual(U.runPercent(null, 'queued'), 1);
  assert.strictEqual(U.runPercent({ total: 9, finished: 0 }, 'running'), 1);
  assert.strictEqual(U.runPercent({ total: 0, finished: 0 }, 'running'), 1);
});
test('running percentage is floored and stays below one hundred', () => {
  assert.strictEqual(U.runPercent({ total: 9, finished: 3 }, 'running'), 33);
  assert.strictEqual(U.runPercent({ total: 3, finished: 2 }, 'running'), 66);
  assert.strictEqual(U.runPercent({ total: 9, finished: 9 }, 'running'), 99);
  assert.strictEqual(U.runPercent({ total: 9, finished: 20 }, 'running'), 99);
});
test('finished and cancelled runs reach one hundred percent', () => {
  assert.strictEqual(U.runPercent({ total: 9, finished: 9 }, 'finished'), 100);
  assert.strictEqual(U.runPercent({ total: 0, finished: 0 }, 'cancelled'), 100);
  assert.strictEqual(U.runPercent(null, 'finished'), 100);
});
test('busy buttons have a decorative spinner; completed buttons do not', () => {
  const busy = U.runButtonHtml(33, true);
  assert.ok(busy.includes('class="status-spinner" aria-hidden="true"'));
  assert.ok(busy.includes('33%'));
  assert.strictEqual(U.runButtonHtml(100, false), '100%');
  assert.ok(!U.runButtonHtml(100, true).includes('status-spinner'));
});


const line=(event,index,name='',status='',exit='',errors='',warnings='')=>`2026-10-20T10:30:00Z|${event}|${index}|3|${name}|${status}|${exit}|${errors}|${warnings}`;
test('progress starts rows, counts completions and ends at one hundred percent', () => {
  const state={total:0,finished:0,rows:{},ended:false};
  U.applyProgress(state,U.parseProgress([line('run-start',0),line('start',0,'dm.r','Running')]));
  assert.strictEqual(state.total,3);assert.strictEqual(state.rows['dm.r'].status,'Running');
  U.applyProgress(state,U.parseProgress([line('end',1,'dm.r','Ran','0','0','2')]));
  assert.strictEqual(state.finished,1);assert.strictEqual(U.runPercent(state,'running'),33);
  assert.strictEqual(state.rows['dm.r'].issues.warnings,2);
  U.applyProgress(state,U.parseProgress([line('end',1,'dm.r','Ran','0','0','2')]));
  assert.strictEqual(state.finished,1);
  U.applyProgress(state,U.parseProgress([line('run-end',3,'','finished')]));
  assert.strictEqual(state.ended,true);assert.strictEqual(U.runPercent(state,'running'),100);
});
test('progress retains program start and end timestamps', () => {
  const startedAt = '2026-10-31T09:15:00-07:00';
  const endedAt = '2026-10-31T09:16:15-07:00';
  const state = {};
  U.applyProgress(state, U.parseProgress([startedAt + '|start|0|3|dm.r|Running|||']));
  assert.strictEqual(state.rows['dm.r'].startedAt, startedAt);
  U.applyProgress(state, U.parseProgress([endedAt + '|end|1|3|dm.r|Ran|0|0|0']));
  assert.strictEqual(state.rows['dm.r'].startedAt, startedAt);
  assert.strictEqual(state.rows['dm.r'].endedAt, endedAt);
});

test('elapsed time uses whole seconds and pads minutes and seconds as needed', () => {
  assert.strictEqual(U.elapsedLabel(-1000), '0s');
  assert.strictEqual(U.elapsedLabel(0), '0s');
  assert.strictEqual(U.elapsedLabel(59999), '59s');
  assert.strictEqual(U.elapsedLabel(60000), '1m 00s');
  assert.strictEqual(U.elapsedLabel(187000), '3m 07s');
  assert.strictEqual(U.elapsedLabel(3727000), '1h 02m 07s');
});

test('partial, malformed and invalid progress lines are ignored', () => {
  assert.deepStrictEqual(U.parseProgress(['garbage','2026-10-20|start|0|3|dm.r',line('bogus',0),
    line('end','NaN','dm.r','Ran','0'),line('end',4,'dm.r','Ran','0'),line('end',1,'dm.r','Running','0')]),[]);
});


async function pollingChecks() {
  const fs=require('fs'),vm=require('vm');
  const source=fs.readFileSync(require('path').join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const handler=source.slice(source.indexOf('  function prepareRunChime('),source.indexOf('  function cancelRun('));
  function setup(disconnected=false, localRun=false) {
    const S={root:'/study',runRows:{outside:{status:'Ran'}},tab:'order'},requests=[],timers=[],toasts=[],runState={};
    const notes=[];
    class AudioContext {
      constructor() { this.state='suspended'; this.currentTime=1; }
      resume() { this.state='running'; return Promise.resolve(); }
      createOscillator() {
        return {frequency:{},connect(){},start(){notes.push(this.frequency.value);},stop(){}};
      }
      createGain() { return {gain:{setValueAtTime(){},linearRampToValueAtTime(){}},connect(){}}; }
    }
    let reloads=0;
    const env={window:{AudioContext,BSBridge:{state:{disconnected,exiting:false}},location:{href:'http://localhost/',reload:()=>{reloads++;}}},
      fetch:()=>Promise.resolve({ok:true}),S,U,q:encodeURIComponent,$:()=>runState,
      clearTimeout:()=>{},setTimeout:(fn,ms)=>{timers.push({fn,ms});return timers.length;},
      isRunning:()=>S.run && ['queued','running'].includes(S.run.status),
      renderOrder:()=>{},renderRail:()=>{},updateRunState:()=>{},renderLastRunCard:()=>{},
      toast:message=>toasts.push(message),openStudy:()=>Promise.resolve(),loadRuns:()=>{},
      api:(method,url)=>new Promise((resolve,reject)=>requests.push({method,url,resolve,reject}))};
    vm.createContext(env);vm.runInContext(handler,env);
    env.prepareRunChime();
    env.attachRun('r1',localRun);
    return {S,requests,timers,toasts,runState,notes,attachRun:env.attachRun,reloads:()=>reloads};
  }
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  const record={status:'queued',programs:[{name:'dm.r',status:'Not started',issues:{}}],summary:{total:3,finished:0}};
  const h=setup(false,true);h.requests.shift().resolve(record);await flush();
  assert.strictEqual(h.timers[0].ms,1000);h.timers.shift().fn();
  assert.ok(h.requests[0].url.endsWith('/progress?offset=0'));h.requests.shift().reject(new Error('transient'));await flush();
  assert.strictEqual(h.runState.textContent,'reconnecting…');assert.strictEqual(h.timers[0].ms,1000);
  h.timers.shift().fn();h.requests.shift().reject(new Error('transient'));await flush();
  assert.strictEqual(h.timers[0].ms,2000);h.timers.shift().fn();
  h.requests.shift().resolve({exists:true,offset:123,lines:[line('start',0,'dm.r','Running'),line('end',1,'dm.r','Ran','0','0','2')]});await flush();
  assert.strictEqual(h.S.run.summary.finished,1);assert.strictEqual(h.S.runRows['dm.r'].status,'Ran');
  assert.strictEqual(h.S.run.status,'running');
  assert.strictEqual(h.S.runRows.outside.status,'Ran');assert.strictEqual(h.timers[0].ms,1000);
  h.timers.shift().fn();assert.ok(h.requests[0].url.endsWith('/progress?offset=123'));
  h.requests.shift().resolve({exists:true,offset:200,lines:[line('run-end',3,'','finished')]});await flush();
  assert.strictEqual(h.requests[0].url,'/api/runs/r1');h.requests.shift().reject(new Error('record busy'));await flush();
  assert.deepStrictEqual(h.notes,[],'wait for the final run record');
  h.timers.shift().fn();assert.strictEqual(h.requests[0].url,'/api/runs/r1');
  const finished={...record,status:'finished',summary:{total:3,finished:3,ran:3,errors:0,skipped:0}};
  h.requests.shift().resolve(finished);await flush();
  assert.ok(h.toasts.some(t=>t.startsWith('Run finished:')));
  assert.deepStrictEqual(h.notes,[660,880]);
  h.attachRun('r1');h.requests.shift().resolve(finished);await flush();
  assert.deepStrictEqual(h.notes,[660,880],'reattaching to a completed run must stay silent');
  const unattended=setup();unattended.requests.shift().resolve(finished);await flush();
  assert.deepStrictEqual(unattended.notes,[]);
  const cancelled=setup(false,true);
  cancelled.requests.shift().resolve({...finished,status:'cancelled'});await flush();
  assert.deepStrictEqual(cancelled.notes,[]);
  passed++;console.log('ok - the completion chime plays once for a finished run started here');
  const fallback=setup();fallback.requests.shift().resolve({...record,status:'running'});await flush();fallback.timers.shift().fn();
  fallback.requests.shift().resolve({exists:false,offset:0,lines:[]});await flush();
  assert.strictEqual(fallback.requests[0].url,'/api/runs/r1');fallback.requests.shift().resolve({...record,status:'running'});await flush();
  assert.strictEqual(fallback.timers[0].ms,1500);
  const failed=setup();
  for(let i=0;i<10;i++) {
    failed.requests.shift().reject(new Error('offline'));await flush();
    if(i<9) {assert.strictEqual(failed.timers[0].ms,Math.min(8000,1000*2**i));failed.timers.shift().fn();}
  }
  assert.strictEqual(failed.timers.length,0);assert.ok(failed.toasts[0].includes('10 failed attempts'));
  const restarted=setup(true);restarted.requests.shift().reject(new Error('lost session'));await flush();
  assert.strictEqual(restarted.reloads(),1);
  assert.strictEqual(h.reloads(),0);
  passed++;console.log('ok - progress polling retries, recovers, resumes offsets, finalizes and falls back without freezing');
}
async function scheduleRunNow() {
  const fs = require('fs'), vm = require('vm');
  const source = fs.readFileSync(require('path').join(__dirname, '../../www/js/bs-app.js'), 'utf8');
  const start = source.indexOf("    $('scheduleList').addEventListener('click'");
  const end = source.indexOf("    document.querySelector('.bs-sch-type')", start);
  const schedule = { id: 's1', enabled: true };
  const calls = [];
  let listener, failure;
  vm.runInNewContext(source.slice(start, end), {
    $: () => ({ addEventListener: (type, handler) => { listener = handler; } }),
    S: { schedules: [schedule] }, q: encodeURIComponent,
    prepareRunChime: () => calls.push(['prepare']),
    attachRun: (...args) => calls.push(['attach', ...args]),
    loadSchedules: () => calls.push(['load']),
    openScheduleDialog: record => calls.push(['edit', record]),
    toast: (...args) => calls.push(['toast', ...args]),
    api: (...args) => {
      calls.push(['api', ...args]);
      return failure ? Promise.reject(new Error('offline')) : Promise.resolve({ runId: 'r9' });
    }
  });
  async function click(action, fail = false) {
    calls.length = 0;
    failure = fail;
    const button = { getAttribute: () => action, closest: () => ({ getAttribute: () => 's1' }) };
    listener({ target: { closest: () => button } });
    await new Promise(resolve => setImmediate(resolve));
    return calls;
  }
  const post = ['api', 'POST', '/api/schedules/s1/run-now'];
  assert.deepStrictEqual(await click('run'), [
    ['prepare'], post, ['toast', 'Scheduled run started'], ['attach', 'r9', true], ['load']
  ]);
  assert.deepStrictEqual(await click('run', true), [['prepare'], post, ['toast', 'offline', 'err']]);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(await click('toggle'))), [
    ['api', 'POST', '/api/schedules/s1/enable', { enabled: false }], ['load']
  ]);
  assert.deepStrictEqual(await click('edit'), [['edit', schedule]]);
  passed++;
  console.log('ok - schedule Run now prepares the chime and requests it only after a successful start');
}
pollingChecks().then(scheduleRunNow).then(()=>console.log(passed + ' passed')).catch(error=>{console.error(error);process.exitCode=1;});
