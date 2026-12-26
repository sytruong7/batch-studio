/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
const assert = require('assert');
const P = require('../../www/js/bs-pdf.js');
assert.ok(typeof new P.Doc().measure==='function');
assert.ok(new P.Doc().measure('ab',10)>0);
function sample(compress) {
  const doc = new P.Doc({title:'Sample (PDF)',author:'Study analyst',compress});
  doc.header(function(n,N){ this.text('SWIFT · History Report', {size:9}); });
  doc.footer(function(n,N){ this.text('Page '+n+' of '+N, {size:9}); });
  doc.heading('Sample PDF',1).facts([['Source','/delivery/Study123']]);
  doc.table([{title:'File',width:300},{title:'Result',width:215}],Array.from({length:90},(_,i)=>['file-'+i+'.csv','Verified']));
  return doc.toBytes();
}
const bytes=sample(false),raw=Buffer.from(bytes).toString('latin1');
assert.ok(bytes instanceof Uint8Array);assert.ok(raw.startsWith('%PDF-1.4'));assert.ok(raw.trimEnd().endsWith('%%EOF'));
const xref=/xref\n0 (\d+)\n([\s\S]*?)trailer/.exec(raw);assert.ok(xref);
const lines=xref[2].trim().split('\n');for(let n=1;n<Number(xref[1]);n++){const at=Number(lines[n].slice(0,10));assert.ok(raw.slice(at).startsWith(n+' 0 obj'), 'xref '+n);}
const streams=[...raw.matchAll(/stream\n([\s\S]*?)\nendstream/g)].map(m=>m[1]);
assert.ok(streams.length>=3);assert.ok(streams.every(s=>s.includes('(File)')));assert.ok(raw.includes('(Page 2 of 3)'));
assert.throws(() => new P.Doc({compress:true}), /fflate/);
const drawing = new P.Doc({size:'letter'});
drawing.rect(10,20,30,40,{stroke:'#000000',fill:'#ffffff'});
drawing.polyline([[10,20],[30,40]],{color:'#000000'});
drawing.dot(30,40,2,'#000000'); drawing.arrowHead(30,40,'right','#000000');
const drawingRaw=Buffer.from(drawing.toBytes()).toString('latin1');
assert.ok(drawingRaw.includes(' re')); assert.ok(drawingRaw.includes(' l S'));
assert.ok(drawingRaw.includes('/MediaBox [0 0 612 792]'));
const curves=new P.Doc({compress:false});curves.path([['M',0,0],['C',1,1,2,2,3,3],['L',4,4],['Z']],{color:'#000000'});
const curvesRaw=Buffer.from(curves.toBytes()).toString('latin1');[' c ',' l ','h',' S'].forEach(op=>assert.ok(curvesRaw.includes(op),op));
assert.ok(Buffer.from(new P.Doc({size:'a4'}).toBytes()).toString('latin1').includes('/MediaBox [0 0 595 842]'));
const odd=new P.Doc({compress:false}).text('café € … 漢字 (quote) \\ path').toBytes();const oddRaw=Buffer.from(odd).toString('latin1');assert.ok(oddRaw.includes('caf\xe9 \x80 \x85 ?? \\(quote\\) \\\\ path'));
console.log('ok test_pdf: xref, repeated headers/footers, WinAnsi, drawing and page sizes');
