/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Batch Studio workbook sheet specs. Apache-2.0, Meta-Xceed, Inc.
 * Pure transformations; browser download and XLSX serialization live elsewhere.
 */
(function (global) {
  'use strict';
  var U = global.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);
  var KEYS = ['errors', 'warnings', 'notes'];
  var DEFAULT_COLORS = { errors: '#d9534f', warnings: '#f0ad4e', notes: '#1f4e9c' };

  function label(key) { return key[0].toUpperCase() + key.slice(1); }
  function count(value) { return Number.isFinite(value) ? value : 0; }
  function columns(headers, widths) {
    return headers.map(function (header, i) { return { header: header, width: widths[i] }; });
  }

  function issueRows(entries) {
    var rows = [];
    entries.forEach(function (entry) {
      var payload = entry.payload || {}, lines = Object.create(null), issues = [];
      (payload.lines || []).forEach(function (line) { lines[line.n] = line.t; });
      (payload.issues || []).forEach(function (issue) {
        if (issue.kind !== 'error' && issue.kind !== 'warning') return;
        // The viewer adds context-only entries when a hidden gap is expanded.
        if (issue.text == null && issue.actionable == null) return;
        var text = issue.text == null ? (lines[issue.line] == null ? '(line not loaded)' : lines[issue.line]) : issue.text;
        if (issue.kind === 'error' && (issue.continuation || []).length) text += ' ' + issue.continuation.join(' ');
        issues.push([entry.name, issue.kind.toUpperCase(), issue.line, text, issue.actionable === true ? 'Yes' : 'No']);
      });
      ((payload.lineNumbers || {}).note || []).forEach(function (n) {
        issues.push([entry.name, 'NOTE', n, lines[n] == null ? '(line not loaded)' : lines[n], '']);
      });
      issues.sort(function (a, b) { return a[2] - b[2]; });
      rows = rows.concat(issues);
    });
    return rows;
  }

  function doughnut(rows, totals, colors) {
    var from = rows.length + 1;
    KEYS.forEach(function (key) { rows.push([label(key), count(totals[key])]); });
    return { type: 'doughnut', title: 'Errors, Warnings and Notes', cat: { col: 0, from: from, to: from + 2 },
      series: [{ name: 'Count', col: 1, color: colors.errors, pointColors: KEYS.map(function (key) { return colors[key]; }) }],
      at: { col: 4, row: 1, cols: 8, rows: 15 } };
  }

  function logSheets(data) {
    var colors = Object.assign({}, DEFAULT_COLORS, data.colors || {}), sheets = [], entries;
    if (data.mode === 'summary') {
      entries = data.entries || [];
      var summary = data.summary || { totals: {}, rows: [], missing: [] }, points = data.points || [];
      var facts = [['Study', data.study || ''], ['Generated', data.generated || ''],
        ['Programs', entries.length], ['Logs missing', (summary.missing || []).length], [null, null]];
      sheets.push({ name: 'Summary', filter: false, columns: columns(['Metric', 'Value'], [28, 70]), rows: facts,
        charts: [doughnut(facts, summary.totals || {}, colors)] });
      var counts = (summary.rows || []).map(function (row) { return [row.name, count(row.errors), count(row.warnings), count(row.notes)]; });
      sheets.push({ name: 'Per-log counts', columns: columns(['Program', 'Errors', 'Warnings', 'Notes'], [44, 14, 14, 14]), rows: counts,
        charts: counts.length ? [{ type: 'barStacked', title: 'Per-log issue counts', cat: { col: 0, from: 1, to: counts.length },
          series: KEYS.map(function (key, i) { return { name: label(key), col: i + 1, color: colors[key] }; }),
          at: { col: 5, row: 1, cols: 10, rows: Math.max(15, Math.min(60, counts.length + 5)) } }] : [] });
      if (points.length >= 2) {
        var keys = KEYS.filter(function (key) { return key !== 'notes' || points.some(function (p) { return Number.isFinite(p.notes); }); });
        sheets.push({ name: 'Run trend', columns: columns(['Run started', 'Run ID'].concat(keys.map(label)), [30, 32, 14, 14, 14]),
          rows: points.map(function (p) { return [p.startedAt || '', p.runId || ''].concat(keys.map(function (key) { return Number.isFinite(p[key]) ? p[key] : null; })); }),
          // Notes have their own chart: on one scale they flatten the errors and warnings against zero.
          charts: [['Recent run trend: errors and warnings', ['errors', 'warnings'], 1], ['Recent run trend: notes', ['notes'], 20]]
            .filter(function (chart) { return keys.indexOf(chart[1][0]) >= 0; }).map(function (chart) {
              return { type: 'line', title: chart[0], cat: { col: 0, from: 1, to: points.length },
                series: chart[1].map(function (key) { return { name: label(key), col: keys.indexOf(key) + 2, color: colors[key] }; }),
                at: { col: 6, row: chart[2], cols: 11, rows: 18 } };
            }) });
      }
    } else if (data.mode === 'single') {
      var p = data.payload || {}, c = p.counts || {}, a = p.actionable || {};
      entries = [{ name: data.name, payload: p }];
      var logFacts = [['Program', data.name || ''], ['Log path', p.logPath || ''], ['Modified', p.modifiedAt || ''],
        ['Lines', count(p.lineCount)], ['Real time', p.realTime || ''], ['Truncated note', p.truncationNote || (p.truncated ? 'Yes' : '')],
        ['Errors / actionable', count(c.errors) + ' / ' + count(a.errors)], ['Warnings / actionable', count(c.warnings) + ' / ' + count(a.warnings)],
        ['Notes', count(c.notes)], ['Notable', count(c.notable)], [null, null]];
      sheets.push({ name: 'Log', filter: false, columns: columns(['Fact', 'Value'], [28, 90]), rows: logFacts,
        charts: [doughnut(logFacts, c, colors)] });
    } else throw new Error('Unknown log export mode.');
    sheets.push({ name: 'Issues', columns: columns(['Program', 'Kind', 'Line', 'Text', 'Actionable'], [44, 14, 12, 120, 14]), rows: issueRows(entries) });
    return sheets;
  }

  function historySheets(data) {
    // This script loads before bs-history.js in the browser; resolve it lazily.
    var HI = global.BSHistory || (typeof require !== 'undefined' ? require('./bs-history.js') : null);
    var runs = data.runs || [], record = data.record;
    var sheets = [{ name: 'Runs', columns: columns(['Started', 'Source', 'Status', 'Programs', 'Ran', 'Skipped', 'Errors', 'Cancelled', 'Mode', 'Duration', 'Run ID', 'User'],
      [22, 18, 18, 12, 12, 12, 12, 12, 26, 16, 32, 24]), rows: runs.map(function (run) {
        var s = run.summary || {}, o = run.options || {};
        var source = run.source || 'manual';
        return [U.shortTime(run.createdAt), source.indexOf('schedule:') === 0 ? 'scheduled' : source, HI.statusLabel(run),
          count(s.total), count(s.ran), count(s.skipped), count(s.errors), count(s.cancelled),
          o.executionMode === 'waves' ? 'in parallel groups' : o.executionMode || '',
          U.duration(run.startedAt, run.finishedAt) || U.age(run.createdAt), run.runId || '', (run.user || {}).id || ''];
      }) }];
    if (!record) return sheets;
    var o = record.options || {};
    var friendly = U.friendlyTime || U.shortTime;
    var facts = [['Run ID', record.runId || ''], ['Started', friendly(record.startedAt)], ['Finished', friendly(record.finishedAt)],
      ['Duration', U.duration(record.startedAt, record.finishedAt)],
      ['Execution mode', o.executionMode === 'waves' ? 'in parallel groups' : o.executionMode || ''], ['Failure policy', o.failurePolicy || ''],
      ['Max workers', Number.isFinite(o.maxWorkers) ? o.maxWorkers : null], ['Order mode', record.orderMode || ''],
      ['By', (record.user || {}).id || ''], ['Source', record.source || ''], []];
    var headerRow = facts.length;
    var programs = (record.programs || []).map(function (p, i) {
      var issues = p.issues || {};
      return [i + 1, p.name || '', 'g' + p.wave, p.status || '', p.skipReason || '', friendly(p.startedAt),
        p.runtime || U.duration(p.startedAt, p.endedAt), count(issues.errors), count(issues.warnings),
        Number.isFinite(issues.notes) ? issues.notes : null, p.logPath || ''];
    });
    sheets.push({ name: 'Run detail', headerRow: headerRow,
      columns: columns(['#', 'Program', 'Group', 'Status', 'Skip reason', 'Started', 'Runtime', 'Errors', 'Warnings', 'Notes', 'Log path'],
        [8, 44, 12, 18, 60, 30, 16, 12, 12, 12, 90]), rows: facts.concat(programs) });
    return sheets;
  }

  var api = { issueRows: issueRows, logSheets: logSheets, historySheets: historySheets };
  global.BSExport = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
