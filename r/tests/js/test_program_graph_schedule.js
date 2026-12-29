/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Program view, graph, schedule helpers. Run: node tests/js/test_program_graph_schedule.js */
'use strict';
const assert = require('assert');
const path = require('path');
const PG = require(path.join(__dirname, '../../www/js/bs-program.js'));
const GR = require(path.join(__dirname, '../../www/js/bs-graph.js'));
const SC = require(path.join(__dirname, '../../www/js/bs-schedule.js'));
const HI = require(path.join(__dirname, '../../www/js/bs-history.js'));
const adsl = require(path.join(__dirname, '../fixtures/program_adsl.json'));
const fixture = require(path.join(__dirname, '../fixtures/plan_xyz101.json'));

const byName = {};
fixture.programs.forEach((p) => { byName[p.name] = p; });
let passed = 0;
function test(name, fn) { fn(); passed += 1; console.log('ok -', name); }

test('History scope menu and escaped user labels', () => {
  const fs = require('fs');
  const run = {runId:'r-1', user:{id:'truongs'}, summary:{total:5,ran:2}, options:{}};
  const shown = HI.renderList([run], null, new Date(), {showUser:true});
  assert.ok(shown.includes('class="version-details"'));
  assert.ok(shown.includes('class="run-user"'));
  assert.ok(shown.includes('title="Submitted by truongs"'));
  assert.ok(shown.includes('>truongs<'));
  assert.ok(!HI.renderList([run]).includes('run-user'));
  assert.ok(HI.renderList([{...run,user:null}], null, null, {showUser:true}).includes('>unknown<'));
  assert.ok(HI.renderList([{...run,user:{id:'<x>'}}], null, null, {showUser:true}).includes('&lt;x&gt;'));
  const html = fs.readFileSync('www/index.html','utf8').split('data-panel="history"')[1].split('</section>')[0];
  assert.ok(html.indexOf('id="btnHistoryScope"') < html.indexOf('class="sas-view-controls"'));
  ['mine','all'].forEach(scope => assert.ok(new RegExp('<button[^>]*role="menuitemradio"[^>]*data-scope="'+scope+'"[^>]*>[\\s\\S]*?class="menu-icon"><svg').test(html)));
  const app = fs.readFileSync('www/js/bs-app.js','utf8');
  assert.ok(app.slice(app.indexOf('function loadRuns('),app.indexOf('var historyResizeObserver')).includes('&user='));
  assert.ok(app.includes('/api/whoami'));
});

/* program */
test('markers: one write of ADAM.ADSL, reads of SDTM.DM and SDTM.EX', () => {
  const markers = PG.markersHtml(adsl.io);
  const all = Object.values(markers).join('');
  assert.strictEqual((all.match(/bs-io-write/g) || []).length, 1);
  assert.ok(all.indexOf('writes ADAM.ADSL → read by') > 0);
  assert.ok(all.indexOf('reads SDTM.DM') > 0 && all.indexOf('reads SDTM.EX') > 0);
});

test('matchEcho maps a log echo to the source line', () => {
  assert.strictEqual(PG.matchEcho('6            merge sdtm.dm(in=a) sdtm.ex(keep=usubjid exstdtc);', adsl.text), 2);
  assert.strictEqual(PG.matchEcho('NOTE: not an echo', adsl.text), null);
});

test('colouring: comments across lines, macro, strings, keywords', () => {
  const lines = PG.colourLines('/* data x;\n still comment */ data y;\n%let a = 1;\nx = "str";');
  assert.ok(lines[0].indexOf('<span class="cmt">/* data x;</span>') === 0);
  assert.ok(lines[1].indexOf('<span class="cmt"> still comment */</span>') === 0);
  assert.ok(lines[1].indexOf('<span class="kw">data</span>') > 0);
  assert.ok(lines[2].indexOf('<span class="mcr">%let</span>') === 0);
  assert.ok(lines[3].indexOf('<span class="str">&quot;str&quot;</span>') > 0);
});

/* graph */
test('layout: 9 nodes, wave columns, source-only edge dashed', () => {
  const lay = GR.layout(fixture.plan, byName);
  assert.strictEqual(lay.nodes.length, 9);
  const at = {};
  lay.nodes.forEach((n) => { at[n.name] = n; });
  assert.strictEqual(at['ts.sas'].x, at['ae.sas'].x);
  assert.ok(at['adsl.sas'].x > at['dm.sas'].x);
  const e = lay.edges.find((x) => x.producer === 'adsl.sas' && x.consumer === 'adae.sas');
  assert.ok(e.cls.indexOf('is-source-only') >= 0);
  assert.strictEqual(lay.bands.length, 3);
});

test('graph edges are orthogonal and never cross other cards', () => {
  function hits(a,b,n) {
    const left=n.x,right=n.x+GR.NODE_W,top=n.y,bottom=n.y+GR.NODE_H;
    return a[0]===b[0] ? a[0]>left && a[0]<right && Math.max(a[1],b[1])>top && Math.min(a[1],b[1])<bottom :
      a[1]>top && a[1]<bottom && Math.max(a[0],b[0])>left && Math.min(a[0],b[0])<right;
  }
  function check(plan,programs) {
    const lay=GR.layout(plan,programs),at=Object.fromEntries(lay.nodes.map(n=>[n.name,n]));
    const long=[];
    lay.edges.forEach(e=>{
      const a=at[e.producer],b=at[e.consumer];if(a.wave===b.wave)return;
      assert.ok(e.points,e.producer+' → '+e.consumer+' has routed points');
      assert.deepStrictEqual(e.points[0],[a.x+GR.NODE_W,a.y+GR.NODE_H/2]);
      assert.deepStrictEqual(e.points[e.points.length-1],[b.x-3,b.y+GR.NODE_H/2]);
      e.points.slice(1).forEach((p,i)=>{
        const prev=e.points[i];assert.ok(p[0]===prev[0] || p[1]===prev[1]);
        lay.nodes.filter(n=>n.name!==a.name && n.name!==b.name).forEach(n=>assert.ok(!hits(prev,p,n),e.producer+' → '+e.consumer+' crosses '+n.name));
      });
      if(b.wave>a.wave+1){assert.strictEqual(e.points.length,6);long.push(e);}
    });
    long.forEach((a,i)=>long.slice(i+1).forEach(b=>{
      const p=a.points,q=b.points;
      if(Math.max(p[2][0],q[2][0])<Math.min(p[3][0],q[3][0]))assert.notStrictEqual(p[2][1],q[2][1]);
    }));
    const svg=GR.renderSvg(lay);
    assert.strictEqual((svg.match(/class="bs-edge-halo/g)||[]).length,lay.edges.length);
    lay.edges.forEach(e=>assert.ok(svg.indexOf('class="bs-edge-halo" d="'+e.d+'"')<svg.indexOf('d="'+e.d+'" marker-end=')));
    assert.ok(GR.exportSvg(lay).includes('.bs-edge-halo{fill:none;stroke:#faf8f4;'));
    return long;
  }
  assert.strictEqual(check(fixture.plan,byName).length,3);
  const order=['dm','ae','mh','adsl','adae'],waveOf={dm:0,ae:1,mh:1,adsl:1,adae:2};
  const programs=Object.fromEntries(order.map(name=>[name,{class:name==='adsl'||name==='adae'?'adam':'sdtm'}]));
  const edges=[['dm','ae'],['dm','mh'],['dm','adsl'],['dm','adae'],['adsl','adae']].map(([producer,consumer])=>({producer,consumer,datasets:['data'],evidence:'log'}));
  check({order,waveOf,edges},programs);
});

test('graph datasets are labelled once at their producer', () => {
  const order=['dm','ae','mh','adsl','adae'],waveOf={dm:0,ae:1,mh:1,adsl:1,adae:2};
  const programs=Object.fromEntries(order.map(name=>[name,{class:name==='adsl'||name==='adae'?'adam':'sdtm'}]));
  const edges=[['dm','ae'],['dm','mh'],['dm','adsl'],['dm','adae'],['adsl','adae']].map(([producer,consumer])=>({producer,consumer,datasets:[producer==='dm'?'DM.xlsx':'adsl.xlsx'],evidence:'log'}));
  const plan={order,waveOf,edges},plain=GR.layout(plan,programs),lay=GR.layout(plan,programs,null,{datasets:true});
  assert.strictEqual(lay.ports.length,2);
  assert.deepStrictEqual(lay.ports.map(p=>[p.producer,p.label]),[['dm','DM.xlsx'],['adsl','adsl.xlsx']]);
  assert.strictEqual((GR.renderSvg(lay,{datasets:true}).match(/class="bs-ds-pill/g)||[]).length,2);
  const port=lay.ports.find(p=>p.producer==='dm');
  lay.edges.filter(e=>e.producer==='dm').forEach(e=>assert.deepStrictEqual(e.points[0],[port.x+port.w,port.y]));
  lay.ports.forEach(p=>lay.nodes.forEach(n=>assert.ok(p.x+p.w<=n.x || p.x>=n.x+GR.NODE_W || p.y+8<=n.y || p.y-8>=n.y+GR.NODE_H)));
  lay.edges.forEach(e=>e.points.slice(1).forEach((p,i)=>{
    const prev=e.points[i];assert.ok(p[0]===prev[0] || p[1]===prev[1]);
    lay.nodes.filter(n=>n.name!==e.producer && n.name!==e.consumer).forEach(n=>{
      const hit=p[0]===prev[0]?p[0]>n.x && p[0]<n.x+GR.NODE_W && Math.max(p[1],prev[1])>n.y && Math.min(p[1],prev[1])<n.y+GR.NODE_H:
        p[1]>n.y && p[1]<n.y+GR.NODE_H && Math.max(p[0],prev[0])>n.x && Math.min(p[0],prev[0])<n.x+GR.NODE_W;
      assert.ok(!hit,e.producer+' → '+e.consumer+' crosses '+n.name);
    });
  }));
  assert.ok(lay.width>plain.width);assert.ok(!plain.ports);
  assert.deepStrictEqual(GR.layout(plan,programs,null,{datasets:false}),plain);
  const many={...plan,edges:['one.xlsx','two.xlsx','three.xlsx'].map((label,i)=>({producer:'dm',consumer:order[i+1],datasets:[label],evidence:'log'}))};
  const stacked=GR.layout(many,programs,null,{datasets:true});
  assert.deepStrictEqual(stacked.ports.map(p=>p.label),['one.xlsx','+2 more']);
  assert.deepStrictEqual(stacked.ports[1].more,['two.xlsx','three.xlsx']);
  stacked.edges.slice(1).forEach(e=>assert.deepStrictEqual(e.points[0],[stacked.ports[1].x+stacked.ports[1].w,stacked.ports[1].y]));
  assert.ok(GR.renderSvg(stacked,{datasets:true}).includes('<title>two.xlsx, three.xlsx</title>'));
  const pills=GR.renderSvg(lay,{datasets:true}).match(/<g class="bs-ds-pill[\s\S]*?<\/text><\/g>/g);
  assert.strictEqual(pills.length,2);pills.forEach(pill=>assert.ok(pill.includes('bs-ficon-xlsx'),pill));
  const stackedPills=GR.renderSvg(stacked,{datasets:true}).match(/<g class="bs-ds-pill[\s\S]*?<\/text><\/g>/g);
  assert.strictEqual(stackedPills.length,2);assert.ok(stackedPills[1].includes('+2 more'));assert.ok(stackedPills[1].includes('bs-ficon-xlsx'));
  assert.ok(GR.exportSvg(lay,{datasets:true}).includes('.bs-ficon-dataset{color:#378add}'));
});

test('graph edges carry class colour, matching markers and preview data', () => {
  const lay=GR.layout(fixture.plan,byName),svg=GR.renderSvg(lay);
  function pathFor(html,e) {
    return [...html.matchAll(/<path class="bs-edge [^>]+>/g)].map(m=>m[0]).find(tag=>tag.includes('data-producer="'+e.producer+'"') && tag.includes('data-consumer="'+e.consumer+'"'));
  }
  lay.edges.forEach(e=>{
    const cls=byName[e.producer].class;
    assert.deepStrictEqual(e.cls.split(' ').filter(c=>c.startsWith('from-')),['from-'+cls]);
    const tag=pathFor(svg,e);assert.ok(tag);
    assert.ok(tag.includes('marker-end="url(#bsArrow-'+(e.cls.includes('crosses-class')?'amber':cls)+')"'));
    const halo=[...svg.matchAll(/<path class="bs-edge-halo"[^>]+>/g)].map(m=>m[0]).find(tag=>tag.includes('data-producer="'+e.producer+'"') && tag.includes('data-consumer="'+e.consumer+'"'));
    assert.ok(halo);
  });
  const focus=GR.renderSvg(lay,{focus:'adsl.sas',planEdges:fixture.plan.edges});
  assert.ok([...focus.matchAll(/<path class="bs-edge [^>]*is-hot[^>]+>/g)].length>0);
  [...focus.matchAll(/<path class="bs-edge [^>]*is-hot[^>]+>/g)].forEach(m=>assert.ok(m[0].includes('url(#bsArrow-hot)')));
  const custom=GR.layout({order:['<dm>','ae'],waveOf:{'<dm>':0,ae:1},edges:[{producer:'<dm>',consumer:'ae',datasets:['x'],crossesClass:true}]},{'<dm>':{class:'sdtm'},ae:{class:'adam'}});
  const safe=GR.renderSvg(custom);assert.ok(safe.includes('data-producer="&lt;dm&gt;"'));assert.ok(!safe.includes('data-producer="<dm>"'));assert.ok(safe.includes('url(#bsArrow-amber)'));
  const preview=GR.previewSet('adsl.sas',fixture.plan.edges);
  const expected=['adsl.sas',...fixture.plan.edges.filter(e=>e.producer==='adsl.sas'||e.consumer==='adsl.sas').flatMap(e=>[e.producer,e.consumer])];
  assert.deepStrictEqual(Object.keys(preview.nodes).sort(),[...new Set(expected)].sort());
  assert.deepStrictEqual(preview.edges,fixture.plan.edges.map((e,i)=>e.producer==='adsl.sas'||e.consumer==='adsl.sas'?i:null).filter(i=>i!==null));
  assert.ok(!preview.nodes['l_ae.sas']);
  assert.ok(GR.exportSvg(lay).includes('.bs-edge.from-sdtm{stroke:#378add}'));
  ['sdtm','adam','tlf','other','amber','hot','up'].forEach(name=>assert.ok(svg.includes('id="bsArrow-'+name+'"')));
});

test('related: adae has 4 upstream and 3 downstream', () => {
  const rel = GR.related('adae.sas', fixture.plan.edges);
  assert.deepStrictEqual(Object.keys(rel.upstream).sort(), ['adsl.sas', 'ae.sas', 'dm.sas', 'ex.sas']);
  assert.strictEqual(Object.keys(rel.downstream).length, 3);
});

test('export svg', () => {
  const svg = GR.exportSvg(GR.layout(fixture.plan, byName));
  assert.ok(svg.indexOf('<svg') === 0);
  assert.strictEqual((svg.match(/<g class="bs-node/g) || []).length, 9);
  assert.ok(svg.indexOf('<style>') > 0);
});

test('graph nodes carry Run, Log and Program buttons', () => {
  const lay = GR.layout(fixture.plan, byName);
  const hasLog = Object.fromEntries(lay.nodes.map(node => [node.name, true]));
  const actions = { canRun: true, hasLog };
  const svg = GR.renderSvg(lay, { actions });
  const nodes = [...svg.matchAll(/<g class="bs-node\b[\s\S]*?<\/g>/g)].map(match => match[0]);
  const buttons = (markup, act = '[a-z]+') =>
    [...markup.matchAll(new RegExp('<g class="bs-act [^"]+" data-act="' + act + '"[^>]*>[\\s\\S]*?<\\/g>', 'g'))]
      .map(match => match[0]);
  assert.strictEqual(GR.NODE_W, 280);
  assert.strictEqual(nodes.length, lay.nodes.length);
  nodes.forEach(node => assert.ok(!node.includes('data-act')));
  assert.strictEqual((svg.match(/<\/g><g class="bs-acts\b/g) || []).length, lay.nodes.length);
  assert.strictEqual(buttons(svg).length, lay.nodes.length * 3);
  lay.nodes.forEach(({ name }) => {
    const actual = buttons(svg).filter(button => button.includes('data-name="' + name + '"'));
    const count = Object.keys(GR.related(name, fixture.plan.edges).downstream).length;
    const runLabel = count ? 'Run Program + ' + count + (count === 1 ? ' dependent' : ' dependents') : 'Run Program';
    const expected = [['run', runLabel, 154], ['log', 'View Log', 188], ['program', 'View Program', 222]];
    assert.strictEqual(actual.length, expected.length);
    expected.forEach(([action, verb, x], index) => {
      const button = actual[index], label = verb + ' — ' + name;
      assert.ok(button.includes('data-act="' + action + '"'));
      assert.ok(button.includes('aria-label="' + label + '" data-tip="' + label + '"'));
      assert.ok(button.includes('role="button" tabindex="0"'));
      assert.ok(button.includes('transform="translate(' + x + ' 5)"'));
      assert.ok(button.includes('width="28" height="28" rx="6"'));
    });
  });

  const [running, waiting] = lay.nodes.map(node => node.name);
  const status = { [running]: 'running', [waiting]: 'waiting' };
  const busy = GR.renderSvg(lay, { status, actions: { canRun: false, hasLog: {} } });
  const busyNodes = [...busy.matchAll(/<g class="bs-node\b[\s\S]*?<\/g>/g)].map(match => match[0]);
  assert.match(busyNodes[0], /class="bs-node-state is-running" x="20" y="30">Running…/);
  assert.match(busyNodes[1], /class="bs-node-state is-waiting" x="20" y="30">Waiting/);
  busyNodes.slice(2).forEach(node => assert.ok(!node.includes('bs-node-state')));
  const runs = buttons(busy, 'run');
  runs.forEach(button => assert.ok(button.includes('aria-disabled="true"')));
  const spinner = runs.find(button => button.includes('data-name="' + running + '"'));
  assert.ok(spinner.includes('is-busy') && spinner.includes('bs-act-spin'));
  assert.ok(spinner.includes('Running Program — ' + running));
  runs.filter(button => button !== spinner).forEach(button => assert.ok(button.includes('is-disabled')));
  buttons(busy, 'log').forEach(button => {
    assert.ok(button.includes('No log available — ') && button.includes('tabindex="-1"'));
  });
  assert.ok(!GR.renderSvg(lay).includes('data-act'));
  const exported = GR.exportSvg(lay, { actions, status });
  assert.ok(!exported.includes('data-act') && !exported.includes('bs-node-state'));
  const filtered = GR.layout(fixture.plan, byName, [running]);
  if (Object.keys(GR.related(running, fixture.plan.edges).downstream).length) {
    assert.match(GR.renderSvg(filtered, { actions, planEdges: fixture.plan.edges }), /Run Program \+ [1-9]/);
  }

  const names = ['<dm>', 'abcdefghijklmnopqrs.sas'];
  const custom = GR.layout({ order: names, waveOf: {}, edges: [] },
    Object.fromEntries(names.map(name => [name, { class: 'sdtm' }])));
  const safe = GR.renderSvg(custom, { actions: { canRun: true, hasLog: { '<dm>': true } } });
  ['Run Program', 'View Log', 'View Program'].forEach(verb => assert.ok(safe.includes(verb + ' — &lt;dm&gt;')));
  assert.ok(safe.includes('<title>' + names[1] + ' ·'));
  assert.ok(safe.includes('>abcdefghijklmnop…</text>'));
});

/* schedule */
test('summary text matches the server wording', () => {
  assert.strictEqual(SC.summaryText({ type: 'weekly', daysOfWeek: ['Thu', 'Mon'], time: '02:00', startDate: '2026-10-20', endDate: '2026-12-31' }),
    'Runs every Monday and Thursday at 2:00 AM, from October 20, 2026 to December 31, 2026.');
  const daily = { type: 'daily', time: '02:00', startDate: '2026-12-30' };
  assert.strictEqual(SC.summaryText(daily), 'Runs every day at 2:00 AM, from December 30, 2026.');
  assert.strictEqual(SC.summaryText({ ...daily, endDate: '2027-12-30' }),
    'Runs every day at 2:00 AM, from December 30, 2026 to December 30, 2027.');
  assert.strictEqual(SC.summaryText({ type: 'daily', interval: 1, weekdaysOnly: true, time: '14:30' }), 'Runs every weekday at 2:30 PM');
  assert.strictEqual(SC.summaryText({ type: 'monthly', dayOfMonth: 22, time: '00:15' }), 'Runs on the 22nd of every month at 12:15 AM');
  assert.strictEqual(SC.timeOptions().length, 96);
});

test('schedule card and history list markup', () => {
  const html = SC.renderList([{ id: 's-1', name: 'Nightly', enabled: true, summaryText: 'Runs every day at 2:00 AM',
    nextRunAt: '2026-10-20T02:00:00-04:00', history: [{ at: 'x', result: 'missed' }] }]);
  assert.ok(html.indexOf('pill-warning') > 0 && html.indexOf('Run now') > 0);
  const list = HI.renderList([{ runId: 'r-1', createdAt: '2026-10-16T14:00:00-04:00', status: 'finished', source: 'schedule:s-1',
    summary: { total: 9, ran: 8, errors: 1, skipped: 0 }, options: { executionMode: 'waves' } }], 'r-1');
  assert.ok(list.indexOf('scheduled') > 0 && list.indexOf('1 error') > 0 && list.indexOf('is-selected') > 0);
});

test('history detail uses friendly dates while the left list stays compact', () => {
  const year=new Date().getFullYear();
  const startedAt=year+'-10-23T21:25:00';
  const record={runId:'r-1',createdAt:startedAt,startedAt,finishedAt:year+'-10-23T21:25:03',options:{},
    programs:[{name:'a.sas',wave:0,status:'Ran',startedAt}]};
  const html=HI.renderDetail(record);
  assert.ok(html.includes('Oct 23, 9:25 PM · 3.0s'));
  assert.ok(html.includes('<td class="mono">Oct 23, 9:25 PM</td>'));
  assert.ok(!html.includes('10-23 21:25'));
  assert.ok(HI.renderList([record]).includes('10-23 21:25'));
});

test('history disclosure renders persistent open state and raw run details', () => {
  const run={runId:'r-1',source:'schedule:s-1',status:'finished',createdAt:'2026-10-16T14:00:00-04:00',
    startedAt:'2026-10-16T14:00:00-04:00',finishedAt:'2026-10-16T14:01:00-04:00',
    summary:{total:9,ran:8,errors:1,skipped:0,cancelled:0},options:{executionMode:'waves'}};
  const open=HI.renderList([run],null,Date.now(),{open:{'r-1':true}});
  ['is-open','aria-expanded="true"','id="vd-r-1"','schedule:s-1','Run ID','Programs','Source'].forEach(t=>assert.ok(open.includes(t),t));
  const closed=HI.renderList([run],null,Date.now());
  assert.ok(closed.includes('aria-expanded="false"'));assert.ok(!closed.includes('is-open'));
});

test('history marks only summaries that overflow', () => {
  function row(id,width){
    const classes=new Set();
    return {classes,getAttribute:()=>id,querySelector:()=>({scrollWidth:width,clientWidth:200}),
      classList:{contains:c=>classes.has(c),add:c=>classes.add(c),remove:c=>classes.delete(c),
        toggle:(c,on)=>on?classes.add(c):classes.delete(c)}};
  }
  const rows=[row('r-1',300),row('r-2',100)];
  const list={querySelectorAll:()=>rows};
  assert.deepStrictEqual(HI.markOverflow(list),['r-1']);
  assert.ok(rows[0].classes.has('has-more'));assert.ok(!rows[1].classes.has('has-more'));
  rows[0].classes.add('is-open');
  assert.deepStrictEqual(HI.markOverflow(list),['r-1']);
  assert.ok(rows[0].classes.has('is-open'));
});

test('history rows cannot shrink and disclosure clicks precede selection', () => {
  const fs=require('fs');
  const css=fs.readFileSync('www/css/batch-studio.css','utf8');
  assert.ok(/\.version-row\{flex:none/.test(css));
  const source=fs.readFileSync('www/js/bs-app.js','utf8');
  const handler=source.slice(source.indexOf("$('historyList').addEventListener('click'"),source.indexOf("$('historyDetail').addEventListener"));
  assert.ok(handler.indexOf('data-toggle-run')>=0);
  assert.ok(handler.indexOf('data-toggle-run')<handler.indexOf("'[data-run]'"));
});

test('history expansion survives renders without changing the selected run', () => {
  const fs=require('fs'),vm=require('vm');
  const source=fs.readFileSync('www/js/bs-app.js','utf8');
  const events={},elements={historyDetail:{innerHTML:''},historyList:{innerHTML:'',addEventListener:(kind,fn)=>events.row=fn},
    btnHistoryExpandAll:{setAttribute:(key,value)=>elements.btnHistoryExpandAll[key]=value,addEventListener:(kind,fn)=>events.all=fn}};
  let observers=0,observed=0,resize;
  const S={runs:[{runId:'r-1'},{runId:'r-2'}],historyOpen:{},historySel:null};
  const env={S,$:id=>elements[id],HI:{...HI,markOverflow:()=>['r-1']},
    window:{ResizeObserver:function(fn){observers++;resize=fn;this.observe=()=>observed++;}}};
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  var historyResizeObserver'),source.indexOf('  /* --------------------------------------------------------------- run */')),env);
  const start=source.indexOf("    $('btnHistoryExpandAll').addEventListener");
  vm.runInContext(source.slice(start,source.indexOf("    $('historyList').addEventListener('keydown'",start)),env);
  env.renderHistory();env.renderHistory();resize();
  assert.strictEqual(observers,1);assert.strictEqual(observed,1);
  events.all();
  assert.strictEqual(S.historyOpen['r-1'],true);assert.strictEqual(S.historyOpen['r-2'],true);
  assert.ok(elements.historyList.innerHTML.includes('aria-expanded="true"'));
  assert.strictEqual(elements.btnHistoryExpandAll.textContent,'Collapse all');
  assert.strictEqual(elements.btnHistoryExpandAll['aria-pressed'],'true');
  env.renderHistory();assert.strictEqual(S.historyOpen['r-1'],true);
  events.row({target:{closest:selector=>selector==='[data-toggle-run]'?{getAttribute:()=> 'r-1'}:null}});
  assert.strictEqual(S.historySel,null);assert.strictEqual(S.historyOpen['r-1'],false);
  assert.strictEqual(elements.btnHistoryExpandAll.textContent,'Expand all');
  events.all();events.all();assert.strictEqual(Object.keys(S.historyOpen).length,0);
});

test('dependency list maps producer writes and reader inputs into gutter arcs', () => {
  const lay = GR.listLayout(['dm.r', 'ae.r'], [{ producer: 'dm.r', consumer: 'ae.r', datasets: ['dm.rds'] }]);
  assert.strictEqual(lay.arcs.length, 1);
  assert.strictEqual(lay.arcs[0].lane, 0);
  assert.strictEqual(lay.arcs[0].backward, false);
  assert.deepStrictEqual(lay.rows[0].writes, ['dm.rds']);
  assert.deepStrictEqual(lay.rows[1].reads, ['dm.rds']);
  const reversed = GR.listLayout(['ae.r', 'dm.r'], [{ producer: 'dm.r', consumer: 'ae.r', datasets: ['dm.rds'] }]);
  assert.strictEqual(reversed.arcs[0].backward, true);
});

test('dependency list tags include dataset and RTF file icons', () => {
  const byName={'t.sas':{writes:[{label:'t.rtf'}],reads:[{label:'ADAM.ADSL'}]}};
  const html=GR.renderList(GR.listLayout(['t.sas'],[],null,byName),{byName});
  assert.ok(html.includes('bs-ficon-rtf'));assert.ok(html.includes('bs-ficon-dataset'));
  assert.ok(html.includes('writes t.rtf'));assert.ok(html.includes('reads ADAM.ADSL'));
  assert.ok(html.includes('title="writes t.rtf"'));assert.ok(html.includes('is-unlinked'));
});

test('list cards carry the same Run, Log and Program buttons as graph nodes', () => {
  const planEdges = fixture.plan.edges;
  const list = GR.listLayout(fixture.plan.order, planEdges, null, byName);
  const graph = GR.layout(fixture.plan, byName);
  const [running, waiting] = fixture.plan.order;
  const actions = { canRun: false, hasLog: { [running]: true } };
  const status = { [running]: 'running', [waiting]: 'waiting' };
  const opts = { byName, actions, planEdges, status };
  const html = GR.renderList(list, opts);
  const svg = GR.renderSvg(graph, opts);
  const faces = markup => [...markup.matchAll(/<rect class="bs-act-bg"[^>]*><\/rect><svg[^>]*>[\s\S]*?<\/svg>/g)]
    .map(match => match[0]).sort();
  assert.strictEqual(faces(html).length, fixture.plan.order.length * 3);
  assert.deepStrictEqual(faces(html), faces(svg));
  const buttonsFor = (markup, name) =>
    [...markup.matchAll(/data-act="(run|log|program)" data-name="([^"]*)"[^>]*aria-label="([^"]*)"/g)]
      .filter(match => match[2] === name).map(match => [match[1], match[3]]);
  const cards = html.split('<div class="dep-card ').slice(1);
  fixture.plan.order.forEach((name, index) => {
    assert.strictEqual(buttonsFor(html, name).length, 3);
    assert.deepStrictEqual(buttonsFor(html, name), buttonsFor(svg, name));
    const card = cards[index];
    assert.ok(card.includes('role="group" aria-label="' + name + '"'));
    assert.ok(card.indexOf('class="dep-group') < card.indexOf('class="dep-acts '));
    assert.ok(card.indexOf('class="dep-acts ') < card.indexOf('class="dep-tags"'));
  });
  assert.match(cards[0], /dep-state is-running">Running…/);
  assert.match(cards[0], /dep-act is-busy[\s\S]*bs-act-spin/);
  assert.match(cards[1], /dep-state is-waiting">Waiting/);
  assert.match(cards[1], /data-tip="No log available — [^"]+" aria-disabled="true" tabindex="-1"/);
  const plain = GR.renderList(list, { byName });
  assert.ok(!plain.includes('data-act') && plain.includes('role="button"'));

  const order = ['first.r', 'middle.r', 'last.r', 'independent.r'];
  const edges = [
    { producer: 'first.r', consumer: 'middle.r', datasets: ['first.csv'] },
    { producer: 'middle.r', consumer: 'last.r', datasets: ['middle.csv'] }
  ];
  for (const focus of ['first.r', 'last.r']) {
    const rendered = GR.renderList(GR.listLayout(order, edges, focus), { focus, actions, planEdges: edges });
    const focusedCards = rendered.split('<div class="dep-card ').slice(1);
    for (const card of focusedCards.slice(0, 3)) {
      assert.match(card, /<span class="dep-acts bs-acts">/);
    }
    assert.match(focusedCards[3], /<span class="dep-acts bs-acts is-dim">/);
  }
});

test('SAS RTF and TLFDATA are displayed as separate writes', () => {
  const name='t_aesi_smq_pt_001.sas';
  const byName={[name]:{writes:[
    {label:'TLFDATA.T_9_10_02_51',key:'TLFDATA.T_9_10_02_51'},
    {label:'t-9-10-02-51.rtf',key:'OUTPUT.t-9-10-02-51.rtf'}],reads:[]}};
  const lay=GR.listLayout([name],[],null,byName);
  assert.deepStrictEqual(lay.rows[0].writes,['TLFDATA.T_9_10_02_51','t-9-10-02-51.rtf']);
  assert.strictEqual(lay.arcs.length,0);
  const html=GR.renderList(lay,{byName});
  assert.ok(html.includes('writes TLFDATA.T_9_10_02_51</span>'));
  assert.ok(html.includes('writes t-9-10-02-51.rtf</span>'));
  assert.ok(!html.includes(' +1'));
  assert.ok(html.includes('title="writes t-9-10-02-51.rtf"'));
  assert.ok(html.includes('bs-ficon-rtf'));
  assert.ok(!html.includes('no datasets found'));
});

test('dependency list places longer shared arcs outside and focuses direct neighbours', () => {
  const edges = [
    { producer: 'dm.r', consumer: 'ae.r', datasets: ['dm.rds'] },
    { producer: 'dm.r', consumer: 'adsl.r', datasets: ['dm.rds', 'dm.xpt'] }
  ];
  const lay = GR.listLayout(['dm.r', 'unrelated.r', 'ae.r', 'adsl.r'], edges, 'dm.r');
  assert.strictEqual(lay.lanes, 2);
  assert.ok(lay.arcs.find(e => e.consumer === 'adsl.r').lane > lay.arcs.find(e => e.consumer === 'ae.r').lane);
  assert.strictEqual(lay.rows[1].related, false);
  assert.strictEqual(lay.rows[2].related, true);
  assert.deepStrictEqual(lay.rows[0].writes, ['dm.rds', 'dm.xpt']);
  const separate = GR.listLayout(['a', 'b', 'c', 'd'], [
    { producer: 'a', consumer: 'b', datasets: [] }, { producer: 'c', consumer: 'd', datasets: [] }
  ]);
  assert.strictEqual(separate.lanes, 1);
});

test('dependency list shows every dense link and offers a focused-view reset', () => {
  const order = Array.from({ length: 10 }, (_, i) => 'p' + i);
  const edges = order.slice(1).map(n => ({ producer: 'p0', consumer: n, datasets: ['data'] }));
  const lay = GR.listLayout(order, edges);
  assert.strictEqual(lay.lanes, 9);
  const html=GR.renderList(lay);
  assert.strictEqual((html.match(/class="dep-arc/g)||[]).length,9);
  assert.ok(!html.includes('Select a program'));
  assert.ok(!html.includes('dep-hint'));
  assert.ok(Number(/padding-left:([\d.]+)px/.exec(html)[1])<=144);
  const focused = GR.listLayout(order, edges, 'p1');
  assert.strictEqual(focused.arcs.length, 1);
  assert.strictEqual(focused.rows[2].related, false);
  const focusedHtml=GR.renderList(focused,{focus:'p1'});
  assert.ok(focusedHtml.includes('data-deps-all'));
  assert.ok(focusedHtml.includes('Showing links for'));
  assert.ok(GR.renderList(focused,{focus:'<p1>'}).includes('&lt;p1&gt;'));
});

test('Dependencies view defaults to Graph, shown first', () => {
  const fs = require('fs');
  const vm = require('vm');
  const html = fs.readFileSync(path.join(__dirname, '../../www/index.html'), 'utf8');
  const selector = html.match(/<div\b[^>]*\bid="depsViewSeg"[^>]*>([\s\S]*?)<\/div>/);
  assert.ok(selector, 'Dependencies view selector is present');
  const buttons = [...selector[1].matchAll(/<button\b[^>]*>/g)].map(([button]) => button);
  assert.strictEqual(buttons.length, 2);
  assert.match(buttons[0], /data-view="graph"/);
  assert.match(buttons[0], /class="seg-btn is-on"/);
  assert.match(buttons[0], /aria-selected="true"/);
  assert.match(buttons[0], /tabindex="0"/);
  assert.match(buttons[1], /data-view="list"/);
  assert.match(buttons[1], /class="seg-btn"/);
  assert.match(buttons[1], /aria-selected="false"/);
  assert.match(buttons[1], /tabindex="-1"/);

  const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
  const state = source.match(/  var S = \{([\s\S]*?)\n  \};/);
  assert.ok(state, 'Initial application state is present');
  const defaultView = state[1].match(/depsView:\s*'([^']+)'/);
  assert.strictEqual(defaultView && defaultView[1], 'graph');
  assert.doesNotMatch(state[1], /depsView:\s*'list'/);

  const elements = {};
  const calls = [];
  const env = {
    S: { plan: { edges: [], waveOf: {} }, depsView: defaultView[1], byName: {}, programs: [] },
    document: { querySelectorAll: () => [] },
    $: id => elements[id] || (elements[id] = { getAttribute: () => 'false', querySelectorAll: () => [] }),
    isRunning: () => false,
    order: () => [],
    GR: {
      layout: () => ({ nodes: [{}] }),
      matchOrder: GR.matchOrder,
      listLayout: () => ({}),
      renderSvg: () => { calls.push('graph'); return ''; },
      renderList: () => { calls.push('list'); return ''; }
    }
  };
  const renderGraph = source.slice(source.indexOf('  function renderGraph('), source.indexOf('  function toggleDepsFocus('));
  vm.runInNewContext(renderGraph, env);
  env.renderGraph();
  assert.deepStrictEqual(calls, ['graph']);
  assert.strictEqual(env.$('depsSearch').hidden, true);

  env.S.depsView = 'list';
  env.renderGraph();
  assert.deepStrictEqual(calls, ['graph', 'list']);
  assert.strictEqual(env.$('depsSearch').hidden, false);
});

test('dependency focus toggles independently of the current program', () => {
  const fs=require('fs'),vm=require('vm');
  const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
  const handlers=source.slice(source.indexOf('  function renderGraph('),source.indexOf('  /* ----------------------------------------------------------- history */'));
  const S={plan:{edges:[],waveOf:{}},depsView:'list',byName:{},focus:'ae.r',depsFocus:null,programs:[]};
  const calls=[],focused=[],svg=[],elements={},events={},opened=[];
  const env={S,document:{querySelectorAll:()=>[],querySelector:()=>null,
      addEventListener:(type,fn)=>{events['document-'+type]=fn;}},
    $:id=>elements[id]||(elements[id]={getAttribute:()=> 'false',querySelectorAll:()=>[],addEventListener:(type,fn)=>{events[type]=fn;}}),order:()=>['dm.r','ae.r'],
    isRunning:()=>false,
    renderWorkHead:()=>{},
    focus:name=>{focused.push(name);S.focus=name;},statusOf:()=>'',
    GR:{matchOrder:GR.matchOrder,listLayout:(order,edges,focus)=>{calls.push(focus);return {};},renderList:(lay,opts)=>{assert.strictEqual(opts.focus,S.depsFocus);return '';},
      layout:()=>({nodes:[{}]}),renderSvg:(lay,opts)=>{svg.push(opts.focus);return '';}}};
  vm.createContext(env);vm.runInContext(handlers,env);
  env.renderGraph();assert.strictEqual(calls.pop(),null);
  env.toggleDepsFocus('dm.r');assert.strictEqual(calls.pop(),'dm.r');assert.deepStrictEqual(focused,['dm.r']);
  env.toggleDepsFocus('dm.r');assert.strictEqual(calls.pop(),null);assert.deepStrictEqual(focused,['dm.r']);
  S.focus='ae.r';env.renderGraph();assert.strictEqual(calls.pop(),null);
  S.depsView='graph';env.renderGraph();assert.strictEqual(svg.pop(),null);
  env.toggleDepsFocus('dm.r');assert.strictEqual(svg.pop(),'dm.r');
  vm.runInContext(source.slice(source.indexOf('  function setTab('),source.indexOf('  function focus(')),env);
  S.depsView='list';env.setTab('deps');assert.strictEqual(calls.pop(),null);
  env.openProgram=n=>opened.push(n);
  vm.runInContext(source.slice(source.indexOf("    $('graphWrap').addEventListener('click'"),source.indexOf("    $('btnGraphFit').addEventListener('click'")),env);
  const keyStart=source.indexOf("    document.addEventListener('keydown'",source.indexOf('    // keyboard'));
  vm.runInContext(source.slice(keyStart,source.indexOf('    });',keyStart)+7),env);
  const node={getAttribute:()=> 'dm.r'};
  function event(key,all) { return {key,preventDefault:()=>{},target:{closest:selector=>selector==='[data-act]'?null:selector==='[data-deps-all]'?(all?{}:null):node}}; }
  events.click(event());assert.strictEqual(calls.pop(),'dm.r');
  events.click(event());assert.strictEqual(calls.pop(),null);
  events.keydown(event('Enter'));assert.strictEqual(calls.pop(),'dm.r');
  events['document-keydown'](event('Escape'));assert.strictEqual(calls.pop(),null);
  events.keydown(event(' '));assert.strictEqual(calls.pop(),'dm.r');
  events.click(event(undefined,true));assert.strictEqual(calls.pop(),null);
  events.click({...event(),detail:2});assert.strictEqual(S.tab,'program');
  assert.deepStrictEqual(opened,['dm.r']);
  assert.strictEqual(events.dblclick,undefined);
});

test('graph node buttons run, open log and open program', () => {
  const fs = require('fs'), vm = require('vm');
  const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
  const planOrder = ['dm.r', 'lb.r', 'ae.r', 'adae.r'];
  const S = {
    plan: { order: planOrder, edges: [{ producer: 'dm.r', consumer: 'ae.r' }, { producer: 'ae.r', consumer: 'adae.r' }], waveOf: {} },
    depsView: 'graph', depsFocus: 'ae.r', tab: 'deps',
    programs: [{ name: 'dm.r', log: { path: '/dm.log' } }, { name: 'ae.r' }, { name: 'lb.r' }, { name: 'adae.r' }],
    runRows: { 'ae.r': { logPath: '/ae-latest.log' } }
  };
  S.byName = Object.fromEntries(S.programs.map(program => [program.name, program]));
  const events = {}, calls = [], renders = [], timers = new Map();
  let onStarted;
  let nextTimer = 0;
  const wrap = {
    scrollLeft: 240, scrollTop: 120,
    set innerHTML(value) { this.scrollLeft = this.scrollTop = 0; },
    querySelectorAll: () => [],
    addEventListener: (name, fn) => { events[name] = fn; }
  };
  const tip = { hidden: true, offsetWidth: 140, style: {} };
  const elements = { graphWrap: wrap, graphTip: tip };
  const env = {
    S, $: id => elements[id] || (elements[id] = { getAttribute: () => 'false' }),
    document: { querySelectorAll: () => [], documentElement: { clientWidth: 600 } },
    isRunning: () => S.active, statusOf: () => '',
    order: () => S.manualOrder || planOrder,
    runOrder: () => ['ae.r'],
    startRun: (names, opts) => { calls.push(['run', ...names]); onStarted = opts && opts.onStarted; },
    focus: name => { S.focus = name; env.renderGraph(); },
    setTab: tab => {
      calls.push([tab, S.focus]);
      S.tab = tab;
      wrap.scrollLeft = wrap.scrollTop = 0;
    },
    setTimeout: (fn, delay) => {
      const id = ++nextTimer;
      timers.set(id, { fn: () => { timers.delete(id); fn(); }, delay });
      return id;
    },
    clearTimeout: id => { timers.delete(id); },
    RL: require(path.join(__dirname, '../../www/js/bs-runlist.js')),
    GR: { related: GR.related, matchOrder: GR.matchOrder, listLayout: () => ({}),
      layout: () => ({ nodes: [{}] }), renderSvg: (layout, opts) => { renders.push(opts); return ''; },
      renderList: (layout, opts) => { renders.push(opts); return ''; } }
  };
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  function renderGraph('), source.indexOf('  /* ----------------------------------------------------------- history */')), env);
  vm.runInContext(source.slice(source.indexOf("    $('graphWrap').addEventListener('click'"), source.indexOf("    $('btnGraphFit').addEventListener('click'")), env);
  env.renderGraph();
  assert.strictEqual(renders.at(-1).actions.canRun, true);
  assert.strictEqual(renders.at(-1).actions.hasLog['dm.r'], true);
  assert.strictEqual(renders.at(-1).actions.hasLog['ae.r'], true);
  assert.strictEqual(renders.at(-1).actions.hasLog['lb.r'], false);
  assert.deepStrictEqual([wrap.scrollLeft, wrap.scrollTop], [240, 120]);
  S.runPending = true;
  env.renderGraph();
  assert.strictEqual(renders.at(-1).actions.canRun, false);
  S.runPending = false;

  function event(act, { key, disabled, card } = {}) {
    const button = {
      dataset: { act, name: 'dm.r', tip: 'View <Data>' },
      getAttribute: () => String(!!disabled),
      getBoundingClientRect: () => ({ left: 40, bottom: 70 }),
      contains: () => false
    };
    return {
      key, type: key ? 'keydown' : 'click',
      target: { closest: selector => selector === '[data-act]' ? button : selector === '.bs-node, .dep-card' ? card : null },
      preventDefault() { this.prevented = true; },
      stopPropagation() { this.stopped = true; }
    };
  }
  const run = event('run');
  events.click(run);
  assert.ok(run.stopped);
  assert.deepStrictEqual(calls.pop(), ['run', 'dm.r', 'ae.r', 'adae.r']);
  onStarted('r-chain');
  assert.strictEqual(S.graphRunId, 'r-chain');
  S.manualOrder = ['adae.r', 'ae.r', 'dm.r', 'lb.r'];
  events.click(event('run'));
  assert.deepStrictEqual(calls.pop(), ['run', 'dm.r', 'ae.r', 'adae.r']);
  assert.strictEqual(S.depsFocus, 'ae.r');
  S.active = true;
  env.renderGraph();
  assert.strictEqual(renders.at(-1).actions.canRun, false);
  events.click(run);
  assert.strictEqual(calls.length, 0);
  S.active = false;

  events.click(event('log'));
  assert.deepStrictEqual(calls.pop(), ['log', 'dm.r']);
  assert.strictEqual(S.logDrill, 'dm.r', 'open the clicked program even when another is selected');
  S.tab = 'deps';
  env.renderGraph();
  assert.deepStrictEqual([wrap.scrollLeft, wrap.scrollTop], [240, 120]);
  const program = event('program', { key: ' ' });
  events.keydown(program);
  assert.ok(program.stopped && program.prevented);
  assert.deepStrictEqual(calls.pop(), ['program', 'dm.r']);
  assert.strictEqual(S.depsFocus, 'ae.r');
  S.tab = 'deps';
  env.renderGraph();
  S.depsView = 'list';
  wrap.scrollLeft = 24;
  wrap.scrollTop = 60;
  env.renderGraph();
  assert.strictEqual(renders.at(-1).actions.canRun, true);
  assert.strictEqual(renders.at(-1).planEdges, S.plan.edges);
  assert.deepStrictEqual([wrap.scrollLeft, wrap.scrollTop], [24, 60]);
  events.click(event('program', { card: { getAttribute: () => 'dm.r' } }));
  assert.deepStrictEqual(calls.pop(), ['program', 'dm.r']);
  assert.strictEqual(S.depsFocus, 'ae.r');
  events.keydown(event('run', { key: 'Enter', disabled: true }));
  events.click(event('log', { disabled: true }));
  assert.strictEqual(calls.length, 0);

  S.tab = 'deps';
  events.mouseover(event('log'));
  assert.ok(tip.hidden);
  const [{ fn, delay }] = timers.values();
  assert.strictEqual(delay, 300);
  fn();
  assert.strictEqual(tip.hidden, false);
  assert.strictEqual(tip.textContent, 'View <Data>');
  assert.strictEqual(tip.style.top, '76px');
  events.scroll();
  assert.ok(tip.hidden);
  events.focusin(event('program'));
  env.renderGraph();
  assert.strictEqual(timers.size, 0);
});

test('run spinner keeps spinning across polls and under reduced motion', () => {
  const fs = require('fs'), vm = require('vm');
  const css = fs.readFileSync(path.join(__dirname, '../../www/css/batch-studio.css'), 'utf8');
  assert.ok(!/\.bs-act-spin\s*\{[^}]*\banimation\s*:\s*none\b/.test(css), 'Run spinner animation must stay enabled');
  assert.match(css, /\.bs-act-spin\s*\{[^}]*\banimation\s*:\s*tlf-status-spin\b/);
  assert.match(css, /@media\s*\(prefers-reduced-motion\s*:\s*reduce\)\s*\{\s*\.bs-act-spin\s*\{[^}]*\banimation-duration\s*:\s*1\.6s\b/);

  const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
  const graph = source.slice(source.indexOf('  function renderGraph('), source.indexOf('  function toggleDepsFocus('));
  for (const depsView of ['graph', 'list']) {
    const program = { name: 'dm.r' };
    const S = {
      plan: { edges: [], waveOf: {} }, depsView, programs: [program], byName: { 'dm.r': program },
      runRows: { 'dm.r': { status: 'running' } }
    };
    const spinners = [{ style: {} }, { style: { animationDelay: '-5ms' } }];
    let writes = 0;
    const wrap = {
      set innerHTML(html) { writes++; this.firstChild = { html }; },
      querySelectorAll(selector) {
        assert.strictEqual(selector, '.bs-act-spin');
        return spinners;
      }
    };
    const render = (layout, opts) => opts.status['dm.r'];
    const env = {
      S, $: id => id === 'graphWrap' ? wrap : { getAttribute: () => 'false' },
      document: { querySelectorAll: () => [] }, performance: { now: () => 1234 },
      isRunning: () => true, statusOf: name => S.runRows[name].status, order: () => ['dm.r'],
      GR: { layout: () => ({ nodes: [{}] }), matchOrder: GR.matchOrder, listLayout: () => ({}), renderSvg: render, renderList: render }
    };
    vm.runInNewContext(graph, env);
    env.renderGraph();
    assert.strictEqual(spinners[0].style.animationDelay, '-434ms');
    assert.strictEqual(spinners[1].style.animationDelay, '-5ms');
    env.renderGraph();
    assert.strictEqual(writes, 1, depsView);
    S.runRows['dm.r'].status = 'done';
    env.renderGraph();
    assert.strictEqual(writes, 2, depsView);
  }
});

test('Graph and List include an elapsed marker only for running rows with a start time', () => {
  const [running, waiting] = fixture.plan.order;
  const time = '2026-10-31T09:15:00-07:00';
  const status = { [running]: 'running', [waiting]: 'waiting' };
  const startedAt = { [running]: time, [waiting]: time };
  const actions = { canRun: false, hasLog: {} };
  const options = { status, actions, planEdges: fixture.plan.edges };
  const graph = GR.layout(fixture.plan, byName);
  const list = GR.listLayout(fixture.plan.order, fixture.plan.edges);
  const marker = 'class="bs-elapsed" data-run-start="' + time + '"';

  assert.ok(GR.renderSvg(graph, { ...options, startedAt }).includes('Running… <tspan ' + marker + '></tspan>'));
  assert.ok(GR.renderList(list, { ...options, startedAt }).includes('Running… <span ' + marker + '></span>'));
  for (const render of [opts => GR.renderSvg(graph, opts), opts => GR.renderList(list, opts)]) {
    assert.ok(!render(options).includes('bs-elapsed'));
    assert.ok(!render({ ...options, startedAt: { [waiting]: time } }).includes('bs-elapsed'));
  }
});

test('elapsed labels tick in place across polls and stop when the run ends', () => {
  const fs = require('fs'), vm = require('vm');
  const U = require('../../www/js/bs-util.js');
  const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
  const graph = source.slice(source.indexOf('  function renderGraph('), source.indexOf('  function toggleDepsFocus('));
  const startedAt = '2026-10-31T09:15:00-07:00';
  const [name] = fixture.plan.order;
  for (const depsView of ['graph', 'list']) {
    const S = {
      plan: fixture.plan, byName, programs: fixture.programs, depsView, tab: 'deps',
      runRows: { [name]: { status: 'running', startedAt } }
    };
    let now = Date.parse(startedAt) + 75000, writes = 0, starts = 0, elapsed, timer;
    const wrap = {
      set innerHTML(html) {
        writes++;
        this.firstChild = {};
        const start = /data-run-start="([^"]*)"/.exec(html);
        elapsed = start ? { dataset: { runStart: start[1] }, textContent: '' } : null;
      },
      querySelectorAll: () => []
    };
    const env = {
      S, U, GR, $: id => id === 'graphWrap' ? wrap : { getAttribute: () => 'false' },
      document: { querySelectorAll: selector => selector === '#graphWrap .bs-elapsed[data-run-start]' && elapsed ? [elapsed] : [] },
      Date: { now: () => now, parse: Date.parse },
      isRunning: () => true, statusOf: program => S.runRows[program]?.status, order: () => fixture.plan.order,
      setInterval(fn, delay) { assert.strictEqual(delay, 1000); timer = fn; return ++starts; },
      clearInterval(id) { assert.strictEqual(id, starts); timer = null; }
    };
    vm.runInNewContext(graph, env);
    env.renderGraph();
    env.tickElapsed();
    assert.strictEqual(elapsed.textContent, '1m 15s');
    now += 1000;
    env.renderGraph();
    assert.strictEqual(elapsed.textContent, '1m 16s');
    assert.strictEqual(writes, 1, depsView);
    assert.strictEqual(starts, 1, depsView);
    now += 1000;
    timer();
    assert.strictEqual(elapsed.textContent, '1m 17s');
    S.runRows[name].status = 'done';
    env.renderGraph();
    assert.strictEqual(elapsed, null);
    assert.strictEqual(timer, null);
    S.runRows[name] = { status: 'running', startedAt: new Date(now).toISOString() };
    env.renderGraph();
    assert.strictEqual(elapsed.textContent, '0s');
    assert.strictEqual(starts, 2);
    S.tab = 'order';
    timer();
    assert.strictEqual(timer, null);
  }
});

test('graph run ends with an error summary only when needed', () => {
  const fs = require('fs'), vm = require('vm');
  const source = fs.readFileSync(path.join(__dirname, '../../www/js/bs-app.js'), 'utf8');
  const S = { graphRunId: 'r-1' };
  const body = {};
  const counts = {};
  let opened = 0, closed = 0;
  const actions = [];
  const elements = { runSummaryBody: body, runSummaryCounts: counts,
    runSummaryDialog: { showModal: () => { opened++; }, close: () => { closed++; } } };
  const env = { S, $: id => elements[id], U: require('../../www/js/bs-util.js'),
    graphAction: (act, name) => actions.push([act, name]) };
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  function graphRunRowHasError('), source.indexOf('  function startRun(')), env);
  const clean = { name: 'dm.r', status: 'Ran' };
  const error = { name: 'ae.r', status: 'Error', issues: { errors: 2 } };
  const skipped = { name: 'adae.r', status: 'Skipped', skipReason: 'upstream failed: ae.r' };
  const cancelled = { name: 'lb.r', status: 'Cancelled' };
  env.finishGraphRun({ programs: [clean, error, skipped] }, 'r-1');
  assert.strictEqual(opened, 1);
  assert.strictEqual(S.graphRunId, null);
  assert.match(body.innerHTML, /dm\.r[\s\S]*ae\.r[\s\S]*adae\.r/);
  assert.deepStrictEqual(body.innerHTML.match(/data-summary-log="[^"]+"/g), ['data-summary-log="ae.r"']);
  assert.strictEqual(counts.textContent, '1 ran · 1 with errors · 1 skipped');
  body.onclick({ target: { closest: () => ({ dataset: { summaryLog: 'ae.r' } }) } });
  assert.strictEqual(closed, 1);
  assert.deepStrictEqual(actions, [['log', 'ae.r']]);

  S.graphRunId = 'r-1';
  env.finishGraphRun({ programs: [clean, skipped, cancelled] }, 'r-1');
  assert.strictEqual(opened, 1);
  assert.strictEqual(S.graphRunId, null);
  S.graphRunId = 'r-1';
  env.finishGraphRun({ programs: [error] }, 'r-2');
  assert.strictEqual(opened, 1);
  assert.strictEqual(S.graphRunId, 'r-1');

  const warned = { name: 'adsl.r', status: 'Ran', issues: { warnings: 1 } };
  env.finishGraphRun({ programs: [{ ...clean, name: '<x>.r', issues: { errors: 1 } }, warned, cancelled] }, 'r-1');
  assert.strictEqual(opened, 2);
  assert.strictEqual(S.graphRunId, null);
  assert.match(body.innerHTML, /data-summary-log="&lt;x&gt;.r"/);
  assert.match(body.innerHTML, /pill-warning">Warnings/);
  assert.match(counts.textContent, / · 1 cancelled$/);
});

test('dependency list markup has tags, accessible cards, escaped text and backwards warnings', () => {
  const lay = GR.listLayout(['dm.r', 'ae.r'], [{ producer: 'dm.r', consumer: 'ae.r', datasets: ['dm.rds'] }]);
  const html = GR.renderList(lay, { waveOf: { 'dm.r': 0, 'ae.r': 1 } });
  assert.ok(html.includes('writes dm.rds'));
  assert.ok(html.includes('reads dm.rds'));
  assert.ok(html.includes('data-name="ae.r"'));
  assert.ok(html.includes('tabindex="0" role="button"'));
  assert.ok(html.includes('g1'));
  const safe = GR.renderList(GR.listLayout(['<bad>', 'ok'], [{ producer: '<bad>', consumer: 'ok', datasets: ['<data>', 'other'] }]));
  assert.ok(!safe.includes('<bad>'));
  assert.ok(safe.includes('&lt;bad&gt;'));
  assert.ok(safe.includes('&lt;data&gt;'));
  assert.ok(!safe.includes('+1'));
  assert.ok(safe.includes('writes other</span>'));
  assert.ok(safe.includes('reads other</span>'));
  assert.ok(GR.renderList(GR.listLayout(['ae.r', 'dm.r'], [{ producer: 'dm.r', consumer: 'ae.r', datasets: [] }])).includes('runs before its input'));
});

test('fixture dependency list stays within the all-arrows lane limit', () => {
  const lay = GR.listLayout(fixture.plan.order, fixture.plan.edges);
  assert.ok(lay.lanes <= 8);
  assert.strictEqual((GR.renderList(lay).match(/class="dep-arc/g)||[]).length,lay.arcs.length);
  console.log('fixture maximum lane count:', lay.lanes);
});



// Dependencies PDF report contract.
test('PDF report contains title, diagram and dataset directions', () => {
  const Pdf = require('../../www/js/bs-pdf.js');
  const data = {study:'test',root:'/studies/test',generated:'2026-10-20 10:30',
    programs:[{name:'dm.r',folder:'pgm',wave:0,modified:'2026-10-20 09:00',size:1536},
      {name:'ae.r',folder:'pgm',wave:1,modified:'2026-10-20 09:00',size:999}],
    order:['dm.r','ae.r'],edges:[{producer:'dm.r',consumer:'ae.r',datasets:['dm.rds']}],classOf:{'dm.r':'sdtm','ae.r':'adam'}};
  const bytes=GR.buildDepsPdf(Pdf,data), raw=Buffer.from(bytes).toString('latin1');
  assert.ok(raw.startsWith('%PDF-1.4'));
  ['(Batch Studio)','(Dependency diagram)','(writes dm.rds)','(reads dm.rds)'].forEach(s=>assert.ok(raw.includes(s),s));
  assert.ok(raw.includes('0.55 0.36 0.96 RG'),'rds icon colour');
  const adsl=Buffer.from(GR.buildDepsPdf(Pdf,{...data,edges:[{producer:'dm.r',consumer:'ae.r',datasets:['ADAM.ADSL']}]})).toString('latin1');
  assert.ok(adsl.includes('0.22 0.54 0.87 RG'),'dataset icon colour');
});

test('PDF diagram preserves dense and backward arcs across multiple pages', () => {
  const Pdf=require('../../www/js/bs-pdf.js');
  const order=Array.from({length:65},(_,i)=>'p'+i+'.r');
  const edges=Array.from({length:12},(_,i)=>({producer:order[i],consumer:order[64-i],datasets:['d'+i]}));
  edges.push({producer:order[60],consumer:order[2],datasets:['backwards']});
  const raw=Buffer.from(GR.buildDepsPdf(Pdf,{study:'Long',root:'/long',generated:'today',order,edges,
    programs:order.map(name=>({name,folder:'pgm',size:null})),classOf:{}})).toString('latin1');
  const streams=[...raw.matchAll(/stream\n([\s\S]*?)\nendstream/g)].map(m=>m[1]);
  assert.ok(streams.length>=5);
  assert.ok(streams.some(s=>s.includes('(continues on page ')));
  assert.ok(streams.some(s=>s.includes('(continues from page ')));
  assert.ok(streams.some(s=>s.includes('0.96 0.65 0.14 RG')));
  order.forEach(name=>assert.ok(raw.includes('('+name+')'),name));
  // No List-view eight-lane suppression in a PDF.
  assert.ok(streams.filter(s=>s.includes('(Dependency diagram)'))[0].split(' RG ').length>12);
});



test('dependency cards use all program evidence, mark unlinked datasets and retain one arc', () => {
  const byName={
    'ae.r':{writes:[{label:'unread.rds'},{label:'ae.rds'},{label:'ae.rds'}],reads:[]},
    'dm.r':{writes:[],reads:[{label:'ae.rds'}]},
    'lb.r':{writes:[{label:'lb.rds'}],reads:[]},
    'empty.r':{reads:[],writes:[]}};
  const edges=[{producer:'ae.r',consumer:'dm.r',datasets:['ae.rds']}];
  const order=['ae.r','dm.r','lb.r','empty.r'];
  const lay=GR.listLayout(order,edges,null,byName);
  assert.deepStrictEqual(lay.rows[0].writes,['ae.rds','unread.rds']);
  assert.deepStrictEqual(lay.rows[2].writes,['lb.rds']);
  assert.ok(!lay.rows[2].linked.has('lb.rds'));
  assert.ok(lay.rows[0].linked.has('ae.rds'));
  const html=GR.renderList(lay,{byName});
  ['writes ae.rds','reads ae.rds','is-unlinked','no datasets found',
    'No literal dataset paths were detected in this program.'].forEach(text=>assert.ok(html.includes(text),text));
  assert.strictEqual((html.match(/class="dep-arc/g)||[]).length,1);
  assert.ok(html.includes('writes ae.rds</span>'));
  assert.ok(html.includes('writes unread.rds</span>'));
  assert.ok(!html.includes(' +1'));
  const Pdf=require('../../www/js/bs-pdf.js');
  const raw=Buffer.from(GR.buildDepsPdf(Pdf,{study:'Evidence',root:'/study',generated:'today',
    order,edges,programs:order.map(name=>({name})),byName,classOf:{}})).toString('latin1');
  assert.ok(raw.includes('(writes lb.rds)'));
  assert.ok(raw.includes('(no datasets found)'));
});


test('expanded dependency cards keep connectors aligned and PDF retains large evidence lists', () => {
  const Pdf=require('../../www/js/bs-pdf.js');
  const reads=Array.from({length:75},(_,i)=>({label:'IN.D'+i}));
  const writes=Array.from({length:75},(_,i)=>({label:'out'+i+'.rtf'}));
  const byName={large:{reads,writes},next:{reads:[{label:'out0.rtf'}],writes:[]}};
  const edges=[{producer:'large',consumer:'next',datasets:['out0.rtf']}];
  const lay=GR.listLayout(['large','next'],edges,null,byName),html=GR.renderList(lay,{byName});
  assert.strictEqual((html.match(/class="dep-tag(?: |")/g)||[]).length,151);
  assert.ok(!html.includes(' +74'));
  const heights=[...html.matchAll(/style="height:(\d+)px"/g)].map(m=>Number(m[1]));
  assert.ok(heights[0]>heights[1]);
  assert.ok(html.includes('cy="'+heights[0]/2+'"'));
  let cards=0;
  class CheckedDoc extends Pdf.Doc {
    rect(x,y,w,h,options) {
      if(options && options.fill==='#FAF9F7') {cards++;assert.ok(y+h<=this.bottom,'card fits on page');}
      return super.rect(x,y,w,h,options);
    }
  }
  const raw=Buffer.from(GR.buildDepsPdf({Doc:CheckedDoc},{study:'All evidence',root:'/study',generated:'today',
    order:['large','next'],edges,byName,programs:[{name:'large'},{name:'next'}],classOf:{}})).toString('latin1');
  assert.ok(cards>2,'large evidence list spans pages');
  reads.forEach(r=>assert.ok(raw.includes('(reads '+r.label+')'),r.label));
  writes.forEach(w=>assert.ok(raw.includes('(writes '+w.label+')'),w.label));
  assert.ok(raw.includes('(continued)'));
});

test('PDF table uses full program folders and falls back to the study root', () => {
  const Pdf=require('../../www/js/bs-pdf.js');
  const programs=[{name:'ae.r',folder:'/home/u/R/study'},
    {name:'adsl.sas',folder:'/studies/xyz101/pgm/adam'},{name:'dm.r',folder:''}];
  const raw=Buffer.from(GR.buildDepsPdf(Pdf,{study:'Folders',root:'/long',generated:'today',
    programs,order:programs.map(p=>p.name),edges:[],classOf:{}})).toString('latin1');
  const table=raw.match(/stream\n([\s\S]*?)\nendstream/)[1];
  ['(/home/u/R/study)','(/studies/xyz101/pgm/adam)','(/long)'].forEach(text=>assert.ok(table.includes(text),text));
  assert.strictEqual((table.match(/\(\/long\)/g)||[]).length,2,'root appears in facts and the fallback table cell');
});
test('dependency cards and PDF list reads before writes', () => {
  const Pdf=require('../../www/js/bs-pdf.js');
  const byName={
    'dm.r':{reads:[{label:'package.rds',key:'FILE.package'}],writes:[{label:'DM.rds',key:'FILE.dm'}]},
    'ae.r':{reads:[{label:'DM.rds',key:'FILE.dm'},{label:'SUPPAE.rds',key:'FILE.suppae'}],writes:[{label:'AE.rds',key:'FILE.ae'}]},
    'write.r':{reads:[],writes:[{label:'only.rds',key:'FILE.only'}]},
    'read.r':{reads:[{label:'input.rds',key:'FILE.input'}],writes:[]},
    'none.r':{reads:[],writes:[]}};
  const order=['dm.r','ae.r','write.r','read.r','none.r'];
  const edges=[{producer:'dm.r',consumer:'ae.r',datasets:['DM.rds']}];
  const html=GR.renderList(GR.listLayout(order,edges,null,byName),{byName});
  const raw=Buffer.from(GR.buildDepsPdf(Pdf,{study:'Directions',root:'/study',generated:'today',
    order,edges,programs:order.map(name=>({name})),byName,classOf:{}})).toString('latin1');
  ['reads package.rds','writes DM.rds','reads DM.rds','writes AE.rds'].forEach(text=>
    assert.ok(raw.includes('('+text+')'),text));
  assert.ok(raw.includes('(reads SUPPAE.rds)'));
  assert.ok(html.includes('reads SUPPAE.rds</span>'));
  assert.ok(!raw.includes(' +1'));
  console.log('PDF rows retain every read and write separately');
  const tags=[...raw.matchAll(/1 0 0 1 ([\d.]+) ([\d.]+) Tm \((reads [^)]*|writes [^)]*|no datasets found)\) Tj/g)]
    .map(m=>({x:Number(m[1]),y:Number(m[2]),text:m[3]}));
  const mid=326,end=563,M=s=>new Pdf.Doc().measure(s,6);
  const failures=[];
  for(const [name,read,write] of [['dm.r','reads package.rds','writes DM.rds'],['ae.r','reads DM.rds','writes AE.rds']]) {
    const card=html.split('data-name="'+name+'"')[1].split('</div>')[0];
    assert.ok(card.includes(read) && card.includes(write),name+' has both HTML tags');
    if(card.indexOf(read)>=card.indexOf(write))failures.push(name+' HTML reads before writes');
    const r=tags.find(t=>t.text===read),w=tags.find(t=>t.text===write);
    assert.ok(r && w,name+' has both PDF text operations');
    assert.ok(r.y>w.y,name+' PDF reads appear above writes');
    assert.strictEqual(r.x,mid+9,name+' PDF reads start mid-card after the icon');
    assert.strictEqual(w.x,mid+9,name+' PDF writes are on their own line');
  }
  const loneRead=tags.find(t=>t.text==='reads input.rds'),loneWrite=tags.find(t=>t.text==='writes only.rds');
  assert.ok(loneRead && loneWrite);
  const none=tags.find(t=>t.text==='no datasets found');
  assert.ok(none);
  [loneRead,loneWrite].forEach(tag=>assert.strictEqual(tag.x,mid+9,'single-tag rows start mid-card after the icon'));
  assert.strictEqual(none.x,mid,'no datasets found has no icon');
  tags.filter(t=>t.text.startsWith('writes ')).forEach(tag=>assert.ok(tag.x+M(tag.text)<=end,'writes stay inside the card'));
  assert.ok(tags.every(tag=>tag.x!==89),'no dataset tag starts at the old left column');
  assert.deepStrictEqual(failures,[]);
});
console.log(passed + ' passed');

(async function historyScopeLoading() {
  const fs=require('fs'),vm=require('vm');
  const source=fs.readFileSync('www/js/bs-app.js','utf8');
  let identify, renders=0;
  const calls=[],pending=[];
  const S={root:'/study',tab:'history',runs:[],historyScope:'mine',historySel:'r-other',
    historyRecord:{runId:'r-other'},historyIdentityReady:new Promise(resolve=>identify=resolve)};
  const env={S,q:encodeURIComponent,Promise,
    api:(method,url)=>{calls.push(url);return new Promise(resolve=>pending.push(resolve));},
    updateRunState:()=>{},renderLastRunCard:()=>{},renderHistory:()=>renders++,searchHistory:()=>{}};
  vm.createContext(env);
  vm.runInContext(source.slice(source.indexOf('  function loadRuns('),source.indexOf('  var historyResizeObserver')),env);
  const mine=env.loadRuns();
  await Promise.resolve();
  assert.strictEqual(calls.length,0,'wait for server identity before fetching history');
  S.me={id:'a+b'};identify();await Promise.resolve();
  assert.ok(calls[0].endsWith('&user=a%2Bb'));
  S.historyScope='all';
  const all=env.loadRuns();await Promise.resolve();
  assert.ok(!calls[1].includes('&user='));
  pending[1]({runs:[{runId:'r-all'}]});await all;
  assert.strictEqual(S.historySel,null);
  assert.strictEqual(S.historyRecord,null);
  pending[0]({runs:[{runId:'r-mine'}]});await mine;
  assert.strictEqual(S.runs[0].runId,'r-all','stale scope response cannot overwrite current list');
  assert.strictEqual(renders,1);
  S.historySel='r-all';
  const refresh=env.loadRuns();await Promise.resolve();pending[2]({runs:[{runId:'r-all'}]});await refresh;
  assert.strictEqual(S.historySel,'r-all','keep selection when still in the scoped list');

  const begin=source.indexOf("    S.historyIdentityReady = api('GET', '/api/whoami')");
  const end=source.indexOf('    var versionReady = ',begin);
  const initIdentity=source.slice(begin,end);
  let updates=0;
  env.updateHistoryScope=()=>updates++;
  env.api=()=>Promise.reject(new Error('offline'));
  vm.runInContext(initIdentity,env);await S.historyIdentityReady;
  assert.strictEqual(S.historyScope,'all');assert.strictEqual(S.me,null);
  assert.strictEqual(updates,1);
  env.api=()=>Promise.resolve({id:'jdoe'});S.historyScope='mine';
  vm.runInContext(initIdentity,env);await S.historyIdentityReady;
  assert.strictEqual(S.me.id,'jdoe');assert.strictEqual(S.historyScope,'mine');
  const items=['mine','all'].map(scope=>({scope, getAttribute:()=>scope,
    setAttribute(key,value){this[key]=value;},
    querySelector:selector=>selector==='.menu-label'?{textContent:scope==='mine'?'Current User':'All Users'}:{innerHTML:scope}}));
  const elements={historyScopeMenu:{querySelector:selector=>items.find(item=>selector.includes('"'+item.scope+'"')),
    querySelectorAll:()=>items},historyScopeLabel:{},btnHistoryScope:{querySelector:()=>elements.icon},icon:{}};
  env.$=id=>elements[id];
  vm.runInContext(source.slice(source.indexOf('  function updateHistoryScope('),source.indexOf('  function loadRuns(')),env);
  S.me=null;S.historyScope='all';env.updateHistoryScope();
  assert.strictEqual(items[0].disabled,true);
  assert.strictEqual(items[0].title,"Couldn't identify the current user");
  assert.strictEqual(items[1]['aria-checked'],'true');
  assert.strictEqual(elements.historyScopeLabel.textContent,'All Users');
  S.me={id:'jdoe'};S.historyScope='mine';env.updateHistoryScope();
  assert.strictEqual(items[0].disabled,false);
  assert.strictEqual(items[0]['aria-checked'],'true');
  assert.strictEqual(elements.icon.innerHTML,'mine');
  console.log('ok - History scope waits for identity, filters requests, guards stale replies and falls back safely');
})().catch(err=>{console.error(err);process.exitCode=1;});
