/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
'use strict';
const assert = require('assert'), fs = require('fs'), os = require('os'), path = require('path'), zlib = require('zlib');
const X = require('../../www/js/bs-xlsx.js');
// Node <22 has no zlib.crc32; use an independent bit-at-a-time check there.
const crc = zlib.crc32 || function (data) {
  let c = 0xffffffff;
  for (const b of data) { c ^= b; for (let i=0;i<8;i++) c = (c & 1) ? (c >>> 1) ^ 0xedb88320 : c >>> 1; }
  return (c ^ 0xffffffff) >>> 0;
};
const specs = [{name:"Counts & 'data' set",columns:[{header:'Program',width:28},{header:'Notes',width:12},{header:'Empty',width:10}],
  rows:[['a<b\f&c',3,null],['Unicode café 漢字',2,null]],charts:
    ['doughnut','barStacked','line'].map((type,i)=>({type,title:'Chart <'+i+'> & "title"',cat:{col:0,from:1,to:2},
      series:[{name:'Notes',col:1,color:'#1f4e9c'}],at:{col:4,row:i*15,cols:8,rows:14}}))},
  {name:'Run/trend:[1]',columns:[{header:'Run',width:20}],rows:[['old'],['new']]}];
const bytes = X.workbook(specs), buffer = Buffer.from(bytes);
assert.ok(bytes instanceof Uint8Array);assert.strictEqual(buffer.subarray(0,4).toString('hex'),'504b0304');
assert.deepStrictEqual(X.workbook(specs),bytes,'deterministic output');
assert.strictEqual(X.crc32(Buffer.from('123456789')),0xcbf43926);
const end = buffer.length-22;
assert.strictEqual(buffer.readUInt32LE(end),0x06054b50);
const entries = {}, count = buffer.readUInt16LE(end+10);
let offset = buffer.readUInt32LE(end+16);
for (let i=0;i<count;i++) {
  assert.strictEqual(buffer.readUInt32LE(offset),0x02014b50);
  assert.strictEqual(buffer.readUInt16LE(offset+8),0x0800);
  assert.strictEqual(buffer.readUInt16LE(offset+10),0);
  const size=buffer.readUInt32LE(offset+24),n=buffer.readUInt16LE(offset+28),extra=buffer.readUInt16LE(offset+30),comment=buffer.readUInt16LE(offset+32);
  const name=buffer.subarray(offset+46,offset+46+n).toString('utf8'),local=buffer.readUInt32LE(offset+42);
  assert.strictEqual(buffer.readUInt32LE(local),0x04034b50);
  assert.strictEqual(buffer.readUInt16LE(local+10),0);assert.strictEqual(buffer.readUInt16LE(local+12),33);
  const start=local+30+buffer.readUInt16LE(local+26)+buffer.readUInt16LE(local+28),data=buffer.subarray(start,start+size);
  assert.strictEqual(buffer.readUInt32LE(offset+16),crc(data),'CRC '+name);
  assert.strictEqual(buffer.readUInt32LE(local+14),crc(data),'local CRC '+name);
  entries[name]=data.toString('utf8');offset+=46+n+extra+comment;
}
['xl/workbook.xml','xl/worksheets/sheet1.xml','xl/charts/chart1.xml','xl/charts/chart2.xml','xl/charts/chart3.xml','xl/drawings/drawing1.xml'].forEach(n=>assert.ok(entries[n],n));
const sheet=entries['xl/worksheets/sheet1.xml'];
assert.ok(sheet.includes('a&lt;b&amp;c'));assert.ok(!sheet.includes('\f'));
assert.ok(/<c r="B2"[^>]*><v>3<\/v><\/c>/.test(sheet));
assert.ok(!sheet.match(/<c r="B2"[^>]*>/)[0].includes('t='));
assert.ok(sheet.includes('state="frozen"'));assert.ok(sheet.includes('s="1"'));
assert.ok(entries['xl/workbook.xml'].includes('name="Run trend 1"'));
assert.ok(entries['xl/charts/chart1.xml'].includes('<c:doughnutChart>'));
assert.ok(entries['xl/charts/chart2.xml'].includes('<c:grouping val="stacked"/>'));
assert.ok(entries['xl/charts/chart3.xml'].includes('<c:lineChart>'));
assert.ok(entries['xl/charts/chart1.xml'].includes('$A$2:$A$3'));
assert.ok(entries['xl/charts/chart1.xml'].includes('&apos;Counts &amp; &apos;&apos;data&apos;&apos; set&apos;!$A$2:$A$3'));
assert.ok(entries['xl/charts/chart1.xml'].includes('<c:numCache>'));
assert.ok(entries['xl/charts/chart1.xml'].includes('<c:pt idx="0"><c:v>3</c:v></c:pt>'));
assert.strictEqual(X.cellRef(0,0),'A1');assert.strictEqual(X.cellRef(26,9),'AA10');
assert.strictEqual(X.fileStamp(new Date(2026,9,27,21,25)),'2026-10-27_2125');
assert.ok(X.sheetName('x'.repeat(50)).length<=31);
assert.strictEqual(X.sheetName('Report',['report']),'Report (2)');
assert.strictEqual(X.sheetName('[]:*?/\\'),'Sheet');
assert.throws(()=>X.cellRef(-1,0),/column/);
assert.throws(()=>X.cellRef(16384,0),/column/);
assert.throws(()=>X.workbook([]),/at least one sheet/);
const edge=X.workbook([{name:'Same',columns:[{header:'Long'}],rows:[['x'.repeat(33000)+'\x00']]},
  {name:'same',columns:[],rows:[]},{name:'\'quoted\'',columns:[],rows:[]}]);
const edgeText=Buffer.from(edge).toString('utf8');
assert.ok(edgeText.includes('name="same (2)"'));assert.ok(edgeText.includes('name="quoted"'));
assert.ok(edgeText.includes('x'.repeat(32767)));assert.ok(!edgeText.includes('x'.repeat(32768)));
const html=fs.readFileSync('www/index.html','utf8');
assert.ok(html.indexOf('src="js/bs-xlsx.js"')>html.indexOf('src="js/bs-pdf.js"'));
const filterSpecs = [
  {name:'Run trend',columns:['Run','Errors','Notes'].map(header=>({header})),
    rows:[['one',0,1],['two',1,2],['three',0,3],['four',2,4]],
    charts:[{type:'line',title:'Trend',cat:{col:0,from:1,to:4},series:[{name:'Notes',col:2,color:'#1f4e9c'}],at:{col:4,row:1,cols:8,rows:14}}]},
  {name:'Facts',filter:false,columns:[{header:'Fact'}],rows:[['Value']]},
  {name:"Run's detail",headerRow:11,columns:['#','Program','Status'].map(header=>({header})),
    rows:Array.from({length:11},()=>[]).concat([[1,'a.sas','Ran'],[2,'b.sas','Skipped']])},
  {name:'Empty',columns:[{header:'Program'}],rows:[]},
  {name:'No columns',columns:[],rows:[]}
];
function zipEntries(bytes) {
  const b=Buffer.from(bytes),out={};
  let off=b.readUInt32LE(b.length-6);
  while(b.readUInt32LE(off)===0x02014b50) {
    const n=b.readUInt16LE(off+28),e=b.readUInt16LE(off+30),c=b.readUInt16LE(off+32);
    const name=b.subarray(off+46,off+46+n).toString('utf8'),local=b.readUInt32LE(off+42);
    const start=local+30+b.readUInt16LE(local+26)+b.readUInt16LE(local+28);
    out[name]=b.subarray(start,start+b.readUInt32LE(off+24)).toString('utf8');
    off+=46+n+e+c;
  }
  return out;
}
const filterBytes=X.workbook(filterSpecs),filtered=zipEntries(filterBytes);
const trend=filtered['xl/worksheets/sheet1.xml'],book=filtered['xl/workbook.xml'];
assert.ok(trend.includes('<autoFilter ref="A1:C5"/>'));
assert.ok(trend.indexOf('<autoFilter')>trend.indexOf('</sheetData>'));
assert.ok(trend.indexOf('<autoFilter')<trend.indexOf('<drawing'));
assert.ok(book.includes('<definedNames>'));
assert.ok(book.indexOf('<definedNames>')>book.indexOf('</sheets>'));
assert.ok(book.includes('<definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">&apos;Run trend&apos;!$A$1:$C$5</definedName>'));
assert.ok(!filtered['xl/worksheets/sheet2.xml'].includes('<autoFilter'));
assert.ok(!book.includes('localSheetId="1"'));
assert.ok(filtered['xl/worksheets/sheet3.xml'].includes('<autoFilter ref="A12:C14"/>'));
assert.ok(book.includes('&apos;Run&apos;&apos;s detail&apos;!$A$12:$C$14'));
assert.ok(filtered['xl/worksheets/sheet4.xml'].includes('<autoFilter ref="A1:A1"/>'));
assert.ok(!filtered['xl/worksheets/sheet5.xml'].includes('<autoFilter'));
assert.ok(!book.includes('localSheetId="4"'));
assert.ok(!zipEntries(X.workbook([filterSpecs[1]]))['xl/workbook.xml'].includes('<definedNames>'));
fs.writeFileSync(path.join(os.tmpdir(),'bs-test.xlsx'),filterBytes);
console.log('ok test_xlsx: AutoFilter ranges, XML order, quoted defined names and fact-sheet exclusions');
console.log('ok test_xlsx: stored ZIP, CRCs, Unicode cells, frozen headers and three native chart types ('+count+' parts)');
