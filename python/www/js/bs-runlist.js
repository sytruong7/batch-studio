/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - Run Order list: order modes, manual reorder with dependency
 * validation, selection helpers and the table markup.
 * Behaviour after DoLoup's Batch Submit.
 */
(function (root) {
  'use strict';
  var U = root.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);

  function compareText(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

  function selectionFromScript(programs, names) {
    var known = new Set(programs.map(function (p) { return p.name; })), selected = {}, missing = [];
    names.forEach(function (name) {
      if (known.has(name)) selected[name] = true;
      else missing.push(name);
    });
    return { selected: selected, missing: missing };
  }

  function classRank(name, byName) {
    var p = byName[name];
    return p && U.CLASS_ORDER[p.class] != null ? U.CLASS_ORDER[p.class] : U.CLASS_ORDER.other;
  }

  function compareAlpha(a, b) {
    return compareText(U.baseName(a).toLowerCase(), U.baseName(b).toLowerCase()) || compareText(a, b);
  }

  function alphaOrder(names, byName) {
    return names.slice().sort(function (a, b) {
      return classRank(a, byName) - classRank(b, byName) || compareAlpha(a, b);
    });
  }

  function computeOrder(state) {
    var plan = state.plan || { order: [] };
    var all = plan.order.slice();
    if (state.mode === 'alphabetical') return alphaOrder(all, state.byName || {});
    if (state.mode === 'changed') return all;
    if (state.mode === 'manual' && state.manualOrder && state.manualOrder.length) {
      var seen = {};
      var order = state.manualOrder.filter(function (n) { if (all.indexOf(n) < 0 || seen[n]) return false; seen[n] = 1; return true; });
      all.forEach(function (n) { if (!seen[n]) order.push(n); });
      return order;
    }
    return all;
  }

  function sameCycle(cycles, a, b) {
    return (cycles || []).some(function (c) { return c.indexOf(a) >= 0 && c.indexOf(b) >= 0; });
  }

  /* [{consumer, producer}] for every edge whose consumer is listed first. */
  function violations(order, edges, cycles) {
    var pos = {};
    order.forEach(function (n, i) { pos[n] = i; });
    var out = [];
    (edges || []).forEach(function (e) {
      if (e.producer in pos && e.consumer in pos && pos[e.consumer] < pos[e.producer] &&
          !sameCycle(cycles, e.producer, e.consumer)) {
        out.push({ consumer: e.consumer, producer: e.producer });
      }
    });
    out.sort(function (a, b) { return pos[a.consumer] - pos[b.consumer]; });
    return out;
  }

  function move(order, name, delta) {
    var next = order.slice();
    var i = next.indexOf(name);
    var j = i + delta;
    if (i < 0 || j < 0 || j >= next.length) return next;
    next.splice(i, 1);
    next.splice(j, 0, name);
    return next;
  }

  function moveTo(order, name, target, after) {
    var next = order.filter(function (n) { return n !== name; });
    var j = next.indexOf(target);
    if (j < 0) return order.slice();
    next.splice(after ? j + 1 : j, 0, name);
    return next;
  }

  /* Minimum repair: a stable topological sort seeded by the manual order. */
  function fixOrder(order, edges, cycles) {
    var pos = {};
    order.forEach(function (n, i) { pos[n] = i; });
    var indeg = {}, adj = {};
    order.forEach(function (n) { indeg[n] = 0; adj[n] = []; });
    (edges || []).forEach(function (e) {
      if (e.producer in pos && e.consumer in pos && !sameCycle(cycles, e.producer, e.consumer)) {
        adj[e.producer].push(e.consumer);
        indeg[e.consumer] += 1;
      }
    });
    var ready = order.filter(function (n) { return indeg[n] === 0; });
    var out = [];
    while (ready.length) {
      ready.sort(function (a, b) { return pos[a] - pos[b]; });
      var n = ready.shift();
      out.push(n);
      adj[n].forEach(function (m) { indeg[m] -= 1; if (indeg[m] === 0) ready.push(m); });
    }
    order.forEach(function (n) { if (out.indexOf(n) < 0) out.push(n); });
    return out;
  }

  function reach(start, edges, forward) {
    var adj = {};
    (edges || []).forEach(function (e) {
      var a = forward ? e.producer : e.consumer;
      var b = forward ? e.consumer : e.producer;
      (adj[a] = adj[a] || []).push(b);
    });
    var seen = {}, stack = [start];
    while (stack.length) {
      var n = stack.pop();
      if (seen[n]) continue;
      seen[n] = true;
      (adj[n] || []).forEach(function (m) { stack.push(m); });
    }
    return seen;
  }

  function downstreamOf(name, edges, order) {
    var seen = reach(name, edges, true);
    return order.filter(function (n) { return seen[n]; });
  }

  function changedSelection(byName, edges, order) {
    var changed = order.filter(function (name) {
      var change = (byName[name] || {}).change;
      return change === 'new' || change === 'modified';
    });
    var selected = {}, linked = {};
    changed.forEach(function (name) { selected[name] = true; });
    changed.forEach(function (source) {
      downstreamOf(source, edges, order).forEach(function (name) {
        selected[name] = true;
        if (changed.indexOf(name) >= 0) return;
        (linked[name] = linked[name] || []).push(source);
      });
    });
    return { selected: selected, linked: linked, changed: changed };
  }

  function applyCheck(selected, linked, name, checked, edges, order) {
    var next = Object.assign({}, selected), sources = {}, added = [];
    Object.keys(linked).forEach(function (n) { sources[n] = linked[n].slice(); });
    next[name] = checked;
    if (checked) {
      downstreamOf(name, edges, order).forEach(function (n) {
        if (n === name) return;
        if (!next[n]) added.push(n);
        next[n] = true;
        var list = sources[n] = sources[n] || [];
        if (list.indexOf(name) < 0) list.push(name);
      });
    } else {
      delete sources[name];
      Object.keys(sources).forEach(function (n) {
        sources[n] = sources[n].filter(function (source) { return source !== name; });
        if (!sources[n].length) delete sources[n];
      });
    }
    return { selected: next, linked: sources, added: added };
  }

  function linkIcon(name, selected, linked) {
    var sources = (linked || {})[name];
    if (!selected[name] || !sources || !sources.length) return '';
    var label = U.esc('Selected because it depends on ' + sources.join(', '));
    return '<span class="bs-link-dep" role="img" aria-label="' + label + '" title="' + label + '">' +
      '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg></span>';
  }

  function upstreamOf(name, edges, order) {
    var seen = reach(name, edges, false);
    return order.filter(function (n) { return seen[n]; });
  }

  /* Producers of selected programs that are not selected themselves. */
  function missingProducers(selected, edges, order) {
    var missing = {};
    (edges || []).forEach(function (e) {
      if (selected[e.consumer] && !selected[e.producer]) missing[e.producer] = true;
    });
    var up = {};
    Object.keys(missing).forEach(function (n) {
      var u = reach(n, edges, false);
      Object.keys(u).forEach(function (m) { if (!selected[m]) up[m] = true; });
    });
    return order.filter(function (n) { return up[n]; });
  }

  function directProducers(name, edges, inSet) {
    var out = [];
    (edges || []).forEach(function (e) {
      if (e.consumer === name && (!inSet || inSet[e.producer]) && out.indexOf(e.producer) < 0) out.push(e.producer);
    });
    return out;
  }

  /* ---------------- status ---------------- */

  function statusInfo(program, runRow, activeRun) {
    var row = runRow || null;
    var counts = row ? row.issues : (program && program.log && program.log.counts) || null;
    var notable = counts && counts.notable ? ' · ◆ ' + counts.notable : '';
    if (row) {
      if (row.status === 'Running') return { cls: 'running', label: 'Running…', html: '<span class="pill bs-pill-running"><span class="spinner" aria-hidden="true"></span>Running…</span>' };
      if ((row.status === 'Not started' || row.status === 'Queued') && (activeRun || (program && program.inRun))) return { cls: 'waiting', label: 'Waiting', html: '' };
      if (row.status === 'Queued') return { cls: 'queued', label: 'Queued', html: '<span class="chip">Queued</span>' };
      if (row.status === 'Not started') return { cls: 'idle', label: 'Not started', html: '<span class="chip">Not started</span>' };
      if (row.status === 'Skipped') return { cls: 'skipped', label: 'Skipped', html: '<span class="chip bs-chip-skip" title="' + U.esc(row.skipReason) + '">Skipped · ' + U.esc((row.skipReason || '').replace('upstream failed: ', '↑ ')) + '</span>' };
      if (row.status === 'Cancelled') return { cls: 'cancelled', label: 'Cancelled', html: '<span class="chip">Cancelled</span>' };
      if (row.status === 'Error') {
        var why = counts && counts.errors ? U.plural(counts.errors, 'error') : (row.skipReason || 'exit ' + row.exitCode);
        return { cls: 'error', label: 'Error, ' + why, html: '<span class="bs-done"><svg class="bs-cross" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg><span class="pill pill-error">' + U.esc(why) + notable + '</span></span>' };
      }
    }
    if (row && row.status === 'Ran') {
      var pills = [], labels = [];
      if (counts && counts.errors) {
        labels.push(U.plural(counts.errors, 'error'));
        pills.push('<span class="pill pill-error">' + U.esc(labels[labels.length - 1]) + '</span>');
      }
      if (counts && counts.warnings) {
        labels.push(U.plural(counts.warnings, 'warning'));
        pills.push('<span class="pill pill-warning">' + U.esc(labels[labels.length - 1]) + '</span>');
      }
      if (!pills.length) { labels.push('Clean'); pills.push('<span class="pill pill-ok">Clean</span>'); }
      if (notable) pills[pills.length - 1] = pills[pills.length - 1].replace('</span>', notable + '</span>');
      return { cls: counts && counts.errors ? 'error' : counts && counts.warnings ? 'warning' : 'ok',
        label: 'Completed, ' + labels.join(', '),
        html: '<span class="bs-done"><svg class="bs-check" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3 3 7-7"/></svg>' + pills.join('') + '</span>' };
    }
    if (!counts) return { cls: 'none', label: 'never run', html: '<span class="chip">never run</span>' };
    if (counts.errors) return { cls: 'error', label: U.plural(counts.errors, 'error'), html: '<span class="pill pill-error">' + U.plural(counts.errors, 'error') + notable + '</span>' };
    if (counts.warnings) return { cls: 'warning', label: U.plural(counts.warnings, 'warning'), html: '<span class="pill pill-warning">' + U.plural(counts.warnings, 'warning') + notable + '</span>' };
    return { cls: 'ok', label: 'Clean', html: '<span class="pill pill-ok">Clean' + notable + '</span>' };
  }

  function railCountValue(value) {
    value = Number(value);
    return Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0;
  }

  function hasSubfolders(programs) {
    return programs.some(function (p) { return !!p.folder && p.folder !== '.'; });
  }

  function railVisible(p, filter, showSubfolders) {
    var folder = p.folder || '';
    if (!showSubfolders && folder && folder !== '.') return false;
    return (p.name + ' ' + folder).toLowerCase().indexOf(String(filter || '').toLowerCase()) >= 0;
  }

  function railCounts(program, runRow) {
    if (runRow && runRow.status !== 'Ran' && runRow.status !== 'Error') return null;
    var counts = runRow ? runRow.issues : program && program.log && program.log.counts;
    if (!counts) return null;
    return { errors: railCountValue(counts.errors), warnings: railCountValue(counts.warnings) };
  }

  function railCountsHtml(counts, group) {
    var errors = railCountValue(counts.errors), warnings = railCountValue(counts.warnings);
    var errorLabel = U.plural(errors, 'error'), warningLabel = U.plural(warnings, 'warning');
    return '<span class="rail-counts mono" aria-label="' + U.esc(errorLabel + ', ' + warningLabel) +
      '" title="' + U.esc(errorLabel + ' \u00b7 ' + warningLabel + ' \u00b7 group ' + group) + '">' +
      '<span class="rail-count' + (errors === 0 ? ' is-zero' : '') + '"><span class="rail-count-dot is-error" aria-hidden="true"></span>' + U.esc(errors) + '</span>' +
      '<span class="rail-count-sep" aria-hidden="true">|</span>' +
      '<span class="rail-count' + (warnings === 0 ? ' is-zero' : '') + '"><span class="rail-count-dot is-warning" aria-hidden="true"></span>' + U.esc(warnings) + '</span></span>';
  }

  function railMetaHtml(counts, group) {
    return '<span class="rail-meta"><span class="rail-rows mono">g' + U.esc(group) + '</span>' +
      (counts ? railCountsHtml(counts, group) : '') + '</span>';
  }

  /* ---------------- markup ---------------- */

  /*
   * view: {order, byName, selected{}, runRows{}, focus, mode, waveOf{}, edges,
   *        cycles, chips{}}
   */
  function changeBadgeHtml(change) {
    if (change === 'new') return '<span class="program-badge badge-new" title="New since last run">NEW</span>';
    if (change === 'modified') return '<span class="program-badge badge-mod" title="Modified since last run">MOD</span>';
    return '';
  }

  function renderTable(view) {
    var order = view.order.filter(function (n) { return !view.chips || view.chips[view.byName[n].class] !== false; });
    var noTopPrograms = view.showSubfolders === false && order.length > 0;
    order = order.filter(function(n) { return view.showSubfolders !== false || railVisible(view.byName[n], '', false); });
    noTopPrograms = noTopPrograms && !order.length;
    var tabbable = order.indexOf(view.focus) >= 0 ? view.focus : order[0];
    var bad = {};
    violations(order, view.edges, view.cycles).forEach(function (v) { if (!bad[v.consumer]) bad[v.consumer] = v.producer; });
    var inRun = {};
    order.forEach(function (n) { if (view.selected[n]) inRun[n] = true; });
    var cyc = {};
    (view.cycles || []).forEach(function (c) { c.forEach(function (n) { cyc[n] = true; }); });

    var head = '<thead><tr>' +
      '<th scope="col" class="c-handle" aria-label="Drag"></th><th scope="col" class="c-order">#</th>' +
      '<th scope="col" class="c-select"><input type="checkbox" class="row-select" data-select-all aria-label="Select all"' +
      (order.length && order.every(function (n) { return view.selected[n]; }) ? ' checked' : '') + '></th>' +
      '<th scope="col">Group</th><th scope="col">Program</th><th scope="col">Category</th><th scope="col">Status</th><th scope="col">Depends on</th>' +
      '<th scope="col">Last run</th><th scope="col">Runtime</th><th scope="col">Output</th></tr></thead>';
    var rows = [];
    var lastClass = null, index = 0;
    order.forEach(function (name) {
      var p = view.byName[name];
      if (p.class !== lastClass) {
        lastClass = p.class;
        var members = order.filter(function (n) { return view.byName[n].class === p.class; });
        var waves = members.map(function (n) { return view.waveOf[n] || 0; });
        var failed = members.filter(function (n) { return statusInfo(view.byName[n], (view.runRows || {})[n], view.activeRun).cls === 'error'; }).length;
        rows.push('<tr class="bs-class-row" data-class="' + p.class + '"><td colspan="11">' +
          '<span class="fgroup-dot bs-dot-' + p.class + '"></span>' +
          '<span class="fgroup-title">' + U.CLASS_LABEL[p.class] + '</span>' +
          '<span class="fgroup-count mono">groups ' + Math.min.apply(null, waves) + '–' + Math.max.apply(null, waves) +
          ' · ' + U.plural(members.length, 'program') + (failed ? ' · ' + failed + ' failed' : '') + '</span></td></tr>');
      }
      index += 1;
      var run = (view.runRows || {})[name];
      var st = statusInfo(p, run, view.activeRun);
      var deps = directProducers(name, view.edges, null);
      var depsShown = deps.slice(0, 2).map(function (d) { return U.esc(d.replace(/\.sas$/i, '')); }).join(', ') +
        (deps.length > 2 ? ' +' + (deps.length - 2) : '');
      var depTitle = (view.edges || []).filter(function (e) { return e.consumer === name; })
        .map(function (e) { return e.producer + ': ' + e.datasets.join(', ') + ' (' + e.evidence + ')'; }).join('\n');
      var missingDeps = deps.filter(function (d) { return !inRun[d]; });
      var log = p.log || {};
      var lastRun = run && run.endedAt ? U.shortTime(run.endedAt) : U.shortTime(log.modifiedAt);
      var outputs = (run && run.outputs && run.outputs.length ? run.outputs : p.outputs || []);
      var outHtml = outputs.length ? outputs.map(function (o) {
        return '<span class="bs-out" title="' + U.esc(o.path) + '">' + (o.exists === false ? '✗' : '✓') + ' ' + U.esc(o.kind) + '</span>';
      }).join(' ') : '<span class="bs-muted">—</span>';
      var cls = ['bs-row'];
      if (view.focus === name) cls.push('is-selected');
      if (!view.selected[name]) cls.push('is-off');
      rows.push('<tr class="' + cls.join(' ') + '" data-name="' + U.esc(name) + '" tabindex="' + (name === tabbable ? 0 : -1) + '" draggable="' + (view.mode !== 'dependency') + '">' +
        '<td class="c-handle" data-label=""><span class="drag-handle" aria-hidden="true">⋮⋮</span></td>' +
        '<td class="c-order" data-label="#"><span class="order-cell">' + index + '</span></td>' +
        '<td class="c-select" data-label="Run"><input type="checkbox" class="row-select" data-select="' + U.esc(name) + '"' +
          (view.selected[name] ? ' checked' : '') + ' aria-label="Include ' + U.esc(name) + '">' + linkIcon(name, view.selected, view.linked) + '</td>' +
        '<td data-label="Group" class="bs-wave mono">' + (view.waveOf[name] != null ? 'g' + view.waveOf[name] : '') + '</td>' +
        '<td data-label="Program" class="bs-prog"><button type="button" class="bs-link mono" data-open="' + U.esc(name) + '">' + U.esc(name) + '</button>' + changeBadgeHtml(p.change) +
          (cyc[name] ? ' <span class="chip bs-chip-warn" title="Part of a dependency cycle; runs as a block">cycle</span>' : '') +
          (bad[name] ? ' <span class="pill pill-error" title="Reads data written by ' + U.esc(bad[name]) + ', which is listed later">runs before ' + U.esc(bad[name]) + '</span>' : '') +
          '<span class="bs-sub mono">' + U.esc(p.folder) + '</span></td>' +
        '<td data-label="Category">' + U.esc(p.domainGroup || U.CLASS_LABEL[p.class]) + '</td>' +
        '<td data-label="Status"><button type="button" class="bs-status-btn" data-log="' + U.esc(name) + '" aria-label="' + U.esc(st.label) + '" title="Open the log">' + st.html + '</button></td>' +
        '<td data-label="Depends on" class="mono bs-deps" title="' + U.esc(depTitle) + '">' + (depsShown || '<span class="bs-muted">—</span>') +
          (missingDeps.length && view.selected[name] ? ' <span class="chip bs-chip-warn" title="Not in this run; their datasets are used as they are on disk">' + missingDeps.length + ' not selected</span>' : '') + '</td>' +
        '<td data-label="Last run" class="mono">' + (lastRun || '<span class="bs-muted">never</span>') +
          (log.state === 'stale' && !run ? ' <span class="chip bs-chip-warn" title="The program changed after this log was written">stale</span>' : '') + '</td>' +
        '<td data-label="Runtime" class="mono">' + U.esc(run ? (run.runtime || U.duration(run.startedAt, run.endedAt)) : (log.realTime || '')) + '</td>' +
        '<td data-label="Output">' + outHtml + '</td>' +
        '</tr>');
    });
    if (!rows.length) rows.push('<tr><td colspan="11"><div class="grid-empty">' + (view.emptyText ? U.esc(view.emptyText)
      : noTopPrograms ? 'No programs in the top folder.' : 'No programs match the class filter.') + '</div></td></tr>');
    return head + '<tbody>' + rows.join('') + '</tbody>';
  }

  var api = {
    selectionFromScript: selectionFromScript,
    changeBadgeHtml: changeBadgeHtml,
    alphaOrder: alphaOrder, changedSelection: changedSelection, computeOrder: computeOrder, violations: violations, move: move, moveTo: moveTo,
    applyCheck: applyCheck, linkIcon: linkIcon, fixOrder: fixOrder, downstreamOf: downstreamOf, upstreamOf: upstreamOf, missingProducers: missingProducers,
    directProducers: directProducers, statusInfo: statusInfo, renderTable: renderTable,
    hasSubfolders: hasSubfolders, railVisible: railVisible,
    railCounts: railCounts, railCountsHtml: railCountsHtml, railMetaHtml: railMetaHtml
  };
  root.BSRunList = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
