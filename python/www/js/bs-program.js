/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - read-only program view: SAS colouring (after Migrate
 * Studio's mig-diff.js colourLine, extended to carry /* *\/ state across
 * lines), dataset I/O gutter markers and log-echo matching.
 */
(function (root) {
  'use strict';
  var U = root.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);

  var KEYWORDS = /^(data|set|merge|update|modify|by|run|quit|proc|libname|filename|if|then|else|do|end|to|while|until|output|keep|drop|rename|where|length|format|informat|label|retain|array|select|when|otherwise|create|table|as|from|join|left|right|inner|full|on|group|order|having|and|or|not|in|is|null|case|distinct|into|insert|values|delete|options|ods|title|footnote|class|var|tables|out|noprint|nodupkey|call|return|stop|leave|continue)$/i;

  function colourLines(text) {
    var lines = String(text == null ? '' : text).replace(/\r\n?/g, '\n').split('\n');
    var inBlock = false;
    return lines.map(function (line) {
      var out = '', i = 0;
      if (!inBlock && /^\s*%?\*/.test(line)) return '<span class="cmt">' + U.esc(line) + '</span>';
      while (i < line.length) {
        if (inBlock) {
          var close = line.indexOf('*/', i);
          var stop = close < 0 ? line.length : close + 2;
          out += '<span class="cmt">' + U.esc(line.slice(i, stop)) + '</span>';
          i = stop;
          if (close >= 0) inBlock = false;
          continue;
        }
        var ch = line.charAt(i);
        if (ch === '/' && line.charAt(i + 1) === '*') { inBlock = true; continue; }
        if (ch === '"' || ch === "'") {
          var end = line.indexOf(ch, i + 1);
          end = end < 0 ? line.length : end + 1;
          out += '<span class="str">' + U.esc(line.slice(i, end)) + '</span>';
          i = end;
          continue;
        }
        if (ch === '&' || ch === '%') {
          var m = /^[&%][A-Za-z_][A-Za-z0-9_]*\.?/.exec(line.slice(i));
          if (m) { out += '<span class="mcr">' + U.esc(m[0]) + '</span>'; i += m[0].length; continue; }
        }
        var word = /^[A-Za-z_][A-Za-z0-9_]*/.exec(line.slice(i));
        if (word) {
          var prev = line.charAt(i - 1);
          out += (KEYWORDS.test(word[0]) && prev !== '.') ? '<span class="kw">' + U.esc(word[0]) + '</span>' : U.esc(word[0]);
          i += word[0].length;
          continue;
        }
        var num = /^\d+(\.\d+)?/.exec(line.slice(i));
        if (num) { out += '<span class="num">' + num[0] + '</span>'; i += num[0].length; continue; }
        out += U.esc(ch);
        i += 1;
      }
      return out;
    });
  }

  /* {line: html} with ▲ for writes and ▼ for reads. */
  function markersHtml(io) {
    var byLine = {};
    (io || []).forEach(function (entry) {
      var list = entry.kind === 'write' ? (entry.consumers || []) : (entry.producers || []);
      var title = entry.kind === 'write'
        ? 'writes ' + entry.label + (list.length ? ' → read by ' + list.join(', ') : ' (no reader in this study)')
        : 'reads ' + entry.label + (list.length ? ' ← written by ' + list.join(', ') : ' (external input)');
      var target = list[0] || '';
      var html = '<button type="button" class="bs-io bs-io-' + entry.kind + '" title="' + U.esc(title) +
        '" data-goto="' + U.esc(target) + '" aria-label="' + U.esc(title) + '">' +
        (entry.kind === 'write' ? '▲' : '▼') + '</button>';
      byLine[entry.line] = (byLine[entry.line] || '') + html;
    });
    return byLine;
  }

  function render(payload) {
    var lines = colourLines(payload && payload.text);
    var markers = markersHtml(payload && payload.io);
    return lines.map(function (html, i) {
      var n = i + 1;
      return '<div class="bs-pline" data-line="' + n + '" id="P' + n + '"><span class="bs-gutter">' + (markers[n] || '') +
        '</span><span class="ln">' + n + '</span><span class="pt">' + (html || ' ') + '</span></div>';
    }).join('');
  }

  function squash(text) {
    return String(text || '').replace(/\s+/g, ' ').trim().toLowerCase();
  }

  /*
   * Map an echoed log line ("6     merge sdtm.dm(in=a) ...;") to the source
   * line it came from, by text. SAS log numbers include autoexec code, so the
   * number itself is not used.
   */
  function matchEcho(logLineText, sourceText) {
    var m = /^\s*\d+\s+(?:[+!]\s*)?(.*)$/.exec(String(logLineText || ''));
    if (!m) return null;
    var echo = squash(m[1]);
    if (echo.length < 3) return null;
    var lines = String(sourceText || '').replace(/\r\n?/g, '\n').split('\n');
    for (var i = 0; i < lines.length; i++) {
      var src = squash(lines[i]);
      if (src.length >= 3 && (src === echo || src.indexOf(echo) === 0 || echo.indexOf(src) === 0)) return i + 1;
    }
    return null;
  }

  function searchLines(text, query) {
    if (!query) return [];
    var q = query.toLowerCase();
    var out = [];
    String(text || '').split('\n').forEach(function (line, i) {
      if (line.toLowerCase().indexOf(q) >= 0) out.push(i + 1);
    });
    return out;
  }

  var api = { colourLines: colourLines, markersHtml: markersHtml, render: render, matchEcho: matchEcho, searchLines: searchLines };
  root.BSProgram = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
