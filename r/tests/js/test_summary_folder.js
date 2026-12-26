/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert=require('assert');
const fs=require('fs');
const path=require('path');
const vm=require('vm');
const U=require('../../www/js/bs-util.js');
const source=fs.readFileSync(path.join(__dirname,'../../www/js/bs-app.js'),'utf8');
const render=source.slice(source.indexOf('  function renderCards('),source.indexOf('  function loadIssues('));
let passed=0;
function check(name,programPath,relative,root,expected) {
  const elements={};
  const p={name:'mh.py',path:programPath,folder:relative,class:'other',classSource:'default',warnings:[],log:{state:'current'},reads:[],writes:[]};
  const env={S:{focus:p.name,byName:{[p.name]:p},root,plan:{waveOf:{},edges:[],externalInputs:{}}},
    $:id=>elements[id]||(elements[id]={textContent:'',className:'',innerHTML:''}),U,
    RL:{directProducers:()=>[]},loadIssues:()=>{},renderLastRunCard:()=>{}};
  vm.createContext(env);vm.runInContext(render,env);env.renderCards();
  const html=elements.summaryLines.innerHTML;
  assert.ok(html.includes('<dt>folder</dt><dd class="mono"><span title="'+U.esc(expected)+'">'+U.esc(expected)+'</span>'),html);
  assert.ok(!html.includes('<b>'));
  assert.strictEqual(p.folder,relative,'rendering preserves the relative folder in the payload');
  passed++;console.log('ok - '+name);
}
check('program in the study root shows its full folder','/home/analyst/R/study/mh.py','.','/home/analyst/R/study','/home/analyst/R/study');
check('Windows program shows its full folder','C:\\study\\pgm\\adsl.py','pgm','C:\\study','C:\\study\\pgm');
check('a bare filename falls back to the study root','mh.py','.','/study','/study');
check('folder text and tooltip escape markup','/s/<b>/x.py','.','/s','/s/<b>');
check('nested program shows the full folder','/study/pgm/adam/adsl.py','pgm/adam','/study','/study/pgm/adam');
check('relative folder is a fallback without a study root','mh.py','pgm','','pgm');
check('missing folder information shows a dash','mh.py','','','—');
console.log(passed+' passed');
