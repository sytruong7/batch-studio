/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Run Order list. Run: node tests/js/test_runlist.js */
'use strict';
const assert = require('assert');
const path = require('path');
const RL = require(path.join(__dirname, '../../www/js/bs-runlist.js'));
const fixture = require(path.join(__dirname, '../fixtures/plan_xyz101.json'));

const plan = fixture.plan;
const byName = {};
fixture.programs.forEach((p) => { byName[p.name] = p; });
const selected = {};
plan.order.forEach((n) => { selected[n] = true; });

function view(extra) {
  return Object.assign({ order: plan.order, byName, selected, runRows: {}, focus: null, mode: 'dependency',
    waveOf: plan.waveOf, edges: plan.edges, cycles: plan.cycles, chips: { sdtm: true, adam: true, tlf: true, other: true } }, extra || {});
}

let passed = 0;
function test(name, fn) { fn(); passed += 1; console.log('ok -', name); }

test('only the focused or first visible run row is in the tab order', () => {
  const first = plan.order[0];
  const next = plan.order.find(name => byName[name].class !== byName[first].class);
  for (const [opts, expected] of [
    [{}, first], [{ focus: next }, next], [{ focus: first, chips: { [byName[first].class]: false } }, next]
  ]) {
    const html = RL.renderTable(view(opts));
    const rows = [...html.matchAll(/<tr class="bs-row[^>]*data-name="([^"]+)"[^>]*tabindex="0"/g)];
    assert.deepStrictEqual(rows.map(row => row[1]), [expected]);
  }
});

test('every Run Order column header is scoped', () => {
  const headings = RL.renderTable(view()).match(/<th(?:\s[^>]*)?>/g);
  assert.strictEqual(headings.length, 11);
  assert.ok(headings.every(heading => heading.includes('scope="col"')));
});

test('an empty study says why its run table is empty', () => {
  const html = RL.renderTable(view({ order: [], emptyText: 'No SAS programs in this folder.' }));
  assert.ok(html.includes('No SAS programs in this folder.'));
  assert.ok(!html.includes('No programs match the class filter.'));
  assert.ok(RL.renderTable(view({ order: [] })).includes('No programs match the class filter.'));
});

test('run scripts restore only existing programs and report missing names', () => {
  assert.deepStrictEqual(RL.selectionFromScript([{name:'dm.sas'},{name:'adsl.sas'}], ['adsl.sas','gone.sas']),
    {selected:{'adsl.sas':true},missing:['gone.sas']});
  assert.deepStrictEqual(RL.selectionFromScript([], []), {selected:{},missing:[]});
});

test('script menu saves and opens the server-specific script instead of downloading', () => {
  const fs=require('fs');
  const html=fs.readFileSync(path.join(__dirname,'../../www/index.html'),'utf8');
  assert.ok(!html.includes('export-sh'));assert.ok(!html.includes('export-bat'));
  ['save-script','open-script'].forEach(action=>assert.ok(html.match(new RegExp('<button[^>]*data-action="'+action+'"[^>]*hidden'))));
  const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  assert.ok(source.includes("S.serverOs === 'windows' ? '.bat' : '.sh'"));
  assert.ok(source.includes("action === 'save-script'"));assert.ok(source.includes("action === 'open-script'"));
  const save=source.slice(source.indexOf('  function saveRunScript('),source.indexOf('  function openRunScript('));
  assert.ok(save.includes("api('POST', '/api/run-script'"));assert.ok(save.includes('checkRunScript()'));
});

test('change badges render only the supported new and modified states', () => {
  const fresh=RL.changeBadgeHtml('new'), modified=RL.changeBadgeHtml('modified');
  ['badge-new','>NEW<','New since last run'].forEach(t=>assert.ok(fresh.includes(t)));
  ['badge-mod','>MOD<','Modified since last run'].forEach(t=>assert.ok(modified.includes(t)));
  ['',undefined,'other'].forEach(value=>assert.strictEqual(RL.changeBadgeHtml(value),''));
  const copy={...byName,'adsl.sas':{...byName['adsl.sas'],change:'new'},'adae.sas':{...byName['adae.sas'],change:'modified'}};
  const html=RL.renderTable(view({byName:copy}));
  assert.strictEqual((html.match(/badge-new/g)||[]).length,1);
  assert.strictEqual((html.match(/badge-mod/g)||[]).length,1);
  for(const [name,badge] of [['adsl.sas','badge-new'],['adae.sas','badge-mod']]) {
    const start=html.indexOf('data-name="'+name+'"');
    assert.ok(html.slice(start,html.indexOf('</tr>',start)).includes(badge));
  }
});

test('Select row offers only All, None, and Modified + New', () => {
  const html=require('fs').readFileSync(path.join(__dirname,'../../www/index.html'),'utf8');
  const row=html.slice(html.indexOf('<span class="bs-select-links">'),html.indexOf('</span>',html.indexOf('<span class="bs-select-links">')));
  assert.ok(row.includes('data-select="changed"'));assert.ok(row.includes('Modified + New'));
  assert.ok(!/data-select="(?:stale|failed|downstream|upstream)"/.test(row));
  assert.deepStrictEqual(Array.from(row.matchAll(/data-select="([^"]+)"/g),m=>m[1]),['all','none','changed']);
});

test('changed selection includes downstream programs with only badged upstream sources', () => {
  const copy={...byName,'adsl.sas':{...byName['adsl.sas'],change:'modified'},'ae.sas':{...byName['ae.sas'],change:'new'}};
  const before=JSON.stringify(copy);
  const result=RL.changedSelection(copy,plan.edges,plan.order);
  assert.deepStrictEqual(result.changed,['ae.sas','adsl.sas']);
  assert.deepStrictEqual(Object.keys(result.selected).sort(),['ae.sas','adsl.sas','adae.sas','adtte.sas','l_ae.sas','t_ae.sas'].sort());
  assert.deepStrictEqual(result.linked['adae.sas'],['ae.sas','adsl.sas']);
  assert.ok(!result.linked['ae.sas']);assert.ok(!result.linked['adsl.sas']);
  assert.strictEqual(JSON.stringify(copy),before);
  const overlapping={...byName,'adsl.sas':{...byName['adsl.sas'],change:'modified'},'adae.sas':{...byName['adae.sas'],change:'modified'}};
  const next=RL.changedSelection(overlapping,plan.edges,plan.order);
  assert.ok(next.selected['adae.sas']);assert.ok(!next.linked['adae.sas']);
  assert.deepStrictEqual(next.linked['adtte.sas'],['adsl.sas','adae.sas']);
  const empty=RL.changedSelection(byName,plan.edges,plan.order);
  assert.deepStrictEqual(Object.keys(empty.selected),[]);assert.deepStrictEqual(empty.linked,{});
  assert.deepStrictEqual(RL.computeOrder({mode:'changed',plan,byName}),plan.order);
  assert.deepStrictEqual(RL.violations(plan.order.filter(n=>result.selected[n]),plan.edges,plan.cycles),[]);
  assert.strictEqual(RL.modifiedOrder,undefined);
  const html=RL.renderTable(view({byName:overlapping,selected:next.selected,linked:next.linked,mode:'changed'}));
  for (const [name,linked] of [['adsl.sas',false],['adae.sas',false],['adtte.sas',true]]) {
    const row=html.slice(html.indexOf('data-name="'+name+'"')).split('</tr>')[0];
    assert.strictEqual(row.includes('bs-link-dep'),linked);
  }
});

test('both changed controls replace selection in dependency order and reapply', () => {
  const fs=require('fs'),vm=require('vm'),source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  function fn(name) {const start=source.indexOf('  function '+name+'(');const end=source.indexOf('  function ',start+10);return source.slice(start,end);}
  const copy=Object.fromEntries(Object.entries(byName).map(([name,p])=>[name,{...p}]));
  copy['adsl.sas'].change='modified';
  const S={plan,programs:Object.values(copy),byName:copy,mode:'alphabetical',selected:{'dm.sas':true},linked:{'adsl.sas':['dm.sas']},chips:{adam:false,tlf:false},tab:'order'};
  const toasts=[],renders=[],env={S,RL,renderRail:()=>renders.push('rail'),renderOrder:()=>renders.push('order'),renderAll:()=>{},showLogTab:()=>{},toast:t=>toasts.push(t)};
  vm.createContext(env);vm.runInContext(fn('setMode')+fn('selectChanged')+fn('selectBy'),env);
  env.selectBy('changed');
  assert.strictEqual(S.mode,'changed');assert.ok(!S.selected['dm.sas']);
  assert.deepStrictEqual(Object.keys(S.selected).sort(),['adsl.sas','adae.sas','adtte.sas','l_ae.sas','t_ae.sas'].sort());
  assert.strictEqual(S.chips.adam,true);assert.strictEqual(S.chips.tlf,true);
  assert.ok(!S.linked['adsl.sas']);assert.deepStrictEqual(Array.from(S.linked['adae.sas']),['adsl.sas']);
  const handlers={},button={focus:()=>{}};
  env.$=id=>id==='btnOrderMode'?button:{addEventListener:(event,handler)=>handlers[event]=handler};env.closeMenus=()=>{};
  const start=source.indexOf("    $('orderMenu').addEventListener('click'");
  vm.runInContext(source.slice(start,source.indexOf("    document.querySelector('.bs-select-links')",start)),env);
  S.selected={};S.linked={};
  handlers.click({target:{closest:()=>({getAttribute:()=> 'changed'})}});
  assert.ok(S.selected['adsl.sas']);assert.ok(S.linked['adae.sas']);
  S.programs.forEach(p=>p.change='');const previous=S.selected,links=S.linked;S.mode='alphabetical';
  env.selectBy('changed');assert.strictEqual(S.selected,previous);assert.strictEqual(S.linked,links);assert.strictEqual(S.mode,'changed');
  assert.deepStrictEqual(toasts,['No new or modified programs since the last run.']);
  assert.ok(renders.includes('rail') && renders.includes('order'));
});

test('renders 9 program rows and 3 class headers', () => {
  const html = RL.renderTable(view());
  assert.strictEqual((html.match(/class="bs-row/g) || []).length, 9);
  assert.strictEqual((html.match(/class="bs-class-row"/g) || []).length, 3);
  assert.ok(html.indexOf('<th scope="col">Group</th>') > 0);
  assert.ok(html.indexOf('groups 0–0') > 0, 'SDTM header shows its groups');
});

test('Run Order puts Status between Category and Depends on', () => {
  const html = RL.renderTable(view());
  const headers = Array.from(html.matchAll(/<th(?:\s[^>]*)?>([\s\S]*?)<\/th>/g), m => m[1]);
  assert.deepStrictEqual(headers.slice(3), ['Group','Program','Category','Status','Depends on','Last run','Runtime','Output']);
  const row = html.match(/<tr class="bs-row[^\"]*"[^>]*>([\s\S]*?)<\/tr>/)[1];
  assert.deepStrictEqual(Array.from(row.matchAll(/data-label="([^"]*)"/g), m => m[1]),
    ['', '#', 'Run', 'Group', 'Program', 'Category', 'Status', 'Depends on', 'Last run', 'Runtime', 'Output']);
});

test('moving adae above adsl gives one violation', () => {
  let order = plan.order.slice();
  order = RL.move(order, 'adae.sas', -1);
  assert.deepStrictEqual(RL.violations(order, plan.edges, plan.cycles), [{ consumer: 'adae.sas', producer: 'adsl.sas' }]);
  const html = RL.renderTable(view({ order, mode: 'manual' }));
  assert.ok(html.indexOf('runs before adsl.sas') > 0);
});

test('fixOrder repairs with the fewest moves', () => {
  const broken = RL.moveTo(plan.order, 't_ae.sas', 'ts.sas', false);
  const fixed = RL.fixOrder(broken, plan.edges, plan.cycles);
  assert.deepStrictEqual(RL.violations(fixed, plan.edges, plan.cycles), []);
  // t_ae moves only as far as its last producer (adae), not to the end
  assert.strictEqual(fixed.indexOf('t_ae.sas'), fixed.indexOf('adae.sas') + 1);
});

test('downstream of dm selects 6, upstream of adae selects 5', () => {
  assert.strictEqual(RL.downstreamOf('dm.sas', plan.edges, plan.order).length, 6);
  assert.deepStrictEqual(RL.upstreamOf('adae.sas', plan.edges, plan.order), ['dm.sas', 'ex.sas', 'ae.sas', 'adsl.sas', 'adae.sas']);
});

test('unticking the TLF chip drops 2 rows', () => {
  const html = RL.renderTable(view({ chips: { sdtm: true, adam: true, tlf: false, other: true } }));
  assert.strictEqual((html.match(/class="bs-row/g) || []).length, 7);
});

test('alphabetical and manual modes retain their ordering', () => {
  const alpha=RL.alphaOrder(plan.order,byName);
  assert.deepStrictEqual(alpha,'ae dm ex ts adae adsl adtte l_ae t_ae'.split(' ').map(n=>n+'.sas'));
  assert.deepStrictEqual(RL.computeOrder({mode:'alphabetical',plan,byName}),alpha);
  assert.deepStrictEqual(RL.computeOrder({mode:'manual',plan,byName,manualOrder:alpha}),alpha);
  assert.deepStrictEqual(RL.alphaOrder(['z/a.sas','a/Z.sas','a/A.sas'],{}),['a/A.sas','z/a.sas','a/Z.sas']);
});

test('Run Order menu has three icon radio items', () => {
  const html=require('fs').readFileSync(path.join(__dirname,'../../www/index.html'),'utf8');
  assert.ok(!html.includes('id="orderMode"'));
  assert.ok(!html.includes('Class, then name'));
  assert.ok(!html.includes('Last Modified'));assert.ok(!html.includes('data-order="modified"'));
  assert.ok(/data-order="changed"[\s\S]*?Modified \+ New/.test(html));
  const items=html.match(/<button[^>]*role="menuitemradio"[^>]*data-order="[^"]+"[\s\S]*?<\/button>/g)||[];
  assert.strictEqual(items.length,3);
  items.forEach(item=>assert.ok(/class="menu-icon"><svg/.test(item)));
});

test('single checks track transitive dependents and independent sources', () => {
  const initialSelected={}, initialLinked={};
  let result=RL.applyCheck(initialSelected,initialLinked,'adsl.sas',true,plan.edges,plan.order);
  assert.deepStrictEqual(Object.keys(result.selected).filter(n=>result.selected[n]).sort(),['adsl.sas','adae.sas','adtte.sas','l_ae.sas','t_ae.sas'].sort());
  assert.deepStrictEqual(Object.keys(result.linked).sort(),['adae.sas','adtte.sas','l_ae.sas','t_ae.sas'].sort());
  Object.values(result.linked).forEach(sources=>assert.deepStrictEqual(sources,['adsl.sas']));
  assert.strictEqual(result.added.length,4);
  assert.deepStrictEqual(initialSelected,{});assert.deepStrictEqual(initialLinked,{});
  const prior=result;
  result=RL.applyCheck(result.selected,result.linked,'ae.sas',true,plan.edges,plan.order);
  assert.deepStrictEqual(result.linked['adae.sas'],['adsl.sas','ae.sas']);
  assert.deepStrictEqual(prior.linked['adae.sas'],['adsl.sas']);
  assert.strictEqual(result.added.length,0);
  result=RL.applyCheck(result.selected,result.linked,'adsl.sas',false,plan.edges,plan.order);
  assert.strictEqual(result.selected['adsl.sas'],false);
  assert.strictEqual(result.selected['adae.sas'],true);
  assert.deepStrictEqual(result.linked['adae.sas'],['ae.sas']);
  const leaf=RL.applyCheck({}, {}, 't_ae.sas',true,plan.edges,plan.order);
  assert.deepStrictEqual(leaf.added,[]);assert.deepStrictEqual(leaf.linked,{});
  const unlinked=RL.applyCheck(result.selected,result.linked,'adae.sas',false,plan.edges,plan.order);
  assert.ok(!unlinked.linked['adae.sas']);
});

test('only selected linked programs show accessible chain icons', () => {
  let html=RL.renderTable(view({linked:{'adae.sas':['adsl.sas']}}));
  assert.strictEqual((html.match(/class="bs-link-dep"/g)||[]).length,1);
  assert.ok(html.includes('depends on adsl.sas'));
  html=RL.renderTable(view({linked:{'adae.sas':['adsl.sas']},selected:{}}));
  assert.ok(!html.includes('bs-link-dep'));
  const escaped=RL.linkIcon('x', {x:true}, {x:['<script>','a"b']});
  assert.ok(!escaped.includes('<script>'));assert.ok(escaped.includes('&lt;script&gt;, a&quot;b'));
});

test('rail and table checks share the selection handler', () => {
  const source=require('fs').readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const rail=source.slice(source.indexOf("$('railTree').addEventListener('click'"),source.indexOf('// run order'));
  const table=source.slice(source.indexOf("$('runTable').addEventListener('click'"),source.indexOf('var dragName'));
  assert.ok(rail.includes('toggleProgram('));assert.ok(table.includes('toggleProgram('));
  const handler=source.slice(source.indexOf('  function toggleProgram('),source.indexOf('  function selectBy('));
  assert.ok(handler.includes('renderRail()'));assert.ok(handler.includes('renderOrder()'));
});

test('app toggles refresh both panels, reveal classes, and bulk actions clear links', () => {
  const fs=require('fs'), vm=require('vm');
  const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const S={selected:{},linked:{},plan,byName,programs:fixture.programs,chips:{adam:false,tlf:false},tab:'order'};
  const renders=[],toasts=[];
  const env={S,RL,order:()=>plan.order,toast:t=>toasts.push(t),renderRail:()=>renders.push('rail'),
    renderOrder:()=>renders.push('table'),renderAll:()=>renders.push('all')};
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  function toggleProgram('),source.indexOf('  /* -------------------------------------------------------- schedules */')),env);
  env.toggleProgram('adsl.sas',true);
  assert.deepStrictEqual(renders,['rail','table']);
  assert.deepStrictEqual(toasts,['Also selected 4 dependent programs']);
  assert.strictEqual(S.chips.adam,true);assert.strictEqual(S.chips.tlf,true);
  assert.strictEqual((RL.renderTable(view({selected:S.selected,linked:S.linked})).match(/class="bs-link-dep"/g)||[]).length,4);
  env.selectBy('none');
  assert.strictEqual(Object.keys(S.linked).length,0);
  assert.ok(Object.values(S.selected).every(x=>!x));
});

test('missing producers of a partial selection', () => {
  const sel = { 'adae.sas': true };
  assert.deepStrictEqual(RL.missingProducers(sel, plan.edges, plan.order), ['dm.sas', 'ex.sas', 'ae.sas', 'adsl.sas']);
});

test('status pills', () => {
  const p = byName['adsl.sas'];
  const running = RL.statusInfo(p, { status:'Running' });
  ['bs-pill-running','spinner','aria-hidden="true"','Running…'].forEach(text => assert.ok(running.html.includes(text),text));
  ['Not started','Queued'].forEach(status => {
    const waiting = RL.statusInfo(p, {status,issues:{}}, true);
    assert.strictEqual(waiting.cls,'waiting');
    assert.strictEqual(waiting.label,'Waiting');
    assert.strictEqual(waiting.html,'');
    assert.strictEqual(RL.statusInfo(Object.assign({},p,{inRun:true}),{status}).html,'');
  });
  const done = RL.statusInfo(p, {status:'Ran',issues:{errors:0,warnings:2}});
  ['bs-check','pill-warning','2 warnings'].forEach(text => assert.ok(done.html.includes(text),text));
  assert.strictEqual(done.label,'Completed, 2 warnings');
  const clean = RL.statusInfo(p, {status:'Ran',issues:{errors:0,warnings:0}});
  assert.ok(clean.html.includes('bs-check')); assert.ok(clean.html.includes('Clean'));
  const failed = RL.statusInfo(p, {status:'Error',issues:{errors:1}});
  assert.ok(failed.html.includes('bs-cross')); assert.ok(failed.html.includes('1 error'));
  assert.ok(!failed.html.includes('bs-check'));
  const both=RL.statusInfo(p, {status:'Ran',issues:{errors:1,warnings:2}});
  assert.ok(both.html.indexOf('pill-error') < both.html.indexOf('pill-warning'));
  assert.strictEqual(both.label,'Completed, 1 error, 2 warnings');
  assert.ok(RL.statusInfo(byName['adsl.sas'], null).html.indexOf('pill-ok') > 0);
  assert.strictEqual(RL.statusInfo(byName['dm.sas'], null).label, 'never run');
  const skipped = RL.statusInfo(byName['adae.sas'], { status: 'Skipped', skipReason: 'upstream failed: adsl.sas', issues: {} });
  assert.ok(skipped.html.indexOf('↑ adsl.sas') > 0);
  const err = RL.statusInfo(byName['adae.sas'], { status: 'Error', issues: { errors: 2, warnings: 0, notable: 1 } });
  assert.ok(err.html.indexOf('2 errors · ◆ 1') > 0);
});

test('status buttons label waiting rows and leave programs outside the run unchanged', () => {
  const baseline=RL.renderTable(view());
  const html=RL.renderTable(view({activeRun:true,runRows:{'dm.sas':{status:'Not started',issues:{}}}}));
  assert.ok(html.includes('data-log="dm.sas" aria-label="Waiting" title="Open the log"></button>'));
  const status = (text,name) => text.match(new RegExp('<td data-label="Status"><button[^>]*data-log="'+name+'"[^>]*>[\\s\\S]*?</button></td>'))[0];
  assert.strictEqual(status(html,'adsl.sas'),status(baseline,'adsl.sas'));
});

test('rail counts use finished run issues or scanned log counts', () => {
  const p = byName['adsl.sas'];
  assert.deepStrictEqual(RL.railCounts(p, { status: 'Error', issues: { errors: 2, warnings: 11 } }), { errors: 2, warnings: 11 });
  assert.strictEqual(RL.railCounts(p, { status: 'Running', issues: { errors: 0, warnings: 0 } }), null);
  assert.deepStrictEqual(RL.railCounts({ log: { counts: { errors: 0, warnings: 3 } } }, null), { errors: 0, warnings: 3 });
  assert.strictEqual(RL.railCounts({ log: {} }, null), null);
  assert.deepStrictEqual(RL.railCounts(p, { status: 'Ran', issues: { errors: 0, warnings: 0 } }), { errors: 0, warnings: 0 });
  ['Queued', 'Not started', 'Skipped', 'Cancelled'].forEach(status => {
    assert.strictEqual(RL.railCounts(p, { status, issues: { errors: 0, warnings: 0 } }), null);
  });
  assert.strictEqual(RL.railCounts(p, { status: 'Error' }), null);
  assert.deepStrictEqual(RL.railCounts({ log: { counts: { errors: '2', warnings: 3.8 } } }, null), { errors: 2, warnings: 3 });
});

test('rail count markup is accessible, singular-aware and safe without repeated ids', () => {
  const html = RL.railCountsHtml({ errors: 2, warnings: 11 }, 0);
  assert.ok(html.includes('aria-label="2 errors, 11 warnings"'));
  assert.ok(html.includes('is-error'));
  assert.ok(html.includes('is-warning'));
  assert.ok(html.includes('group 0'));
  assert.ok(!html.includes('id='));
  const zero = RL.railCountsHtml({ errors: 1, warnings: 0 }, 1);
  assert.ok(zero.includes('aria-label="1 error, 0 warnings"'));
  assert.ok(zero.includes('class="rail-count is-zero"><span class="rail-count-dot is-warning"'));
  assert.ok(!RL.railCountsHtml({ errors: 0, warnings: 1 }, '<img src=x>').includes('<img'));
});


test('rail meta keeps the group above the counts', () => {
  const html=RL.railMetaHtml({errors:1,warnings:0},0);
  assert.ok(html.startsWith('<span class="rail-meta">'));
  assert.ok(html.includes('>g0</span>'));
  assert.ok(html.indexOf('g0')<html.indexOf('rail-counts'));
  assert.ok(html.includes('aria-label="1 error, 0 warnings"'));
  const group=RL.railMetaHtml(null,2);
  assert.ok(group.includes('g2'));
  assert.ok(!group.includes('rail-counts'));
  assert.ok(!RL.railMetaHtml(null,'<b>').includes('<b>'));
  const source=require('fs').readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  assert.ok(!source.includes('counts ? RL.railCountsHtml'));
  assert.ok(source.includes('RL.railMetaHtml(counts, group)'));
});

test('rail displays only the file name while retaining the full key tooltip', () => {
  const U=require('../../www/js/bs-util.js');
  const source=require('fs').readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  assert.ok(source.includes('<span class="rail-number mono" title="\' + U.esc(n) + \'">\' + U.esc(U.baseName(n))'));
  assert.strictEqual(U.baseName('tlf/t_ae_pt_rel_001_grp.sas'),'t_ae_pt_rel_001_grp.sas');
  assert.strictEqual(U.baseName('dm.sas'),'dm.sas');
  assert.strictEqual(U.baseName('qc\\x.sas'),'x.sas');
});

test('Run Order follows the Subfolders switch and explains an empty top folder', () => {
  const nested=Object.fromEntries(Object.entries(byName).map(([name,p],i)=>[name,{...p,folder:i<2?'adam':'.'}]));
  const hidden=RL.renderTable(view({byName:nested,showSubfolders:false}));
  Object.keys(nested).forEach((name,i)=>assert.strictEqual(hidden.includes('data-name="'+name+'"'),i>=2,name));
  assert.strictEqual((RL.renderTable(view({byName:nested,showSubfolders:true})).match(/class="bs-row/g)||[]).length,9);
  const allNested=Object.fromEntries(Object.entries(nested).map(([n,p])=>[n,{...p,folder:'adam'}]));
  assert.ok(RL.renderTable(view({byName:allNested,showSubfolders:false})).includes('No programs in the top folder.'));
  assert.ok(RL.renderTable(view({byName:nested,showSubfolders:false,chips:{sdtm:false,adam:false,tlf:false,other:false}})).includes('class filter'));
});

test('run selection combines chips and subfolders without clearing hidden selections; scroll only targets visible rows', () => {
  const fs=require('fs'),vm=require('vm');
  const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const programs=[{name:'dm.sas',folder:'.',class:'sdtm'},{name:'adsl.sas',folder:'adam',class:'adam'}];
  const S={programs,byName:Object.fromEntries(programs.map(p=>[p.name,p])),selected:{'dm.sas':true,'adsl.sas':true},
    chips:{sdtm:true,adam:true},showSubfolders:false,tab:'order'};
  const scrolled=[],queries=[];
  const env={S,RL,order:()=>programs.map(p=>p.name),CSS:{escape:n=>n},document:{querySelector:q=>{
    queries.push(q);return q.includes('adsl.sas')?{scrollIntoView:opts=>scrolled.push(opts)}:null;
  }}};
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  function subfoldersShown('),source.indexOf('  function statusOf(')),env);
  vm.runInContext(source.slice(source.indexOf('  function scrollOrderTo('),source.indexOf('  function focus(')),env);
  assert.deepStrictEqual(Array.from(env.runOrder()),['dm.sas']);
  assert.strictEqual(S.selected['adsl.sas'],true);
  S.showSubfolders=true;assert.deepStrictEqual(Array.from(env.runOrder()),['dm.sas','adsl.sas']);
  S.chips.adam=false;assert.deepStrictEqual(Array.from(env.runOrder()),['dm.sas']);
  S.chips.adam=true;
  env.scrollOrderTo('adsl.sas');
  assert.strictEqual(scrolled.length,1);assert.strictEqual(scrolled[0].block,'nearest');
  assert.strictEqual(queries[0],'#runTable tr[data-name="adsl.sas"]');
  env.scrollOrderTo('dm.sas');assert.strictEqual(scrolled.length,1);
  env.scrollOrderTo('adsl.sas','center');
  assert.strictEqual(scrolled.length,2);assert.strictEqual(scrolled[1].block,'center');
  assert.ok(!Object.prototype.hasOwnProperty.call(scrolled[1],'behavior'));
  S.tab='deps';env.scrollOrderTo('adsl.sas','center');assert.strictEqual(scrolled.length,2);assert.strictEqual(queries.length,3);
  S.programs=[{name:'dm.sas',folder:'.',class:'sdtm'}];S.showSubfolders=false;
  assert.strictEqual(env.subfoldersShown(),true);
});

test('Subfolders refreshes Run Order and focus scrolls after rendering', () => {
  const source=require('fs').readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const toggle=source.slice(source.indexOf("$('btnSubfolders').addEventListener"),source.indexOf("$('btnSelectAll').addEventListener"));
  assert.ok(toggle.includes('renderOrder()'));
  const focus=source.slice(source.indexOf('  function focus('),source.indexOf('  function openProgram('));
  assert.ok(focus.includes("scrollOrderTo(name, opts && opts.center ? 'center' : 'nearest', opts && opts.focusRow)"));
  assert.ok(focus.indexOf('scrollOrderTo(')>focus.indexOf('renderOrder()'));
  const rail=source.slice(source.indexOf("$('railTree').addEventListener('click'"),source.indexOf('// run order'));
  const checkbox=rail.slice(rail.indexOf('if (chk)'),rail.indexOf("var item ="));
  assert.ok(checkbox.indexOf("scrollOrderTo(name, 'center')")>checkbox.indexOf('toggleProgram('));
  assert.strictEqual((rail.match(/focus\(item.getAttribute\('data-name'\), \{ center: true \}\)/g)||[]).length,2);
  const table=source.slice(source.indexOf("$('runTable').addEventListener('click'"),source.indexOf('var dragName'));
  assert.ok(!table.includes('center'));
});

// Exercise the app's actual Run/poll handlers with deferred transport replies.
async function liveStatusFlow() {
  const fs=require('fs'), vm=require('vm');
  const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const handlers=source.slice(source.indexOf('  function startRun('),source.indexOf('  function cancelRun('));
  const names=plan.order.slice(0,3), outside=plan.order[3];
  function setup() {
    const previousRun={status:'finished'}, previousRows={};
    [...names,outside].forEach(name=>{previousRows[name]={name,status:'Ran',issues:{errors:0,warnings:2}};});
    const S={root:'/study',name:'study',mode:'dependency',execMode:'sequential',plan,
      run:previousRun,runRows:previousRows,tab:'order'};
    const requests=[], renders=[];
    let rails=0;
    const env={S,RL,U:require('../../www/js/bs-util.js'),q:encodeURIComponent,
      $:()=>({value:'1',checked:false}),toast:()=>{},updateRunState:()=>{},renderLastRunCard:()=>{},
      clearTimeout:()=>{},clearInterval:()=>{},setTimeout:()=>1,setInterval:()=>1,
      isRunning:()=>S.run && ['queued','running'].includes(S.run.status),
      renderRail:()=>{rails++;},
      renderOrder:()=>renders.push(RL.renderTable(view({runRows:S.runRows,activeRun:env.isRunning()}))),
      api:(method,url,body)=>new Promise((resolve,reject)=>requests.push({method,url,body,resolve,reject}))};
    vm.createContext(env);vm.runInContext(handlers,env);
    return {env,S,requests,renders,previousRun,previousRows,rails:()=>rails};
  }
  const flush=async()=>{await Promise.resolve();await Promise.resolve();await Promise.resolve();};
  const h=setup();h.env.startRun(names);
  assert.strictEqual(h.requests[0].method,'POST');
  assert.strictEqual(h.S.run.status,'queued');
  names.forEach(name=>assert.strictEqual(RL.statusInfo(byName[name],h.S.runRows[name],true).html,''));
  assert.strictEqual(h.S.runRows[outside],h.previousRows[outside]);
  assert.strictEqual(h.renders.length,1);assert.strictEqual(h.rails(),1);
  h.requests[0].resolve({runId:'r1'});await flush();
  assert.strictEqual(h.S.runChimeId,'r1');
  assert.strictEqual(h.requests[1].url,'/api/runs/r1');
  h.requests[1].resolve({status:'running',programs:[
    {name:names[0],status:'Ran',issues:{errors:0,warnings:2}},
    {name:names[1],status:'Running',issues:{}},
    {name:names[2],status:'Not started',issues:{}}]});
  await flush();
  assert.ok(h.renders[h.renders.length-1].includes('Completed, 2 warnings'));
  assert.ok(h.renders[h.renders.length-1].includes('Running…'));
  assert.ok(h.renders[h.renders.length-1].includes('aria-label="Waiting"'));
  assert.strictEqual(h.S.runRows[outside],h.previousRows[outside]);
  const failed=setup();failed.env.startRun(names);failed.requests[0].reject(new Error('offline'));await flush();
  assert.strictEqual(failed.S.run,failed.previousRun);
  assert.strictEqual(failed.S.runRows,failed.previousRows);
  assert.strictEqual(failed.S.runPending,false);
  assert.strictEqual(failed.renders.length,2);assert.strictEqual(failed.rails(),2);
  passed++;console.log('ok - Run clears immediately, polling advances each row, and a failed POST restores prior statuses');
}
async function runScriptFlow() {
  const fs=require('fs'),vm=require('vm');
  const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const item={hidden:true},calls=[],messages=[],confirmations=[];
  const S={root:'/study',serverOs:'linux',programs:[{name:'dm.sas'},{name:'adsl.sas'}],byName:{'dm.sas':{class:'sdtm'},'adsl.sas':{class:'adam'}},chips:{adam:false},linked:{'dm.sas':true},mode:'manual'};
  let names=['adsl.sas'],found=false,choice='cancel',renders=0;
  const env={S,RL,U:require('../../www/js/bs-util.js'),q:encodeURIComponent,document:{querySelector:()=>item},runOrder:()=>names,
    renderAll:()=>{renders++;},toast:msg=>messages.push(msg),confirmDialog:(...args)=>{confirmations.push(args);return Promise.resolve(choice);},
    api:async(method,url,body)=>{calls.push({method,url,body});return method==='POST'?{name:'batchsubmit.sh'}:{found,name:'batchsubmit.sh',programs:['adsl.sas','gone.sas']};}};
  vm.createContext(env);vm.runInContext(source.slice(source.indexOf('  function checkRunScript('),source.indexOf('  function exportDepsPdf(')),env);
  await env.checkRunScript();assert.strictEqual(item.hidden,true);
  names=[];await env.saveRunScript();assert.strictEqual(messages.pop(),'Select at least one program.');
  names=['adsl.sas'];await env.saveRunScript();assert.strictEqual(calls.filter(c=>c.method==='POST').length,1);
  assert.deepStrictEqual(JSON.parse(JSON.stringify(calls.find(c=>c.method==='POST').body)),{root:'/study',order:['adsl.sas']});
  found=true;await env.checkRunScript();assert.strictEqual(item.hidden,false);
  await env.saveRunScript();assert.strictEqual(calls.filter(c=>c.method==='POST').length,1,'cancel never overwrites');
  assert.ok(confirmations[0][1].includes('Replace batchsubmit.sh in /study?'));
  choice='ok';await env.saveRunScript();assert.strictEqual(calls.filter(c=>c.method==='POST').length,2);
  await env.openRunScript();assert.deepStrictEqual(JSON.parse(JSON.stringify(S.selected)),{'adsl.sas':true});
  assert.strictEqual(Object.keys(S.linked).length,0);assert.strictEqual(S.chips.adam,true);assert.strictEqual(S.mode,'manual');assert.strictEqual(renders,1);
  assert.ok(messages.pop().includes('gone.sas'));
  passed++;console.log('ok - Save confirms overwrites and Open restores selections, chips and missing-program feedback');
}
liveStatusFlow().then(runScriptFlow).then(()=>console.log(passed + ' passed')).catch(err=>{console.error(err);process.exitCode=1;});
