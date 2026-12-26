/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Batch Studio XLSX codec. Apache-2.0, Meta-Xceed, Inc.
 * Deterministic, dependency-free OOXML: inline cells, stored ZIP entries,
 * and native Excel charts. Coordinates in the public spec are zero-based.
 */
(function (global) {
  'use strict';
  var encoder = new TextEncoder();
  var MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
  var REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
  var PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships';
  var DRAW = 'http://schemas.openxmlformats.org/drawingml/2006';
  var XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
  var crcTable = new Uint32Array(256);
  for (var t = 0; t < 256; t++) {
    var value = t;
    for (var bit = 0; bit < 8; bit++) value = (value & 1) ? (value >>> 1) ^ 0xedb88320 : value >>> 1;
    crcTable[t] = value >>> 0;
  }

  function asBytes(data) {
    if (typeof data === 'string') return encoder.encode(data);
    if (data instanceof Uint8Array) return data;
    throw new Error('ZIP entry data must be text or Uint8Array.');
  }

  function crc32(data) {
    data = asBytes(data);
    var crc = 0xffffffff;
    for (var i = 0; i < data.length; i++) crc = (crc >>> 8) ^ crcTable[(crc ^ data[i]) & 255];
    return (crc ^ 0xffffffff) >>> 0;
  }

  function zip(files) {
    var entries = Array.isArray(files) ? files : Object.keys(files).map(function (name) { return { name: name, data: files[name] }; });
    if (entries.length > 65535) throw new Error('ZIP64 archives are not supported.');
    var chunks = [], central = [], offset = 0, centralSize = 0, seen = Object.create(null);
    entries.forEach(function (entry) {
      var name = encoder.encode(entry.name), data = asBytes(entry.data), crc = crc32(data);
      if (!name.length || name.length > 65535 || seen[entry.name]) throw new Error('Invalid or duplicate ZIP entry name.');
      seen[entry.name] = true;
      if (data.length > 0xffffffff || offset + 30 + name.length + data.length > 0xffffffff) throw new Error('ZIP64 archives are not supported.');
      var header = new Uint8Array(30 + name.length), view = new DataView(header.buffer);
      view.setUint32(0, 0x04034b50, true); view.setUint16(4, 20, true);
      view.setUint16(6, 0x0800, true); // UTF-8, stored (method 0), no descriptor.
      view.setUint16(12, 33, true); // DOS date: 1980-01-01; DOS time: 00:00.
      view.setUint32(14, crc, true); view.setUint32(18, data.length, true); view.setUint32(22, data.length, true);
      view.setUint16(26, name.length, true); header.set(name, 30);
      chunks.push(header, data);
      var directory = new Uint8Array(46 + name.length), dv = new DataView(directory.buffer);
      dv.setUint32(0, 0x02014b50, true); dv.setUint16(4, 20, true); dv.setUint16(6, 20, true);
      dv.setUint16(8, 0x0800, true); dv.setUint16(14, 33, true);
      dv.setUint32(16, crc, true); dv.setUint32(20, data.length, true); dv.setUint32(24, data.length, true);
      dv.setUint16(28, name.length, true); dv.setUint32(42, offset, true); directory.set(name, 46);
      central.push(directory); centralSize += directory.length;
      offset += header.length + data.length;
    });
    if (offset + centralSize + 22 > 0xffffffff) throw new Error('ZIP64 archives are not supported.');
    var end = new Uint8Array(22), ev = new DataView(end.buffer);
    ev.setUint32(0, 0x06054b50, true); ev.setUint16(8, entries.length, true); ev.setUint16(10, entries.length, true);
    ev.setUint32(12, centralSize, true); ev.setUint32(16, offset, true);
    var out = new Uint8Array(offset + centralSize + 22), pos = 0;
    chunks.concat(central, [end]).forEach(function (chunk) { out.set(chunk, pos); pos += chunk.length; });
    return out;
  }

  function clean(value, limit) {
    var text = String(value == null ? '' : value).replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]/g, '');
    // Replace lone UTF-16 surrogates; neither XML nor UTF-8 can carry them.
    text = Array.from(text).map(function (c) {
      var n = c.codePointAt(0); return n >= 0xd800 && n <= 0xdfff ? '\ufffd' : c;
    }).join('');
    if (limit && text.length > limit) text = text.slice(0, limit).replace(/[\uD800-\uDBFF]$/, '');
    return text;
  }

  function xml(value) {
    return clean(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&apos;');
  }

  function integer(value, min, max, label) {
    if (!Number.isInteger(value) || value < min || value > max) throw new Error('Invalid ' + label + '.');
    return value;
  }

  function columnName(col) {
    integer(col, 0, 16383, 'column');
    var name = '';
    for (var n = col + 1; n > 0; n = Math.floor((n - 1) / 26)) name = String.fromCharCode(65 + (n - 1) % 26) + name;
    return name;
  }

  function cellRef(col, row) { return columnName(col) + (integer(row, 0, 1048575, 'row') + 1); }

  function sheetName(name, used) {
    var base = clean(name).replace(/[\[\]:*?\/\\]/g, ' ').replace(/\s+/g, ' ').replace(/^'+|'+$/g, '').trim() || 'Sheet';
    base = clean(base, 31).replace(/'+$/, '').trim() || 'Sheet';
    var result = base, i = 2;
    var existing = (used || []).map(function (s) { return s.toLowerCase(); });
    while (existing.indexOf(result.toLowerCase()) >= 0) {
      var suffix = ' (' + i++ + ')';
      result = clean(base, 31 - suffix.length) + suffix;
    }
    return result;
  }

  function fileStamp(date) {
    date = date || new Date();
    if (isNaN(date.getTime())) throw new Error('Invalid file date.');
    function pad(n) { return String(n).padStart(2, '0'); }
    return String(date.getFullYear()).padStart(4, '0') + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate()) + '_' + pad(date.getHours()) + pad(date.getMinutes());
  }

  function relationships(items) {
    return XML + '<Relationships xmlns="' + PACKAGE_REL + '">' + items.map(function (item) {
      return '<Relationship Id="' + xml(item.id) + '" Type="' + REL + '/' + item.type + '" Target="' + xml(item.target) + '"/>';
    }).join('') + '</Relationships>';
  }

  function cell(col, row, value, header) {
    if (value == null) return '';
    var attrs = ' r="' + cellRef(col, row) + '"' + (header ? ' s="1"' : '');
    if (typeof value === 'number' && Number.isFinite(value)) return '<c' + attrs + '><v>' + value + '</v></c>';
    return '<c' + attrs + ' t="inlineStr"><is><t xml:space="preserve">' + xml(clean(value, 32767)) + '</t></is></c>';
  }

  function filterRange(spec) {
    var columns = spec.columns || [], rows = spec.rows || [];
    if (spec.filter === false || !columns.length) return null;
    var first = (spec.headerRow || 0) + 1, last = rows.length + 1;
    var lastCol = columnName(columns.length - 1);
    return { ref: 'A' + first + ':' + lastCol + last,
      absolute: '$A$' + first + ':$' + lastCol + '$' + last };
  }

  function worksheet(spec, drawing) {
    var columns = spec.columns || [], rows = spec.rows || [];
    integer(columns.length, 0, 16384, 'column count'); integer(rows.length, 0, 1048575, 'row count');
    // headerRow is the zero-based insertion point among rows, defaulting to 0.
    var headerRow = spec.headerRow == null ? 0 : integer(spec.headerRow, 0, Math.min(rows.length, 1048574), 'header row');
    var cols = columns.map(function (col, i) {
      var width = col.width == null ? 18 : col.width;
      if (!Number.isFinite(width) || width <= 0 || width > 255) throw new Error('Invalid column width.');
      return '<col min="' + (i + 1) + '" max="' + (i + 1) + '" width="' + width + '" customWidth="1"/>';
    }).join('');
    var sheetRows = rows.slice(), data = '';
    sheetRows.splice(headerRow, 0, columns.map(function (col) { return col.header == null ? '' : col.header; }));
    sheetRows.forEach(function (row, index) {
      if (!Array.isArray(row) || row.length > 16384) throw new Error('Invalid worksheet row.');
      data += '<row r="' + (index + 1) + '">' + row.map(function (value, col) { return cell(col, index, value, index === headerRow); }).join('') + '</row>';
    });
    var filter = filterRange(spec);
    return XML + '<worksheet xmlns="' + MAIN + '" xmlns:r="' + REL + '">' +
      '<sheetViews><sheetView workbookViewId="0"><pane ySplit="' + (headerRow + 1) + '" topLeftCell="A' + (headerRow + 2) + '" activePane="bottomLeft" state="frozen"/>' +
      '<selection pane="bottomLeft" activeCell="A' + (headerRow + 2) + '" sqref="A' + (headerRow + 2) + '"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="15"/>' +
      (cols ? '<cols>' + cols + '</cols>' : '') + '<sheetData>' + data + '</sheetData>' +
      (filter ? '<autoFilter ref="' + filter.ref + '"/>' : '') +
      (drawing ? '<drawing r:id="rId1"/>' : '') + '</worksheet>';
  }

  function formula(name, col, from, to) {
    cellRef(col, from); cellRef(col, to);
    if (to < from) throw new Error('Invalid chart range.');
    return "'" + name.replace(/'/g, "''") + "'!$" + columnName(col) + '$' + (from + 1) + ':$' + columnName(col) + '$' + (to + 1);
  }

  function richTitle(title) {
    return '<c:title><c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US"/><a:t>' + xml(title) +
      '</a:t></a:r></a:p></c:rich></c:tx><c:overlay val="0"/></c:title>';
  }

  function chartCache(sheet, col, from, to, numeric) {
    var points = [];
    var headerRow = sheet.headerRow || 0;
    for (var row = from; row <= to; row++) {
      var value = row === headerRow ? ((sheet.columns || [])[col] || {}).header : ((sheet.rows || [])[row < headerRow ? row : row - 1] || [])[col];
      if (numeric && (typeof value !== 'number' || !Number.isFinite(value))) continue;
      points.push('<c:pt idx="' + (row - from) + '"><c:v>' + (numeric ? value : xml(clean(value, 32767))) + '</c:v></c:pt>');
    }
    var tag = numeric ? 'numCache' : 'strCache';
    return '<c:' + tag + '>' + (numeric ? '<c:formatCode>General</c:formatCode>' : '') +
      '<c:ptCount val="' + (to - from + 1) + '"/>' + points.join('') + '</c:' + tag + '>';
  }

  function chartXml(spec, name, sheet) {
    if (['doughnut', 'barStacked', 'line'].indexOf(spec.type) < 0) throw new Error('Unknown chart type.');
    var cat = spec.cat, series = spec.series || [];
    if (!cat || !series.length) throw new Error('A chart needs categories and series.');
    var categoryFormula = formula(name, cat.col, cat.from, cat.to);
    var content = series.map(function (s, i) {
      if (!/^#[0-9a-f]{6}$/i.test(s.color || '')) throw new Error('Chart color must be #RRGGBB.');
      var color = s.color.slice(1).toUpperCase();
      return '<c:ser><c:idx val="' + i + '"/><c:order val="' + i + '"/><c:tx><c:v>' + xml(s.name) + '</c:v></c:tx>' +
        '<c:spPr><a:solidFill><a:srgbClr val="' + color + '"/></a:solidFill><a:ln><a:solidFill><a:srgbClr val="' + color + '"/></a:solidFill></a:ln></c:spPr>' +
        (spec.type === 'line' ? '<c:marker><c:symbol val="' + ['circle', 'triangle', 'diamond'][i % 3] + '"/><c:size val="5"/></c:marker>' : '') +
        (spec.type === 'doughnut' ? (s.pointColors || []).map(function (pointColor, index) {
          if (!/^#[0-9a-f]{6}$/i.test(pointColor)) throw new Error('Chart color must be #RRGGBB.');
          return '<c:dPt><c:idx val="' + index + '"/><c:spPr><a:solidFill><a:srgbClr val="' + pointColor.slice(1).toUpperCase() + '"/></a:solidFill></c:spPr></c:dPt>';
        }).join('') : '') +
        '<c:cat><c:strRef><c:f>' + xml(categoryFormula) + '</c:f>' + chartCache(sheet, cat.col, cat.from, cat.to, false) + '</c:strRef></c:cat>' +
        '<c:val><c:numRef><c:f>' + xml(formula(name, s.col, cat.from, cat.to)) + '</c:f>' + chartCache(sheet, s.col, cat.from, cat.to, true) + '</c:numRef></c:val></c:ser>';
    }).join('');
    var plot, axes = '';
    if (spec.type === 'doughnut') {
      plot = '<c:doughnutChart><c:varyColors val="1"/>' + content + '<c:firstSliceAng val="0"/><c:holeSize val="60"/></c:doughnutChart>';
    } else {
      var ids = '<c:axId val="1"/><c:axId val="2"/>';
      plot = spec.type === 'barStacked' ? '<c:barChart><c:barDir val="col"/><c:grouping val="stacked"/><c:varyColors val="0"/>' + content + '<c:gapWidth val="150"/><c:overlap val="100"/>' + ids + '</c:barChart>' :
        '<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>' + content + '<c:marker val="1"/><c:smooth val="0"/>' + ids + '</c:lineChart>';
      axes = '<c:catAx><c:axId val="1"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/>' +
        '<c:tickLblPos val="nextTo"/><c:crossAx val="2"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/></c:catAx>' +
        '<c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/><c:majorGridlines/>' +
        '<c:numFmt formatCode="General" sourceLinked="1"/><c:tickLblPos val="nextTo"/><c:crossAx val="1"/><c:crosses val="autoZero"/><c:crossBetween val="between"/></c:valAx>';
    }
    return XML + '<c:chartSpace xmlns:c="' + DRAW + '/chart" xmlns:a="' + DRAW + '/main" xmlns:r="' + REL + '"><c:lang val="en-US"/><c:chart>' +
      (spec.title ? richTitle(spec.title) : '<c:autoTitleDeleted val="1"/>') + '<c:plotArea><c:layout/>' + plot + axes + '</c:plotArea>' +
      '<c:legend><c:legendPos val="b"/><c:layout/><c:overlay val="0"/></c:legend><c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/>' +
      '</c:chart></c:chartSpace>';
  }

  function anchor(spec, index) {
    var at = spec.at || { col: 4, row: index * 16, cols: 8, rows: 15 };
    integer(at.col, 0, 16383, 'chart column'); integer(at.row, 0, 1048575, 'chart row');
    integer(at.cols, 1, 16384 - at.col, 'chart width'); integer(at.rows, 1, 1048576 - at.row, 'chart height');
    function marker(tag, col, row) { return '<xdr:' + tag + '><xdr:col>' + col + '</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>' + row + '</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:' + tag + '>'; }
    return '<xdr:twoCellAnchor>' + marker('from', at.col, at.row) + marker('to', at.col + at.cols, at.row + at.rows) +
      '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="' + (index + 2) + '" name="Chart ' + (index + 1) + '"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>' +
      '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="' + DRAW + '/chart">' +
      '<c:chart xmlns:c="' + DRAW + '/chart" xmlns:r="' + REL + '" r:id="rId' + (index + 1) + '"/>' +
      '</a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>';
  }

  function workbook(sheets) {
    if (!Array.isArray(sheets) || !sheets.length) throw new Error('A workbook needs at least one sheet.');
    var files = [], types = [], sheetTags = [], rels = [], names = [], definedNames = [], chartNumber = 0;
    function part(path, data, type) {
      files.push({ name: path, data: data });
      if (type) types.push('<Override PartName="/' + path + '" ContentType="application/vnd.openxmlformats-officedocument.' + type + '+xml"/>');
    }
    sheets.forEach(function (spec, i) {
      var number = i + 1, name = sheetName(spec.name, names), charts = spec.charts || [];
      names.push(name);
      sheetTags.push('<sheet name="' + xml(name) + '" sheetId="' + number + '" r:id="rId' + number + '"/>');
      rels.push({id:'rId' + number, type:'worksheet', target:'worksheets/sheet' + number + '.xml'});
      part('xl/worksheets/sheet' + number + '.xml', worksheet(spec, charts.length > 0), 'spreadsheetml.worksheet');
      var filter = filterRange(spec);
      if (filter) {
        var range = "'" + name.replace(/'/g, "''") + "'!" + filter.absolute;
        definedNames.push('<definedName name="_xlnm._FilterDatabase" localSheetId="' + i + '" hidden="1">' + xml(range) + '</definedName>');
      }
      if (charts.length) {
        var chartRels = [];
        var anchors = charts.map(function (chart, index) {
          chartNumber++;
          part('xl/charts/chart' + chartNumber + '.xml', chartXml(chart, name, spec), 'drawingml.chart');
          chartRels.push({id:'rId' + (index + 1), type:'chart', target:'../charts/chart' + chartNumber + '.xml'});
          return anchor(chart, index);
        }).join('');
        part('xl/worksheets/_rels/sheet' + number + '.xml.rels', relationships([{id:'rId1',type:'drawing',target:'../drawings/drawing' + number + '.xml'}]));
        part('xl/drawings/drawing' + number + '.xml', XML + '<xdr:wsDr xmlns:xdr="' + DRAW + '/spreadsheetDrawing" xmlns:a="' + DRAW + '/main">' + anchors + '</xdr:wsDr>', 'drawing');
        part('xl/drawings/_rels/drawing' + number + '.xml.rels', relationships(chartRels));
      }
    });
    rels.push({id:'rId' + (sheets.length + 1),type:'styles',target:'styles.xml'});
    part('xl/workbook.xml', XML + '<workbook xmlns="' + MAIN + '" xmlns:r="' + REL + '"><bookViews><workbookView/></bookViews><sheets>' + sheetTags.join('') + '</sheets>' +
      (definedNames.length ? '<definedNames>' + definedNames.join('') + '</definedNames>' : '') + '</workbook>', 'spreadsheetml.sheet.main');
    part('xl/_rels/workbook.xml.rels', relationships(rels));
    part('_rels/.rels', relationships([{id:'rId1',type:'officeDocument',target:'xl/workbook.xml'}]));
    part('xl/styles.xml', XML + '<styleSheet xmlns="' + MAIN + '"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>' +
      '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>' +
      '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>' +
      '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>', 'spreadsheetml.styles');
    part('[Content_Types].xml', XML + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Default Extension="xml" ContentType="application/xml"/>' + types.join('') + '</Types>');
    return zip(files);
  }

  var api = { workbook: workbook, zip: zip, crc32: crc32, cellRef: cellRef, sheetName: sheetName, fileStamp: fileStamp };
  global.BSXlsx = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
