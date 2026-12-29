/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* Batch Studio log charts. Apache-2.0, Meta-Xceed, Inc. */
(function (root) {
  'use strict';
  var COLORS = { errors: '#d9534f', warnings: '#f0ad4e', notes: '#1f4e9c' };
  var instances = new Map();
  function token(name, fallback) {
    return root.getComputedStyle && root.document ? root.getComputedStyle(root.document.documentElement).getPropertyValue(name).trim() || fallback : fallback;
  }
  function colorOf(key) { return key === 'notes' ? token('--chart-notes', COLORS.notes) : COLORS[key]; }
  function count(n) { return Math.max(0, Number(n) || 0); }
  function summarizeLogs(entries) {
    var rows = [], missing = [], totals = { errors: 0, warnings: 0, notes: 0 };
    entries.forEach(function (entry) {
      var p = entry.payload;
      if (!p || !p.found) { missing.push(entry.name); return; }
      var row = { name: entry.name, errors: count((p.actionable || {}).errors), warnings: count((p.actionable || {}).warnings), notes: count((p.counts || {}).notes) };
      rows.push(row);
      Object.keys(totals).forEach(function (key) { totals[key] += row[key]; });
    });
    return { rows: rows, missing: missing, totals: totals };
  }
  function trendPoints(records, names) {
    return records.slice().reverse().map(function (record) {
      var programs = (record.programs || []).filter(function (p) { return names.indexOf(p.name) >= 0 && (p.status === 'Ran' || p.status === 'Error'); });
      if (!programs.length) return null;
      var notes = programs.map(function (p) { return (p.issues || {}).notes; }).filter(function (n) { return Number.isFinite(n); });
      return { runId: record.id || record.runId, startedAt: record.startedAt, errors: programs.reduce(function (n, p) { return n + count((p.issues || {}).errors); }, 0), warnings: programs.reduce(function (n, p) { return n + count((p.issues || {}).warnings); }, 0), notes: notes.length ? notes.reduce(function (a, b) { return a + b; }, 0) : null };
    }).filter(Boolean);
  }
  function direction(points, key) {
    if (points.length < 2) return null;
    if (!Number.isFinite(points[points.length - 1][key]) || !Number.isFinite(points[points.length - 2][key])) return null;
    var delta = points[points.length - 1][key] - points[points.length - 2][key];
    return delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat';
  }
  function animationFor() { return root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches ? false : { duration: 250 }; }
  function options() { return { responsive: true, maintainAspectRatio: false, animation: animationFor(), plugins: { legend: { display: false }, tooltip: { padding: 9, cornerRadius: 8 } } }; }
  function axes(stacked) {
    return { x: { stacked: stacked, ticks: { color: token('--muted', '#777') }, grid: { color: token('--grid-line', '#ddd') } }, y: { stacked: stacked, beginAtZero: true, ticks: { precision: 0, color: token('--muted', '#777') }, grid: { color: token('--grid-line', '#ddd') } } };
  }
  var center = { id: 'bsCenter', afterDraw: function (chart) {
    var area = chart.chartArea, ctx = chart.ctx;
    if (!area) return;
    ctx.save(); ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = token('--heading', '#333'); ctx.font = '700 24px IBM Plex Sans, sans-serif';
    ctx.fillText(String(chart.config.options.plugins.bsCenter.total), (area.left + area.right) / 2, (area.top + area.bottom) / 2); ctx.restore();
  } };
  function donutConfig(totals) {
    var keys = Object.keys(COLORS), values = keys.map(function (k) { return count(totals[k]); }), total = values.reduce(function (a, b) { return a + b; }, 0), opts = options();
    opts.cutout = '62%'; opts.plugins.bsCenter = { total: total };
    return { type: 'doughnut', data: { labels: total ? ['Errors', 'Warnings', 'Notes'] : ['No issues'], datasets: [{ data: total ? values : [1], backgroundColor: total ? keys.map(colorOf) : [token('--surface-2', '#eee')], borderColor: token('--card', '#fff'), borderWidth: 2 }] }, options: opts, plugins: [center] };
  }
  function stackedBarConfig(rows) {
    var opts = options(); opts.scales = axes(true);
    opts.plugins.tooltip.callbacks = { title: function (items) { return items.length ? rows[items[0].dataIndex].name : ''; } };
    return { type: 'bar', data: { labels: rows.map(function (r) { return r.name.split(/[\\/]/).pop(); }), datasets: Object.keys(COLORS).map(function (key) { return { label: key, data: rows.map(function (r) { return r[key]; }), backgroundColor: colorOf(key), stack: 'issues', borderRadius: 3, maxBarThickness: 44 }; }) }, options: opts };
  }
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  // "2026-12-29T14:13:48-08:00" -> "Dec 29 14:13", in the server's own time.
  function runLabel(point) {
    var m = /^\d{4}-(\d\d)-(\d\d)T(\d\d:\d\d)/.exec(point.startedAt || '');
    return m ? MONTHS[+m[1] - 1] + ' ' + (+m[2]) + ' ' + m[3] : point.startedAt || point.runId;
  }
  // Each count is written on the chart, so equal runs and small numbers can still be read.
  var values = { id: 'bsValues', afterDatasetsDraw: function (chart) {
    var ctx = chart.ctx;
    ctx.save(); ctx.textAlign = 'center'; ctx.textBaseline = 'bottom'; ctx.fillStyle = token('--heading', '#333'); ctx.font = '600 11px IBM Plex Sans, sans-serif';
    chart.data.datasets.forEach(function (set, i) {
      if (!chart.isDatasetVisible(i)) return;
      chart.getDatasetMeta(i).data.forEach(function (el, k) {
        if (Number.isFinite(set.data[k])) ctx.fillText(String(set.data[k]), el.x, el.y - (set.type === 'line' ? 7 : 3));
      });
    });
    ctx.restore();
  } };
  // A log has far more notes than errors or warnings. On one scale the notes flatten the others
  // against zero, so errors and warnings are bars on the left scale and notes a line on the right.
  function trendConfig(points) {
    var opts = options(), base = axes(false);
    function title(text) { return { display: true, text: text, color: token('--muted', '#777') }; }
    opts.scales = { x: base.x,
      y: Object.assign({}, base.y, { suggestedMax: 1, grace: '15%', title: title('Errors and warnings') }),
      notes: Object.assign({}, base.y, { position: 'right', suggestedMax: 1, grace: '15%', grid: { drawOnChartArea: false }, title: title('Notes') }) };
    opts.plugins.legend = { display: true, position: 'bottom', labels: { usePointStyle: true, boxWidth: 8 } };
    opts.interaction = { mode: 'index', intersect: false };
    return { type: 'bar', data: { labels: points.map(runLabel), datasets: ['errors', 'warnings', 'notes'].map(function (key, i) {
      var set = { label: key[0].toUpperCase() + key.slice(1), data: points.map(function (p) { return p[key]; }),
        borderColor: colorOf(key), backgroundColor: colorOf(key), pointStyle: ['circle', 'triangle', 'rectRot'][i] };
      return Object.assign(set, key === 'notes'
        ? { type: 'line', yAxisID: 'notes', order: 0, pointRadius: 3, borderWidth: 2, tension: 0.15, spanGaps: false }
        : { yAxisID: 'y', order: 1, borderRadius: 3, maxBarThickness: 28 });
    }) }, options: opts, plugins: [values] };
  }
  function mount(canvas, config) {
    if (!root.Chart) return null;
    root.Chart.defaults.font.family = "'IBM Plex Sans', sans-serif"; root.Chart.defaults.font.size = 11;
    root.Chart.defaults.plugins.legend.display = false;
    var chart = new root.Chart(canvas, config); instances.set(canvas, chart); return chart;
  }
  function destroyIn(container) { instances.forEach(function (chart, canvas) { if (container.contains(canvas)) { chart.destroy(); instances.delete(canvas); } }); }
  var api = { COLORS: COLORS, colorOf: colorOf, summarizeLogs: summarizeLogs, trendPoints: trendPoints, direction: direction, donutConfig: donutConfig, stackedBarConfig: stackedBarConfig, trendConfig: trendConfig, mount: mount, destroyIn: destroyIn };
  root.BSCharts = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
