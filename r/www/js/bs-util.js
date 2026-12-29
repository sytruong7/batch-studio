/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - shared helpers. Works in the browser (window.BSUtil) and in
 * Node tests (module.exports).
 */
(function (root) {
  'use strict';

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function plural(n, word, many) {
    return n + ' ' + (n === 1 ? word : (many || word + 's'));
  }

  function modeLabel(mode) {
    if (mode === 'sequential') return 'Sequential';
    if (mode === 'waves') return 'Parallel Group';
    return mode || '';
  }

  function shortTime(iso) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    var pad = function (n) { return String(n).padStart(2, '0'); };
    return pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  function friendlyTime(iso, now) {
    if (!iso) return '';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    now = now || new Date();
    var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    var h = d.getHours();
    return MONTHS[d.getMonth()] + ' ' + d.getDate() + ', ' +
      (d.getFullYear() !== now.getFullYear() ? d.getFullYear() + ', ' : '') +
      (h % 12 || 12) + ':' + String(d.getMinutes()).padStart(2, '0') + ' ' + (h < 12 ? 'AM' : 'PM');
  }

  function age(iso, now) {
    if (!iso) return '';
    var then = new Date(iso).getTime();
    var secs = Math.max(0, Math.round(((now || Date.now()) - then) / 1000));
    if (secs < 60) return secs + 's ago';
    if (secs < 3600) return Math.round(secs / 60) + 'm ago';
    if (secs < 86400) return Math.round(secs / 3600) + 'h ago';
    return Math.round(secs / 86400) + 'd ago';
  }

  function duration(startIso, endIso) {
    if (!startIso || !endIso) return '';
    var secs = Math.max(0, (new Date(endIso) - new Date(startIso)) / 1000);
    if (secs < 60) return secs.toFixed(secs < 10 ? 1 : 0) + 's';
    return Math.floor(secs / 60) + 'm ' + Math.round(secs % 60) + 's';
  }

  function elapsedLabel(ms) {
    if (!Number.isFinite(ms)) return '';
    var seconds = Math.max(0, Math.floor(ms / 1000));
    if (seconds < 60) return seconds + 's';
    var minutes = Math.floor(seconds / 60);
    var suffix = String(seconds % 60).padStart(2, '0') + 's';
    if (minutes < 60) return minutes + 'm ' + suffix;
    return Math.floor(minutes / 60) + 'h ' + String(minutes % 60).padStart(2, '0') + 'm ' + suffix;
  }

  function baseName(path) {
    return String(path || '').split(/[\\/]/).pop();
  }

  function dirName(path) {
    var parts = splitPath(String(path || ''));
    return parts ? parts.dir : '';
  }

  function splitPath(value) {
    var i = Math.max(value.lastIndexOf('/'), value.lastIndexOf('\\'));
    if (i < 0) return null;
    var sep = value.charAt(i);
    var dir = value.slice(0, i);
    if (i === 0 || /^[A-Za-z]:$/.test(dir)) dir += sep;
    return { dir: dir, partial: value.slice(i + 1), sep: sep };
  }

  function completeDir(partial, dirs) {
    var lower = partial.toLowerCase();
    var matches = dirs.filter(function (d) { return d.toLowerCase().indexOf(lower) === 0; });
    var fill = matches.length ? matches[0] : '';
    matches.slice(1).forEach(function (d) {
      var i = 0;
      while (i < fill.length && i < d.length && fill.charAt(i).toLowerCase() === d.charAt(i).toLowerCase()) i += 1;
      fill = fill.slice(0, i);
    });
    return { matches: matches, fill: fill };
  }

  function joinPath(dir, name) {
    return dir.replace(/[\\/]$/, '') + (dir.indexOf('\\') >= 0 ? '\\' : '/') + name;
  }

  /* Release-notes renderer adapted from Transfer Studio / Migrate Studio.
   * Copyright (c) 2026 Meta-Xceed, Inc., SPDX-License-Identifier: Apache-2.0.
   * Escape text before adding the supported Markdown markup.
   */
  function renderReleaseNotes(markdown) {
    function inline(text) {
      return esc(text)
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
          '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    }
    var html = [];
    var para = [];
    var list = null;
    var code = null;
    function flush() {
      if (para.length) { html.push('<p>' + inline(para.join(' ')) + '</p>'); para = []; }
      if (list) {
        html.push('<ul>' + list.map(function (item) {
          return '<li>' + inline(item) + '</li>';
        }).join('') + '</ul>');
        list = null;
      }
    }
    String(markdown || '').replace(/\r\n?/g, '\n').split('\n').forEach(function (line) {
      if (code) {
        if (/^```/.test(line)) { html.push('<pre><code>' + esc(code.join('\n')) + '</code></pre>'); code = null; }
        else code.push(line);
        return;
      }
      var m;
      if (/^```/.test(line)) { flush(); code = []; }
      else if ((m = /^(#{1,3})\s+(.*)$/.exec(line))) {
        flush();
        if (m[1].length === 1) return;
        var level = m[1].length + 1;
        html.push('<h' + level + '>' + inline(m[2]) + '</h' + level + '>');
      }
      else if (/^\s*[-*]\s+/.test(line)) {
        if (para.length) flush();
        list = list || [];
        list.push(line.replace(/^\s*[-*]\s+/, ''));
      }
      else if (/^\s*(---|\*\*\*)\s*$/.test(line)) { flush(); html.push('<hr>'); }
      else if (!line.trim()) flush();
      else if (list) list[list.length - 1] += ' ' + line.trim();
      else para.push(line.trim());
    });
    if (code) html.push('<pre><code>' + esc(code.join('\n')) + '</code></pre>');
    flush();
    return html.join('\n');
  }

  /* Progress records have nine fields; only complete, valid records are applied.
     Names are percent-escaped by writers so pipes/newlines cannot split a row. */
  function parseProgress(lines) {
    var events=[];
    (lines || []).forEach(function(line) {
      var p=String(line).replace(/\r$/, '').split('|');
      if(p.length!==9 || !/^\d{4}-\d{2}-\d{2}T/.test(p[0]) || !Number.isFinite(Date.parse(p[0]))) return;
      if(!/^(run-start|start|end|run-end)$/.test(p[1]) || !/^\d+$/.test(p[2]) || !/^\d+$/.test(p[3])) return;
      var index=Number(p[2]), total=Number(p[3]);
      if(!Number.isSafeInteger(index) || !Number.isSafeInteger(total) || index>total) return;
      if(p[1]==='start' && (!p[4] || p[5]!=='Running')) return;
      if(p[1]==='end' && (!p[4] || !/^(Ran|Error|Skipped|Cancelled)$/.test(p[5]))) return;
      if(p[6] && !/^-?\d+$/.test(p[6])) return;
      if((p[7] && !/^\d+$/.test(p[7])) || (p[8] && !/^\d+$/.test(p[8]))) return;
      var name;
      try { name=decodeURIComponent(p[4]); } catch(e) { return; }
      var issues={};
      if(p[7]) issues.errors=Number(p[7]);
      if(p[8]) issues.warnings=Number(p[8]);
      events.push({timestamp:p[0],event:p[1],index:index,total:total,name:name,status:p[5],
        exitCode:p[6]===''?null:Number(p[6]),issues:issues});
    });
    return events;
  }

  function applyProgress(state, events) {
    state.rows=state.rows || Object.create(null);
    (events || []).forEach(function(event) {
      state.total=event.total;
      state.finished=Math.max(state.finished || 0,event.index);
      if(event.event==='run-end') state.ended=true;
      if(event.event==='start' || event.event==='end') {
        var previous=Object.prototype.hasOwnProperty.call(state.rows,event.name)?state.rows[event.name]:{};
        var timeField = event.event === 'start' ? 'startedAt' : 'endedAt';
        state.rows[event.name]=Object.assign({},previous,{name:event.name,status:event.status,
          exitCode:event.exitCode,issues:event.issues,[timeField]:event.timestamp});
      }
    });
    return state;
  }

  function runPercent(summary, status) {
    if ((summary && summary.ended) || status === 'finished' || status === 'cancelled') return 100;
    var total = Number(summary && summary.total) || 0;
    var finished = Number(summary && summary.finished) || 0;
    if (total <= 0) return 1;
    return Math.max(1, Math.min(99, Math.floor(finished / total * 100)));
  }

  function runButtonHtml(percent, busy) {
    percent = Math.max(1, Math.min(100, Math.floor(Number(percent) || 1)));
    if (busy && percent < 100) {
      return '<span class="status-spinner" aria-hidden="true"></span> <span>' + percent + '%</span>';
    }
    return percent + '%';
  }

  function scanPercent(done, total) {
    if (!(Number(total) > 0)) return 1;
    return Math.max(1, Math.min(99.9, Math.floor((Number(done) || 0) / Number(total) * 1000) / 10));
  }

  function logScanPercent(done, total) {
    if (!(Number(total) > 0)) return 'none';
    if (Number(done) >= Number(total)) return 100;
    return scanPercent(done, total);
  }

  function loadingRowHtml(label, percent, attrs) {
    var noLogs = percent === 'none';
    if (noLogs) percent = 100;
    percent = Math.max(1, Math.min(100, Number(percent) || 1));
    var spinner = percent < 100 ? '<span class="spinner" aria-hidden="true"></span> ' : '<svg class="bs-check" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3 3 7-7"/></svg> ';
    return '<div class="rail-loading"' + attrs + '>' + spinner + label + ' <span class="mono">' + (percent < 100 ? percent.toFixed(1) : '100') + '%</span>' +
      (percent === 100 ? ' <span class="rail-loading-done">Done</span>' : '') + (noLogs ? ' <span class="mono">no logs</span>' : '') + '</div>';
  }

  function loadingProgramsHtml(percent, logs) {
    if (logs === undefined) {
      return loadingRowHtml('Loading Programs...', percent, ' role="status" aria-live="polite"');
    }
    return '<div class="rail-loading-stack" role="status" aria-live="polite">' +
      loadingRowHtml('Loading Programs...', percent, '') +
      loadingRowHtml('Parsing Log Dependencies...', logs, '') + '</div>';
  }

  function fileKind(label) {
    var name = baseName(label), ext = name.split('.').pop().toLowerCase();
    if (/^(sas7bdat|xpt|parquet|feather|dta|sav|por)$/.test(ext)) return 'dataset';
    if (/^(rds|rda|rdata)$/.test(ext)) return 'rds';
    if (/^(xlsx|xls)$/.test(ext)) return 'xlsx';
    if (/^(csv|tsv)$/.test(ext)) return 'csv';
    if (ext === 'rtf') return 'rtf';
    if (/^(json|pkl|pickle|pdf|txt|log|lst|out|sas|r|py|rmd|xml|yaml|yml|cfg|zip|gz|doc|docx|png|jpg|jpeg|gif|svg|html|htm)$/.test(ext)) return 'file';
    return /^[A-Za-z_][A-Za-z0-9_]{0,31}\.[A-Za-z_][A-Za-z0-9_]{0,31}$/.test(name) ? 'dataset' : 'file';
  }

  function fileIconHtml(kind) {
    var paths = {
      dataset: '<ellipse cx="8" cy="3.5" rx="5" ry="2"/><path d="M3 3.5v9c0 2.7 10 2.7 10 0v-9M3 8c0 2.7 10 2.7 10 0"/>',
      rds: '<path d="M8 1.5l6 3.5v6l-6 3.5L2 11V5zM2 5l6 3.5L14 5M8 8.5v6"/>',
      xlsx: '<rect x="2" y="2" width="12" height="12" rx="1"/><path d="M2 6h12M2 10h12M6 2v12"/>',
      csv: '<path d="M5 4h9M5 8h9M5 12h9M2 4h.5M2 8h.5M2 12h.5"/>',
      rtf: '<path d="M3 1.5h6l4 4v9H3zM9 1.5v4h4M5 8h6M5 11h6"/>',
      file: '<path d="M3 1.5h6l4 4v9H3zM9 1.5v4h4"/>'
    };
    if (!Object.prototype.hasOwnProperty.call(paths, kind)) kind = 'file';
    return '<svg class="bs-ficon bs-ficon-' + kind + '" width="12" height="12" viewBox="0 0 16 16" aria-hidden="true" focusable="false" stroke="currentColor">' + paths[kind] + '</svg>';
  }

  function formatBytes(n) {
    if (n == null || !Number.isFinite(Number(n))) return '—';
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }

  var CLASS_LABEL = { sdtm: 'SDTM', adam: 'ADaM', tlf: 'TLF', other: 'Other' };
  var CLASS_ORDER = { sdtm: 0, adam: 1, tlf: 2, other: 3 };
  var CLASSES = ['sdtm', 'adam', 'tlf', 'other'];

  function markText(text, query) {
    text = String(text == null ? '' : text);
    query = String(query || '').toLowerCase();
    if (!query) return esc(text);
    var lower = text.toLowerCase(), pos = 0, at, html = '';
    while ((at = lower.indexOf(query, pos)) >= 0) {
      html += esc(text.slice(pos, at)) + '<mark class="log-hit">' + esc(text.slice(at, at + query.length)) + '</mark>';
      pos = at + query.length;
    }
    return html + esc(text.slice(pos));
  }

  async function copyText(text) {
    try {
      var clipboard = root.navigator && root.navigator.clipboard;
      if (clipboard && typeof clipboard.writeText === 'function') {
        await clipboard.writeText(text);
        return true;
      }
    } catch (err) { /* Try the fallback below. */ }

    var active, textarea;
    try {
      var doc = root.document;
      active = doc.activeElement;
      var dialog = active && active.closest && active.closest('dialog[open]');
      var parent = dialog || doc.querySelector('dialog[open]') || doc.body;
      textarea = doc.createElement('textarea');
      textarea.value = text;
      textarea.setAttribute('readonly', '');
      textarea.style.position = 'fixed';
      textarea.style.left = '-9999px';
      parent.appendChild(textarea);
      textarea.focus();
      textarea.select();
      return !!doc.execCommand('copy');
    } catch (err) {
      return false;
    } finally {
      if (textarea) try { textarea.remove(); } catch (err) { /* The dialog may have closed. */ }
      if (active && active.focus) try { active.focus({ preventScroll: true }); } catch (err) { /* Focus is unavailable. */ }
    }
  }

  var api = { copyText: copyText, markText: markText, fileKind: fileKind, fileIconHtml: fileIconHtml, scanPercent: scanPercent, logScanPercent: logScanPercent, loadingProgramsHtml: loadingProgramsHtml, formatBytes: formatBytes, esc: esc, plural: plural, shortTime: shortTime, friendlyTime: friendlyTime, age: age, duration: duration, elapsedLabel: elapsedLabel,
    parseProgress: parseProgress, applyProgress: applyProgress, runPercent: runPercent, runButtonHtml: runButtonHtml, renderReleaseNotes: renderReleaseNotes, baseName: baseName, dirName: dirName, splitPath: splitPath, completeDir: completeDir, joinPath: joinPath,
    modeLabel: modeLabel, CLASS_LABEL: CLASS_LABEL, CLASS_ORDER: CLASS_ORDER, CLASSES: CLASSES };
  root.BSUtil = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
