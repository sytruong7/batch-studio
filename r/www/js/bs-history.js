/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - run history list and frozen run detail, in Migrate Studio's
 * version-row style.
 */
(function (root) {
  'use strict';
  var U = root.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);
  var RL = root.BSRunList || (typeof require !== 'undefined' ? require('./bs-runlist.js') : null);

  function sourceLabel(source) {
    if (!source) return 'manual';
    if (source.indexOf('schedule:') === 0) return 'scheduled';
    return source;
  }

  function summaryText(run) {
    var s = run.summary || {}, mode = U.modeLabel((run.options || {}).executionMode);
    return U.plural(s.total || 0, 'program') + ' · ' + (s.ran || 0) + ' ran' +
      (s.skipped ? ' · ' + s.skipped + ' skipped' : '') + (mode ? ' · ' + mode : '');
  }

  function statusLabel(run) {
    var s = run.summary || {};
    return run.status === 'running' ? 'running' : (s.errors ? U.plural(s.errors, 'error') : run.status === 'cancelled' ? 'cancelled' : 'ok');
  }

  function runText(run) {
    return [U.shortTime(run.createdAt), sourceLabel(run.source), run.source, run.status, statusLabel(run),
      summaryText(run), (run.options || {}).executionMode, run.runId, (run.user || {}).id,
      U.duration(run.startedAt, run.finishedAt) || U.age(run.createdAt)].join(' ');
  }

  function programMatches(program, query) {
    return [program.name, program.status, program.skipReason].join(' ').toLowerCase().indexOf(query) >= 0;
  }

  function matchRuns(runs, records, query) {
    query = String(query || '').toLowerCase();
    if (!query) return [];
    return (runs || []).filter(function (run) {
      return runText(run).toLowerCase().indexOf(query) >= 0 ||
        detailText((records || {})[run.runId]).toLowerCase().indexOf(query) >= 0 ||
        (((records || {})[run.runId] || {}).programs || []).some(function (p) { return programMatches(p, query); });
    }).map(function (run) { return run.runId; });
  }

  var markText = U.markText;

  function decodeText(text) {
    var entities = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'" };
    return text.replace(/&amp;|&lt;|&gt;|&quot;|&#39;/g, function (entity) { return entities[entity]; });
  }

  // Tags remain byte-for-byte intact. Track nested elements inside excluded UI.
  function walkHtml(html, text) {
    var depth = 0;
    return html.split(/(<[^>]+>)/).map(function (part) {
      if (part[0] !== '<') return depth ? part : text(decodeText(part));
      if (/^<\//.test(part)) {
        if (depth) depth--;
      } else if (/^<[a-z]/i.test(part) && !/\/\s*>$/.test(part) &&
          !/^<(?:area|base|br|col|embed|hr|img|input|link|meta|param|source|track|wbr)\b/i.test(part)) {
        if (depth || /\sdata-nosearch(?:\s|=|>)/i.test(part)) depth++;
      }
      return part;
    }).join('');
  }

  function markHtml(html, query) {
    query = String(query || '');
    if (!query) return { html: html, count: 0 };
    var count = 0;
    var marked = walkHtml(html, function (text) {
      var segment = markText(text, query);
      var hits = (segment.match(/<mark class="log-hit">/g) || []).length;
      if (!count && hits) segment = segment.replace('class="log-hit"', 'class="log-hit is-current"');
      count += hits;
      return segment;
    });
    return { html: marked, count: count };
  }

  function detailText(record) {
    if (!record) return '';
    var parts = [];
    walkHtml(renderDetail(record), function (text) { parts.push(text); return text; });
    return parts.join(' ');
  }

  function renderList(runs, selectedId, now, opts) {
    var open = (opts && opts.open) || {};
    var query = (opts && opts.query) || '', matches = (opts && opts.matches) || [];
    if (!runs || !runs.length) {
      var command = root.BATCH_STUDIO_EDITION === 'r-shiny' ? 'Rscript bs_cli.R' : 'python3 bs_cli.py';
      return '<div class="history-empty">No runs yet for this study.<div class="hint-cmd mono">Run programs from the Run Order tab or use ' + command + ' run --root &lt;study&gt;</div></div>';
    }
    return runs.map(function (r) {
      var s = r.summary || {};
      var cls = s.errors ? 'pill-error' : (s.skipped || s.cancelled) ? 'pill-warning' : 'pill-ok';
      var label = statusLabel(r), userId = (r.user || {}).id || 'unknown';
      function detail(key, value) {
        return '<div class="version-line"><span class="k">' + U.esc(key) + '</span><span class="v">' + markText(value, query) + '</span></div>';
      }
      return '<div class="version-row' + (r.runId === selectedId ? ' is-selected' : '') + (open[r.runId] ? ' is-open' : '') + '" data-run="' + U.esc(r.runId) + '"' + (query && matches.indexOf(r.runId) < 0 ? ' hidden' : '') + '>' +
        '<div class="version-head" tabindex="0" role="button">' +
        '<button type="button" class="version-toggle" data-toggle-run="' + U.esc(r.runId) + '" aria-expanded="' + !!open[r.runId] + '" aria-controls="vd-' + U.esc(r.runId) + '" aria-label="Show run details"><span class="version-chevron" aria-hidden="true">▸</span></button>' +
        '<span class="version-id mono">' + markText(U.shortTime(r.createdAt), query) + '</span>' +
        '<span class="version-chip">' + markText(sourceLabel(r.source), query) + '</span>' +
        '<span class="version-details"><span class="version-message">' + markText(summaryText(r), query) + '</span>' +
        (opts && opts.showUser ? '<span class="run-user" title="Submitted by ' + U.esc(userId) + '"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="5"/><path d="M20 21a8 8 0 0 0-16 0"/></svg><span>' + U.esc(userId) + '</span></span>' : '') + '</span>' +
        '<span class="pill ' + cls + '">' + markText(label, query) + '</span>' +
        '<span class="version-age">' + markText(U.duration(r.startedAt, r.finishedAt) || U.age(r.createdAt, now), query) + '</span>' +
        '</div><div class="version-detail" id="vd-' + U.esc(r.runId) + '">' +
        detail('Run ID', r.runId) +
        detail('Started → Finished', (r.startedAt || 'Not started') + ' → ' + (r.finishedAt || 'Not finished')) +
        detail('Programs', U.plural(s.total || 0, 'program') + ' total · ' + (s.ran || 0) + ' ran · ' + (s.skipped || 0) + ' skipped · ' + U.plural(s.errors || 0, 'error') + ' · ' + (s.cancelled || 0) + ' cancelled') +
        detail('Mode', U.modeLabel((r.options || {}).executionMode)) +
        detail('Source', r.source || '') + '</div></div>';
    }).join('');
  }

  function markOverflow(listEl) {
    var ids = [];
    listEl.querySelectorAll('.version-row').forEach(function (row) {
      var open = row.classList.contains('is-open');
      // Measure the collapsed summary without a toggle taking up space.
      row.classList.remove('is-open');
      row.classList.remove('has-more');
      var message = row.querySelector('.version-message');
      var more = message.scrollWidth > message.clientWidth;
      row.classList.toggle('has-more', more);
      if (open) row.classList.add('is-open');
      if (more) ids.push(row.getAttribute('data-run'));
    });
    return ids;
  }

  function renderDetail(record, opts) {
    if (!record) return '<div class="detail-note">Select a run to see its programs.</div>';
    var query = String((opts && opts.query) || '').toLowerCase();
    var rows = (record.programs || []).map(function (p, i) {
      var st = RL.statusInfo({ log: {} }, p);
      return '<tr' + (query && programMatches(p, query) ? ' class="is-target"' : '') + '><td class="mono">' + (i + 1) + '</td><td class="mono"><button type="button" class="bs-link mono" data-open="' + U.esc(p.name) + '">' +
        markText(p.name, query) + '</button></td><td class="mono">g' + p.wave + '</td><td>' + st.html +
        (p.skipReason && p.status !== 'Skipped' ? ' <span class="bs-muted">' + U.esc(p.skipReason) + '</span>' : '') +
        '</td><td class="mono">' + U.esc(U.friendlyTime(p.startedAt)) + '</td><td class="mono">' + U.esc(p.runtime || U.duration(p.startedAt, p.endedAt)) + '</td></tr>';
    }).join('');
    var o = record.options || {};
    var s = record.summary || {};
    var excluded = (record.excludedPrograms || []).length;
    var overrides = (record.orderOverrides || []).length;
    return '<div class="detail-title">' + U.esc(record.runId) + '</div>' +
      '<dl class="ctx-lines bs-run-meta">' +
      '<div><dt data-nosearch>started</dt><dd class="mono">' + U.esc(U.friendlyTime(record.startedAt)) + ' · ' + U.esc(U.duration(record.startedAt, record.finishedAt)) + '</dd></div>' +
      '<div><dt data-nosearch>options</dt><dd class="mono">' + U.esc(U.modeLabel(o.executionMode)) + ' · ' + U.esc(o.failurePolicy) + (o.executionMode === 'waves' ? ' · ' + o.maxWorkers + ' simultaneous jobs' : '') + '</dd></div>' +
      '<div><dt data-nosearch>result</dt><dd>' + (s.ran || 0) + ' ran · ' + U.plural(s.errors || 0, 'error') + ' · ' + (s.skipped || 0) + ' skipped · ' + (s.cancelled || 0) + ' cancelled</dd></div>' +
      (excluded ? '<div><dt data-nosearch>excluded</dt><dd>' + excluded + ' not Production</dd></div>' : '') +
      (overrides ? '<div><dt data-nosearch>order</dt><dd>' + overrides + ' dependency override(s) confirmed</dd></div>' : '') +
      '<div><dt data-nosearch>by</dt><dd class="mono">' + U.esc((record.user || {}).id || '') + ' · ' + U.esc(record.source || '') + '</dd></div>' +
      '</dl>' +
      '<div class="version-actions" data-nosearch><button type="button" class="btn btn-xs primary" data-rerun="failed">Re-run failed and skipped</button>' +
      '<button type="button" class="btn btn-xs" data-rerun="same">Re-run same selection</button></div>' +
      '<div class="table-scroll bs-history-table"><table class="row-grid"><thead data-nosearch><tr><th>#</th><th>Program</th><th>Group</th><th>Status</th><th>Started</th><th>Runtime</th></tr></thead><tbody>' +
      rows + '</tbody></table></div>';
  }

  var api = { renderList: renderList, renderDetail: renderDetail, markOverflow: markOverflow,
    runText: runText, matchRuns: matchRuns, markText: markText, markHtml: markHtml, detailText: detailText, statusLabel: statusLabel };
  root.BSHistory = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
