/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const U=require('../../www/js/bs-util.js');
let passed=0;
function test(name,fn){fn();passed++;console.log('ok - '+name);}
test('file kinds distinguish datasets and supported file types',()=>{
  [['ADAM.ADSL','dataset'],['adsl.sas7bdat','dataset'],['ADSL.RDS','rds'],['lab.xlsx','xlsx'],['ae.csv','csv'],['t-9-10-02-51.rtf','rtf'],['cfg.json','file'],['df.pkl','file'],['RDATA.rdata','rds'],['data.XPT','dataset'],['rows.TSV','csv'],['report.pdf','file']].forEach(([label,kind])=>assert.strictEqual(U.fileKind(label),kind,label));
});
test('icons are distinct decorative inline SVGs with a safe fallback',()=>{
  const kinds=['dataset','rds','xlsx','csv','rtf','file'];
  const markup=kinds.map(kind=>U.fileIconHtml(kind));assert.strictEqual(new Set(markup).size,kinds.length);
  markup.forEach((html,i)=>{
    assert.ok(html.includes('bs-ficon-'+kinds[i]));
    ['viewBox="0 0 16 16"','aria-hidden="true"','focusable="false"','stroke="currentColor"'].forEach(text=>assert.ok(html.includes(text)));
  });
  assert.strictEqual(U.fileIconHtml('<bad>'),U.fileIconHtml('file'));
});
console.log(passed+' passed');
