/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');global.window={};
const C=require('../../www/js/bs-charts.js');
const payload=require('../fixtures/log_payload_mixed.json');
const sum=C.summarizeLogs([{name:'a',payload},{name:'x',payload:{found:false}}]);
assert.deepStrictEqual(sum.totals,{errors:2,warnings:1,notes:5});assert.deepStrictEqual(sum.missing,['x']);
const records=[{id:'new',programs:[{name:'a',status:'Error',issues:{errors:3,warnings:0,notes:7}}]},{id:'skip',programs:[]},{id:'old',programs:[{name:'a',status:'Ran',issues:{errors:1,warnings:2,notes:3}}]}];
const points=C.trendPoints(records,['a']);assert.deepStrictEqual(points.map(p=>p.runId),['old','new']);
assert.strictEqual(C.direction(points,'errors'),'up');assert.strictEqual(C.direction(points,'warnings'),'down');assert.strictEqual(C.direction([points[0]],'errors'),null);assert.strictEqual(C.direction([points[0],points[0]],'errors'),'flat');
const d=C.donutConfig(sum.totals);assert.strictEqual(d.type,'doughnut');assert.strictEqual(d.options.cutout,'62%');assert.deepStrictEqual(d.data.datasets[0].backgroundColor,Object.values(C.COLORS));assert.deepStrictEqual(C.donutConfig({}).data.labels,['No issues']);
const b=C.stackedBarConfig(sum.rows);assert.strictEqual(b.data.datasets.length,3);assert.ok(b.options.scales.x.stacked&&b.options.scales.y.stacked);assert.ok(b.data.datasets.every(d=>d.stack));
assert.deepStrictEqual(points.map(p=>p.notes),[3,7]);
const oldPoint=C.trendPoints([{id:'legacy',programs:[{name:'a',status:'Ran',issues:{errors:0}}]}],['a'])[0];
assert.strictEqual(oldPoint.notes,null);assert.strictEqual(C.direction([oldPoint,points[1]],'notes'),null);
assert.strictEqual(C.direction([{notes:NaN},{notes:7}],'notes'),null);
assert.strictEqual(C.direction([{notes:3},{notes:Infinity}],'notes'),null);
assert.strictEqual(C.COLORS.notes,'#1f4e9c');
assert.deepStrictEqual(C.trendConfig(points).data.datasets.map(d=>d.label),['Errors','Warnings','Notes']);
assert.strictEqual(C.trendConfig(points).data.datasets[2].borderColor,'#1f4e9c');
assert.strictEqual(C.trendConfig(points).data.datasets.length,3);assert.strictEqual(C.trendConfig(points).type,'bar');assert.strictEqual(C.mount({},d),null);
assert.strictEqual(C.colorOf('notes'),'#1f4e9c');
assert.strictEqual(d.data.datasets[0].backgroundColor[2],'#1f4e9c');
const theme=require('fs').readFileSync('www/css/theme.css','utf8');
assert.ok(/:root\[data-theme="dark"\]\s*\{[^}]*--chart-notes:\s*#6b9be0/.test(theme));
const mixedPoints=C.trendPoints([
  {id:'new',programs:[{name:'a',status:'Ran',issues:{errors:0,warnings:1,notes:2}}]},
  {id:'old',programs:[{name:'a',status:'Ran',issues:{errors:0,warnings:1}}]}
],['a']);
assert.deepStrictEqual(mixedPoints.map(p=>p.notes),[null,2]);
const trend=C.trendConfig(mixedPoints);
assert.deepStrictEqual(trend.data.datasets.map(d=>d.label),['Errors','Warnings','Notes']);
assert.deepStrictEqual(trend.data.datasets.map(d=>d.borderColor),[C.COLORS.errors,C.COLORS.warnings,C.COLORS.notes]);
assert.deepStrictEqual(trend.data.datasets.map(d=>d.backgroundColor),[C.COLORS.errors,C.COLORS.warnings,C.COLORS.notes]);
assert.deepStrictEqual(trend.data.datasets.map(d=>d.pointStyle),['circle','triangle','rectRot']);
assert.deepStrictEqual(trend.data.datasets[2].data,[null,2]);
// Two errors beside 116 notes: errors and warnings keep a scale of their own, and every count is written out.
const uneven=C.trendConfig([{runId:'a',startedAt:'2026-12-29T14:13:48-08:00',errors:2,warnings:1,notes:116},{runId:'b',errors:2,warnings:1,notes:116}]);
assert.deepStrictEqual(uneven.data.datasets.map(d=>d.yAxisID),['y','y','notes']);
assert.deepStrictEqual(uneven.data.datasets.map(d=>d.type||uneven.type),['bar','bar','line']);
assert.strictEqual(uneven.options.scales.notes.position,'right');
assert.deepStrictEqual(uneven.data.labels,['Dec 29 14:13','b']);
const drawn=[];
uneven.plugins[0].afterDatasetsDraw({ctx:{save(){},restore(){},fillText(t){drawn.push(t);}},data:uneven.data,isDatasetVisible:()=>true,getDatasetMeta:()=>({data:[{x:0,y:0},{x:1,y:0}]})});
assert.deepStrictEqual(drawn,['2','2','1','1','116','116']);
assert.strictEqual(trend.data.datasets[2].spanGaps,false);
assert.strictEqual(trend.options.plugins.legend.display,true);
assert.strictEqual(trend.options.plugins.legend.position,'bottom');
assert.strictEqual(trend.options.plugins.legend.labels.usePointStyle,true);
assert.strictEqual(trend.options.interaction.mode,'index');
assert.strictEqual(trend.options.interaction.intersect,false);
assert.strictEqual(b.options.plugins.legend.display,false);
assert.strictEqual(d.options.plugins.legend.display,false);
global.window.document={documentElement:{}};
global.window.getComputedStyle=()=>({getPropertyValue:name=>name==='--chart-notes'?' #6b9be0 ':''});
assert.strictEqual(C.colorOf('notes'),'#6b9be0');
assert.strictEqual(C.donutConfig(sum.totals).data.datasets[0].backgroundColor[2],'#6b9be0');
assert.strictEqual(C.stackedBarConfig(sum.rows).data.datasets[2].backgroundColor,'#6b9be0');
assert.strictEqual(C.trendConfig(mixedPoints).data.datasets[2].borderColor,'#6b9be0');
assert.strictEqual(C.colorOf('errors'),'#d9534f');assert.strictEqual(C.colorOf('warnings'),'#f0ad4e');
delete global.window.document;delete global.window.getComputedStyle;
console.log('ok - chart summaries, trends, configs and missing-library fallback');
