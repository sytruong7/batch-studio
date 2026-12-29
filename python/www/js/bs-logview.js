/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - log viewer model and markup.
 * Adapted from DoLoup's Batch Submit log modal.
 * The model is DOM-free so it can be tested in Node; bs-app.js paints it.
 */
(function (root) {
  'use strict';
  var U = root.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);
  var KINDS = ['error', 'warning', 'notable', 'note'];
  var LEVELS = { error: 1, warning: 1, note: 1, note_flagged: 1, plain: 1, sas_system: 1 };

  function highlight(text, marks) {
    marks = (marks || []).slice().sort(function (a, b) { return a.start - b.start || b.end - a.end; });
    var out = '', pos = 0;
    marks.forEach(function (m) {
      if (m.start < pos || m.end <= m.start) return;
      out += U.esc(text.slice(pos, m.start));
      out += '<span class="' + m.cls + '"' + (m.title ? ' title="' + U.esc(m.title) + '"' : '') + '>' +
        U.esc(text.slice(m.start, m.end)) + '</span>';
      pos = m.end;
    });
    return out + U.esc(text.slice(pos));
  }

  function create(payload) {
    payload = payload || {};
    var lines = payload.lines || [];
    var byN = {};
    lines.forEach(function (row, i) { byN[row.n] = i; });
    var nums = payload.lineNumbers || {};
    var positions = {
      error: (nums.error || []).filter(function (n) { return n in byN; }),
      warning: (nums.warning || []).filter(function (n) { return n in byN; }),
      notable: (nums.notable || []).filter(function (n) { return n in byN; }),
      note: (nums.note || []).filter(function (n) { return n in byN; })
    };
    var criteria = {};
    (payload.notableCriteria || []).forEach(function (c) { criteria[c.criterionId] = c.condition; });
    var state = {
      cursor: { error: -1, warning: -1, notable: -1, note: -1 },
      target: null, only: null,
      query: '', caseSensitive: false, regex: false, matches: [], matchIndex: -1, searchError: ''
    };

    function firstIssue(kind) {
      if (kind === 'error' || kind === 'warning') {
        var issue = (payload.issues || []).find(function (entry) {
          return entry.kind === kind && entry.actionable === true;
        });
        if (issue) return issue.line;
      }
      var list = positions[kind] || [];
      return list.length ? list[0] : null;
    }

    function seek(kind, n) {
      state.cursor[kind] = (positions[kind] || []).indexOf(n);
      state.target = n;
    }

    function step(kind, dir) {
      var list = positions[kind] || [];
      if (!list.length) return null;
      var i = state.cursor[kind];
      if (i < 0 || i >= list.length) {
        i = dir > 0 ? 0 : list.length - 1;
      } else {
        i = (i + dir + list.length) % list.length;
      }
      state.cursor[kind] = i;
      state.target = list[i];
      return state.target;
    }

    function counter(kind) {
      var list = positions[kind] || [];
      if (!list.length) return '0';
      return state.cursor[kind] < 0 ? String(list.length) : (state.cursor[kind] + 1) + ' / ' + list.length;
    }

    function search(query, opts) {
      opts = opts || {};
      state.query = String(query || '');
      state.caseSensitive = !!opts.caseSensitive;
      state.regex = !!opts.regex;
      state.matches = [];
      state.matchIndex = -1;
      state.searchError = '';
      if (!state.query) return 0;
      var re;
      try {
        var source = state.regex ? state.query : state.query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        re = new RegExp(source, state.caseSensitive ? 'g' : 'gi');
      } catch (e) {
        state.searchError = 'Invalid expression';
        return 0;
      }
      lines.forEach(function (row) {
        re.lastIndex = 0;
        var m;
        while ((m = re.exec(row.t)) !== null) {
          if (m[0].length === 0) { re.lastIndex += 1; continue; }
          state.matches.push({ n: row.n, start: m.index, end: m.index + m[0].length });
          if (state.matches.length >= 20000) return state.matches.length;
        }
      });
      if (state.matches.length) {
        state.matchIndex = 0;
        state.target = state.matches[0].n;
      }
      return state.matches.length;
    }

    function searchStep(dir) {
      if (!state.matches.length) return null;
      state.matchIndex = (state.matchIndex + dir + state.matches.length) % state.matches.length;
      state.target = state.matches[state.matchIndex].n;
      return state.target;
    }

    /* DoLoup wording: '' (no query), 'No results', '<i> of <n>'. */
    function counterText() {
      if (state.searchError) return state.searchError;
      if (!state.query) return '';
      if (!state.matches.length) return 'No results';
      return (state.matchIndex + 1) + ' of ' + state.matches.length;
    }

    function onlyIssues(kind) {
      state.only = kind || null;
    }

    /* Visible items: lines, and gaps standing for hidden runs of lines. */
    function items() {
      if (!state.only) return lines.map(function (row) { return { type: 'line', row: row }; });
      var keep = {};
      var kinds = state.only === 'all' ? ['error', 'warning', 'notable'] : [state.only];
      (payload.issues || []).forEach(function (issue) {
        if (kinds.indexOf(issue.kind) < 0) return;
        var ctx = issue.context || [issue.line, issue.line];
        for (var n = ctx[0]; n <= ctx[1]; n++) keep[n] = true;
        (issue.continuation || []).forEach(function (_, k) { keep[issue.line + 1 + k] = true; });
      });
      if (state.only === 'note') positions.note.forEach(function (n) { keep[n] = true; });
      var out = [], gap = null;
      lines.forEach(function (row) {
        if (keep[row.n]) {
          if (gap) { out.push(gap); gap = null; }
          out.push({ type: 'line', row: row });
        } else if (gap) {
          gap.to = row.n; gap.count += 1;
        } else {
          gap = { type: 'gap', from: row.n, to: row.n, count: 1 };
        }
      });
      if (gap) out.push(gap);
      return out;
    }

    function expandGap(from, to) {
      // Reveal one gap by marking its lines as kept issues of the current filter.
      payload.issues = (payload.issues || []).concat([{ kind: state.only === 'all' ? 'error' : state.only,
        line: from, context: [from, to] }]);
    }

    function rowHtml(item, prefix) {
      prefix = prefix || '';
      if (item.type === 'gap') {
        return '<button type="button" class="bs-log-gap mono" data-gap="' + item.from + '-' + item.to + '">… ' +
          item.count.toLocaleString() + ' line' + (item.count === 1 ? '' : 's') + ' …</button>';
      }
      var row = item.row;
      var level = LEVELS[row.l] ? row.l : 'plain';
      var marks = (row.spans || []).map(function (s) {
        return { start: s[0], end: s[1], cls: 'log-notable', title: s[2] + ' · ' + (criteria[s[2]] || '') };
      });
      state.matches.forEach(function (m, i) {
        if (m.n === row.n) marks.push({ start: m.start, end: m.end, cls: 'log-hit' + (i === state.matchIndex ? ' is-current' : '') });
      });
      return '<div class="log-line level-' + level + (state.target === row.n ? ' is-target' : '') + '" data-n="' + row.n +
        '" id="' + prefix + 'L' + row.n + '"><a class="ln" href="#' + prefix + 'L' + row.n + '" tabindex="-1">' + row.n + '</a><span class="lt">' +
        highlight(row.t, marks) + '</span></div>';
    }

    // opts.idPrefix keeps line ids unique when a second view (the split log) shows the same log.
    function renderHtml(opts) {
      var prefix = (opts && opts.idPrefix) || '';
      return items().map(function (item) { return rowHtml(item, prefix); }).join('');
    }

    function goTo(n) {
      if (n in byN) state.target = n;
      return state.target;
    }

    return {
      payload: payload, positions: positions, state: state,
      next: function (kind) { return step(kind, 1); },
      prev: function (kind) { return step(kind, -1); },
      counter: counter, search: search, firstIssue: firstIssue, seek: seek,
      searchNext: function () { return searchStep(1); },
      searchPrev: function () { return searchStep(-1); },
      counterText: counterText, onlyIssues: onlyIssues, items: items, rowHtml: rowHtml,
      renderHtml: renderHtml, expandGap: expandGap, goTo: goTo
    };
  }

  function issuesTableHtml(rows, opts) {
    opts = opts || {};
    var query = String(opts.query || ''), lower = query.toLowerCase();
    var limit = opts.limit == null ? 1000 : Math.max(0, Math.floor(Number(opts.limit) || 0));
    var matching = rows.filter(function (row) {
      return !lower || row.some(function (value) { return String(value == null ? '' : value).toLowerCase().indexOf(lower) >= 0; });
    });
    var visible = matching.slice(0, limit), headers = ['Program', 'Kind', 'Line', 'Text', 'Actionable'];
    var html = '<table class="log-issues-table"><thead><tr>' + headers.map(function (label) {
      return '<th scope="col">' + label + '</th>';
    }).join('') + '</tr></thead><tbody>' + visible.map(function (row) {
      return '<tr>' + headers.map(function (label, i) {
        var text = U.markText(row[i], query);
        if (i === 1) text = '<span class="' + (row[i] === 'ERROR' ? 'pill pill-error' : row[i] === 'WARNING' ? 'pill pill-warning' : 'chip') + '">' + text + '</span>';
        return '<td' + (i === 3 ? ' class="log-issue-text"' : '') + '>' + text + '</td>';
      }).join('') + '</tr>';
    }).join('') + '</tbody></table>';
    if (visible.length < matching.length) html += '<p class="log-issues-limit">Showing ' + visible.length.toLocaleString('en-US') + ' of ' + matching.length.toLocaleString('en-US') + '. Refine the search or use Excel for the full list.</p>';
    return { html: html, shown: visible.length, total: rows.length, matched: matching.length };
  }

  function countsHtml(payload) {
    var c = (payload && payload.counts) || {};
    var a = (payload && payload.actionable) || {};
    function btn(kind, n, cls, label, title) {
      return '<button type="button" class="pill ' + cls + ' bs-count-btn" data-only="' + kind + '" aria-pressed="false" title="' +
        U.esc(title) + '">' + label + ' ' + n + '</button>';
    }
    return btn('error', c.errors || 0, c.errors ? 'pill-error' : 'chip', '● Errors', 'Actionable: ' + (a.errors || 0)) +
      btn('warning', c.warnings || 0, c.warnings ? 'pill-warning' : 'chip', '▲ Warnings', 'Actionable: ' + (a.warnings || 0)) +
      btn('notable', c.notable || 0, c.notable ? 'bs-pill-notable' : 'chip', '◆ Notable', 'NOTE lines matching SAS-01…16') +
      '<span class="chip">' + (c.notes || 0) + ' Notes</span>';
  }

  var api = { issuesTableHtml: issuesTableHtml, create: create, highlight: highlight, countsHtml: countsHtml, KINDS: KINDS };
  root.BSLogView = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
