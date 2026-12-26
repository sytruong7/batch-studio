/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* PDF codec for Batch Studio: offline text and tables without a build step or PDF library.
 * Standard Helvetica uses WinAnsi; unsupported characters become question marks.
 * Only stream compression needs fflate, which is not bundled (compress is off). Coordinates and
 * column widths are points on Letter or A4 portrait. Body layout reserves header/footer.
 */
(function (global) {
  'use strict';
  var MARGIN = 40, TOP = 64;
  var ANSI = {8364:128,8218:130,402:131,8222:132,8230:133,8224:134,8225:135,710:136,8240:137,352:138,8249:139,338:140,381:142,8216:145,8217:146,8220:147,8221:148,8226:149,8211:150,8212:151,732:152,8482:153,353:154,8250:155,339:156,382:158,376:159};
  function ansi(value) {
    return Array.from(String(value == null ? '' : value)).map(function (c) {
      var n = c.codePointAt(0); return String.fromCharCode(ANSI[n] || (n >= 32 && n <= 255 ? n : 63));
    }).join('');
  }
  function literal(value) { return '(' + ansi(value).replace(/([\\()])/g, '\\$1') + ')'; }
  function bytes(s) { var out = new Uint8Array(s.length); for (var i=0;i<s.length;i++) out[i]=s.charCodeAt(i); return out; }
  function binary(a) { var s=''; for(var i=0;i<a.length;i++) s+=String.fromCharCode(a[i]); return s; }
  function number(n) { return Number(n).toFixed(2); }
  function rgb(color) {
    var m=/^#([0-9a-f]{6})$/i.exec(color || '#222222'); if (!m) throw new Error('PDF color must be #RRGGBB.');
    return [0,2,4].map(function(i){return number(parseInt(m[1].slice(i,i+2),16)/255);}).join(' ');
  }
  // Conservative Helvetica advances keep text inside cells without a canvas.
  function measure(s,size) {
    return Array.from(ansi(s)).reduce(function(sum,c){
      var w = /[ilI.,'!:;|]/.test(c) ? 278 : /[frt()]/.test(c) ? 389 : /[mwMW@%]/.test(c) ? 944 : /[A-Z]/.test(c) ? 722 : 600;
      return sum+w*size/1000;
    },0);
  }
  function wrap(value,width,size) {
    var lines=[];
    String(value == null ? '' : value).split(/\r?\n/).forEach(function(paragraph){
      var line='';paragraph.split(/\s+/).filter(Boolean).forEach(function(word){
        if (line && measure(line+' '+word,size)>width) {lines.push(line);line='';}
        while(measure(word,size)>width && word.length>1) {
          var end=1;while(end<word.length && measure(word.slice(0,end+1),size)<=width)end++;
          if(line){lines.push(line);line='';}lines.push(word.slice(0,end));word=word.slice(end);
        }
        line+=(line?' ':'')+word;
      });lines.push(line);
    });return lines;
  }
  function Doc(options) {
    this.options=options || {};
    if(this.options.compress && !global.fflate)throw new Error('fflate is required for PDF compression.');
    if(this.options.size && !/^(letter|a4)$/.test(this.options.size))throw new Error('PDF size must be letter or a4.');
    this.width=this.options.size==='a4'?595:612;this.height=this.options.size==='a4'?842:792;this.bottom=this.height-60;
    this.created=new Date();this.pages=[[]];this.page=this.pages[0];this.y=TOP;
    this.headerFn=null;this.footerFn=null;this.decorating=false;
  }
  Doc.prototype.header=function(fn){this.headerFn=fn;return this;};
  Doc.prototype.footer=function(fn){this.footerFn=fn;return this;};
  Doc.prototype.pageBreak=function(){if(!this.decorating){this.page=[];this.pages.push(this.page);this.y=TOP;}return this;};
  Doc.prototype.ensure=function(height){if(!this.decorating && this.y+height>this.bottom)this.pageBreak();};
  Doc.prototype.drawText=function(str,x,y,size,bold,color){
    this.page.push('BT /'+(bold?'F2':'F1')+' '+number(size)+' Tf '+rgb(color)+' rg 1 0 0 1 '+number(x)+' '+number(this.height-y)+' Tm '+literal(str)+' Tj ET');
  };
  Doc.prototype.line=function(y){this.page.push('0.80 G 0.5 w '+MARGIN+' '+number(this.height-y)+' m '+(this.width-MARGIN)+' '+number(this.height-y)+' l S');};
  Doc.prototype.text=function(str,options){
    var o=options || {},size=o.size || 10,leading=size*1.4,self=this;
    wrap(str,this.width-2*MARGIN,size).forEach(function(line){self.ensure(leading);self.drawText(line,MARGIN,self.y+size,size,o.bold,o.color);self.y+=leading;});return this;
  };
  Doc.prototype.heading=function(str,level){this.ensure(60);this.space(level===1?12:8);return this.text(str,{size:level===1?20:level===2?14:11,bold:true}).space(6);};
  Doc.prototype.rule=function(){this.ensure(8);this.line(this.y+3);this.y+=8;return this;};
  Doc.prototype.space=function(pt){this.ensure(pt);this.y+=pt;return this;};
  Doc.prototype.facts=function(rows){
    var self=this;rows.forEach(function(row){
      var left=wrap(row[0],142,9),right=wrap(row[1],self.width-2*MARGIN-150,9),n=Math.max(left.length,right.length);
      for(var i=0;i<n;i++){self.ensure(13);if(left[i])self.drawText(left[i],MARGIN,self.y+9,9,true);if(right[i])self.drawText(right[i],MARGIN+150,self.y+9,9);self.y+=13;}
    });return this.space(8);
  };
  Doc.prototype.table=function(columns,rows){
    if(!columns.length)return this;
    var self=this,available=this.width-2*MARGIN,total=columns.reduce(function(n,c){return n+(c.width || available/columns.length);},0);
    var widths=columns.map(function(c){return (c.width || available/columns.length)*available/total;});
    function cells(values,head){return columns.map(function(c,i){var lines=wrap(values[i],Math.max(8,widths[i]-10),head?8:8);if(lines.length>6){lines=lines.slice(0,6);var last=lines[5];while(last && measure(last+'…',8)>widths[i]-10)last=last.slice(0,-1);lines[5]=last+'…';}return lines;});}
    function height(data){return Math.max.apply(null,data.map(function(c){return c.length;}))*11+5;}
    function draw(data,head){
      var h=height(data),x=MARGIN;
      if(head)self.page.push('0.94 g '+MARGIN+' '+number(self.height-self.y-h)+' '+available+' '+number(h)+' re f');
      data.forEach(function(lines,i){lines.forEach(function(text,j){var at=x+5,align=columns[i].align;if(align==='right')at=x+widths[i]-5-measure(text,8);else if(align==='center')at=x+(widths[i]-measure(text,8))/2;self.drawText(text,at,self.y+12+j*11,8,head);});x+=widths[i];});
      self.y+=h;self.line(self.y);
    }
    var head=cells(columns.map(function(c){return c.title;}),true),hh=height(head);
    this.ensure(hh+19);draw(head,true);
    rows.forEach(function(row){var data=cells(row,false),h=height(data);if(self.y+h>self.bottom){self.pageBreak();draw(head,true);}draw(data,false);});return this.space(8);
  };
  Doc.prototype.toBytes=function(){
    var self=this,count=this.pages.length,objects=[];
    function add(s){objects.push(s);return objects.length;}
    var catalog=add(''),tree=add(''),regular=add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>'),bold=add('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>');
    var ids=this.pages.map(function(commands,index){
      var savedPage=self.page,savedY=self.y;self.page=commands.slice();self.decorating=true;
      try{if(self.headerFn){self.y=24;self.headerFn.call(self,index+1,count);}if(self.footerFn){self.y=self.height-36;self.footerFn.call(self,index+1,count);}}
      finally{self.decorating=false;}
      var content=self.page.join('\n')+'\n';self.page=savedPage;self.y=savedY;
      var compressed=!!self.options.compress;
      if(compressed){if(!global.fflate)throw new Error('fflate is required for PDF compression.');content=binary(global.fflate.zlibSync(bytes(content)));}
      var stream=add('<< /Length '+content.length+(compressed?' /Filter /FlateDecode':'')+' >>\nstream\n'+content+'\nendstream');
      return add('<< /Type /Page /Parent '+tree+' 0 R /MediaBox [0 0 '+self.width+' '+self.height+'] /Resources << /Font << /F1 '+regular+' 0 R /F2 '+bold+' 0 R >> >> /Contents '+stream+' 0 R >>');
    });
    objects[catalog-1]='<< /Type /Catalog /Pages '+tree+' 0 R >>';objects[tree-1]='<< /Type /Pages /Count '+count+' /Kids ['+ids.map(function(id){return id+' 0 R';}).join(' ')+'] >>';
    var stamp=this.created.toISOString().replace(/[-:TZ.]/g,'').slice(0,14)+'Z';
    var info=add('<< /Title '+literal(this.options.title || '')+' /Author '+literal(this.options.author || '')+' /Producer (Batch Studio) /CreationDate '+literal('D:'+stamp)+' >>');
    var output='%PDF-1.4\n%\xe2\xe3\xcf\xd3\n',offsets=[0];objects.forEach(function(object,i){offsets.push(output.length);output+=(i+1)+' 0 obj\n'+object+'\nendobj\n';});
    var xref=output.length;output+='xref\n0 '+(objects.length+1)+'\n0000000000 65535 f \n';
    offsets.slice(1).forEach(function(offset){output+=String(offset).padStart(10,'0')+' 00000 n \n';});
    output+='trailer\n<< /Size '+(objects.length+1)+' /Root '+catalog+' 0 R /Info '+info+' 0 R >>\nstartxref\n'+xref+'\n%%EOF\n';return bytes(output);
  };
  Doc.prototype.rect=function(x,y,w,h,options){
    var o=options || {},op=o.fill?(o.stroke?'B':'f'):'S';
    this.page.push('q '+(o.stroke?rgb(o.stroke)+' RG ':'')+(o.fill?rgb(o.fill)+' rg ':'')+number(o.width || 0.7)+' w '+number(x)+' '+number(this.height-y-h)+' '+number(w)+' '+number(h)+' re '+op+' Q');return this;
  };
  Doc.prototype.polyline=function(points,options){
    if(!points.length)return this;
    var o=options || {},self=this;
    this.page.push('q '+rgb(o.color)+' RG '+number(o.width || 0.7)+' w '+points.map(function(p,i){return number(p[0])+' '+number(self.height-p[1])+(i?' l':' m');}).join(' ')+' S Q');return this;
  };
  Doc.prototype.path=function(ops,options){
    if(!ops.length)return this;
    var o=options || {},self=this,parts=ops.map(function(op){
      var v=op.slice(1).map(function(n,i){return number(i%2?self.height-n:n);});
      return op[0]==='Z'?'h':v.join(' ')+' '+{M:'m',L:'l',C:'c'}[op[0]];
    });
    this.page.push('q '+rgb(o.color)+' RG '+number(o.width || 0.7)+' w '+parts.join(' ')+' S Q');return this;
  };
  Doc.prototype.dot=function(x,y,r,color){
    var k=r*0.55228475,Y=this.height-y;
    this.page.push('q '+rgb(color)+' rg '+number(x+r)+' '+number(Y)+' m '+
      [x+r,Y+k,x+k,Y+r,x,Y+r,x-k,Y+r,x-r,Y+k,x-r,Y,x-r,Y-k,x-k,Y-r,x,Y-r,x+k,Y-r,x+r,Y-k,x+r,Y].map(number).reduce(function(s,v,i){return s+v+(i%6===5?' c ':' ');},'')+'f Q');return this;
  };
  Doc.prototype.arrowHead=function(x,y,dir,color){
    var d={right:[[-4,-3],[0,0],[-4,3]],left:[[4,-3],[0,0],[4,3]],up:[[-3,4],[0,0],[3,4]],down:[[-3,-4],[0,0],[3,-4]]}[dir];
    if(!d)throw new Error('Unknown arrow direction.');
    return this.polyline(d.map(function(p){return [x+p[0],y+p[1]];}),{color:color,width:1});
  };
  Doc.prototype.measure=function(str,size){return measure(str,size);};
  var api={Doc:Doc};global.BSPdf=api;
  if(typeof module!=='undefined' && module.exports)module.exports=api;
})(typeof window !== 'undefined' ? window : globalThis);
