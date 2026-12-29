/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - application wiring: state, API calls, rail, tabs, cards,
 * dialogs and polling. Pure logic lives in bs-runlist / bs-logview /
 * bs-program / bs-graph / bs-schedule / bs-history.
 */
(function () {
  'use strict';
  var U = window.BSUtil, RL = window.BSRunList, LV = window.BSLogView, PG = window.BSProgram,
    GR = window.BSGraph, SC = window.BSSchedule, HI = window.BSHistory, BSCharts = window.BSCharts,
    BSXlsx = window.BSXlsx, BSExport = window.BSExport;
  var $ = function (id) { return document.getElementById(id); };
  var LS_STUDY = 'bs-last-study';

  var S = {
    root: '', name: '', version: '', serverOs: '', language: 'sas', programs: [], byName: {}, plan: null, selected: {}, linked: {}, chips: { sdtm: true, adam: true, tlf: true, other: true },
    mode: 'dependency', manualOrder: [], focus: null, depsFocus: null, tab: 'order', run: null, runRows: {}, polling: null, runMonitor: null,
    runPending: false, runDoneUntil: 0, runDoneTimer: null, graphRunId: null,
    schedules: [], runs: [], historySel: null, historyOpen: {}, historySplit: true, me: null, historyScope: 'mine',
    historyQuery: '', historyMatches: [], historyRecords: {}, historySearchToken: 0, historySearching: false, settings: {}, execMode: 'sequential', railFilter: '', showSubfolders: true,
    logIssueRows: [], logIssuesQuery: '', logIssuesSearchOpen: false, logIssuesExpanded: false,
    logDrill: null, logSummaryToken: 0, logSummaryCache: {}, logSummaryData: null, logLoading: false, logModel: null, logFor: null, logTail: null, programPayload: null, split: false, editingSchedule: null,
    scheduleType: 'daily', scheduleDays: ['Mon'], osSchedule: null, depsView: 'graph', depsSearch: '', graphDatasets: false, graphSelectedOnly: false,
    dirCache: Object.create(null), dirPending: Object.create(null), studyPathVersion: 0, browseVersion: 0
  };

  /* ---------------------------------------------------------------- api */
  function api(method, path, body) {
    var opts = { method: method, headers: {} };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (resp) {
      var type = resp.headers.get('Content-Type') || '';
      var read = type.indexOf('json') >= 0 ? resp.json() : resp.text();
      return read.then(function (data) {
        if (!resp.ok) {
          var err = new Error((data && data.error) || ('HTTP ' + resp.status));
          err.status = resp.status;
          err.body = data;
          throw err;
        }
        return data;
      });
    }).catch(function (err) {
      if (err && typeof err === 'object') err.fromApi = true;
      throw err;
    });
  }

  function q(value) { return encodeURIComponent(value); }

  /* --------------------------------------------------------- feedback */
  var toastTimer = null;
  function toast(text, kind, ms) {
    var el = $('toast');
    el.textContent = text;
    el.className = 'toast show' + (kind ? ' ' + kind : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.className = 'toast'; }, ms || 3600);
  }

  var recentApiErrors = new Set();
  function reportUnhandledApiError(event) {
    var err = event.reason;
    if (!err || !err.fromApi) return;
    event.preventDefault();
    var message = err.message;
    if (recentApiErrors.has(message)) return;
    recentApiErrors.add(message);
    setTimeout(function () { recentApiErrors.delete(message); }, 5000);
    toast(message, 'err');
  }

  function banner(text, kind, actions) {
    var el = $('banner');
    if (!text) { el.hidden = true; return; }
    el.hidden = false;
    el.className = 'banner' + (kind ? ' banner-' + kind : '');
    $('bannerMark').textContent = kind === 'warn' ? 'attention' : kind === 'ok' ? 'done' : 'note';
    $('bannerText').textContent = text;
    var box = $('bannerActions');
    box.innerHTML = '';
    (actions || []).concat([{ label: 'Dismiss', fn: function () { banner(''); } }]).forEach(function (a) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-xs';
      b.textContent = a.label;
      b.addEventListener('click', a.fn);
      box.appendChild(b);
    });
  }

  function confirmDialog(title, bodyHtml, okLabel, altLabel, cancelLabel) {
    return new Promise(function (resolve) {
      var dlg = $('confirmDialog');
      $('confirmTitle').textContent = title;
      $('confirmBody').innerHTML = bodyHtml;
      $('confirmCancel').textContent = cancelLabel || 'Cancel';
      $('confirmOk').textContent = okLabel || 'Continue';
      $('confirmAlt').hidden = !altLabel;
      $('confirmAlt').textContent = altLabel || '';
      var done = function (value) { dlg.close(); cleanup(); resolve(value); };
      var onAlt = function () { done('alt'); };
      var onClose = function () { cleanup(); resolve(dlg.returnValue === 'ok' ? 'ok' : 'cancel'); };
      function cleanup() {
        $('confirmCancel').textContent = 'Cancel';
        $('confirmAlt').removeEventListener('click', onAlt);
        dlg.removeEventListener('close', onClose);
      }
      $('confirmAlt').addEventListener('click', onAlt);
      dlg.addEventListener('close', onClose);
      dlg.returnValue = '';
      dlg.showModal();
    });
  }

  function download(name, text, type) {
    var blob = new Blob([text], { type: type || 'text/plain' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  }

  /* ---------------------------------------------------------- derived */
  function order() { return RL.computeOrder(S); }

  function subfoldersShown() { return !RL.hasSubfolders(S.programs) || S.showSubfolders; }

  function orderVisible(n) {
    var p = S.byName[n];
    return S.chips[p.class] !== false && RL.railVisible(p, '', subfoldersShown());
  }

  function runOrder() {
    return order().filter(function (n) { return S.selected[n] && orderVisible(n); });
  }

  function statusOf(name) {
    var st = RL.statusInfo(S.byName[name], S.runRows[name], isRunning());
    return st.cls;
  }

  function isRunning() { return !!(S.run && (S.run.status === 'queued' || S.run.status === 'running')); }

  /* ------------------------------------------------------------ study */
  function openStudy(root, name, opts) {
    root = String(root || '').trim();
    if (!root) return Promise.resolve();
    var showLoading = opts && opts.showLoading, pending = true, shown = false, percent = 1, logsPercent;
    var hadStudy = !!S.root, loadingTimer, scanProgress;
    var scannedRoot;
    function restoreStudyDisplay() {
      if (shown) {
        if (hadStudy) renderRail();
        else { $('emptyState').hidden = false; $('appFrame').hidden = true; }
      }
      updateRunState();
    }
    if (root !== S.root) {
      $('btnStudyMenu').classList.add('is-loading');
      $('btnStudyMenu').disabled = true;
      $('navLabel').setAttribute('aria-busy', 'true');
    }
    if (showLoading) {
      scanProgress = function (e) {
        if (!pending) return;
        var progress = e.detail || {};
        percent = Number(progress.total) > 0 && Number(progress.done) >= Number(progress.total) ? 100 : Math.max(percent, U.scanPercent(progress.done, progress.total));
        if (progress.logsTotal !== undefined) {
          var next = U.logScanPercent(progress.logsDone, progress.logsTotal);
          logsPercent = next === 'none' || logsPercent === undefined || logsPercent === 'none' ? next : Math.max(logsPercent, next);
        }
        if (shown) $('railTree').innerHTML = U.loadingProgramsHtml(percent, logsPercent);
      };
      window.addEventListener('bs-scan-progress', scanProgress);
      loadingTimer = setTimeout(function () {
        if (!pending) return;
        shown = true;
        $('emptyState').hidden = true;
        $('appFrame').hidden = false;
        $('railTree').innerHTML = U.loadingProgramsHtml(percent, logsPercent);
      }, 250);
    }
    $('runState').textContent = 'scanning…';
    var body = { root: root };
    if (name) body.name = name;
    return api('POST', '/api/scan', body).then(function (scan) {
      pending = false;
      if (opts && opts.cancelled && opts.cancelled()) {
        restoreStudyDisplay();
        return false;
      }
      scannedRoot = scan.root;
      if (shown) $('railTree').innerHTML = U.loadingProgramsHtml(100, logsPercent === undefined || logsPercent === 'none' ? logsPercent : 100);
      var switched = S.root !== scan.root;
      var keepSelection = switched ? null : Object.assign({}, S.selected);
      if (switched) {
        S.run = null;
        S.runRows = {};
        S.runs = [];
        S.historySel = null;
        S.runPending = false;
        S.runDoneUntil = 0;
        clearTimeout(S.runDoneTimer);
        clearTimeout(S.polling);
        S.runMonitor = null;
      }
      S.root = scan.root;
      if (switched) restoreRunOptions();
      S.name = scan.name;
      S.recent = [{ root: scan.root, name: scan.name }].concat((S.recent || []).filter(function (s) { return s.root !== scan.root; }));
      S.language = scan.language || 'sas';
      S.programs = scan.programs;
      S.byName = {};
      scan.programs.forEach(function (p) { S.byName[p.name] = p; });
      S.selected = {};
      S.linked = {};
      scan.programs.forEach(function (p) { S.selected[p.name] = keepSelection ? keepSelection[p.name] !== false : true; });
      if (!S.byName[S.focus]) S.focus = null;
      S.depsFocus = null;
      S.logDrill = null; S.logSummaryToken += 1;
      try { localStorage.setItem(lastStudyKey(), S.root); } catch (e) { /* storage unavailable */ }
      $('emptyState').hidden = true;
      $('appFrame').hidden = false;
      $('btnSchedule').disabled = false;
      $('phoneSchedule').disabled = false;
      $('folderPath').hidden = false;
      $('folderPath').textContent = S.root;
      document.title = 'Batch Studio - ' + S.name;
      return shown ? Promise.all([loadPlan(), new Promise(function (resolve) { setTimeout(resolve, 600); })]) : loadPlan();
    }).then(function (opened) {
      if (opened === false) return false;
      renderAll();
      $('navLabel').textContent = S.name;
      $('navLabel').classList.remove('is-empty');
      $('navLabel').title = S.root;
      loadSchedules();
      loadRuns(true);
      if (S.serverOs) checkRunScript();
      if (S.plan && S.plan.cycles.length) {
        banner(S.plan.cycles.length + ' dependency cycle(s): ' + S.plan.cycles.map(function (c) { return c.join(' ↔ '); }).join('; ') +
          '. Each cycle runs as a block in name order.', 'warn');
      }
      return true;
    }).catch(function (err) {
      pending = false;
      if (scannedRoot !== undefined && S.root === scannedRoot) {
        $('navLabel').textContent = S.name;
        $('navLabel').classList.remove('is-empty');
        $('navLabel').title = S.root;
      }
      restoreStudyDisplay();
      if (opts && opts.onError) opts.onError(err);
      else toast('Could not open study: ' + err.message, 'err', 6000);
      return false;
    }).finally(function () {
      $('btnStudyMenu').classList.remove('is-loading');
      $('btnStudyMenu').disabled = false;
      $('navLabel').removeAttribute('aria-busy');
      if (showLoading) {
        clearTimeout(loadingTimer);
        window.removeEventListener('bs-scan-progress', scanProgress);
      }
    });
  }

  // Copies of Batch Studio share localhost storage, so each remembers its own last study by its sample folder.
  function lastStudyKey() { return LS_STUDY + ':' + (S.sampleRoot || ''); }

  function runOptionsKey() { return lastStudyKey() + ':run-options:' + S.root; }

  function saveRunOptions() {
    if (!S.root) return;
    try {
      localStorage.setItem(runOptionsKey(), JSON.stringify({
        executionMode: S.execMode, maxWorkers: +$('optWorkers').value,
        failurePolicy: $('optPolicy').value, productionOnly: $('optProduction').checked
      }));
    } catch (e) { /* storage unavailable */ }
  }

  function restoreRunOptions() {
    var options;
    try { options = JSON.parse(localStorage.getItem(runOptionsKey())) || {}; } catch (e) { options = {}; }
    function restoreSelect(id, value, fallback) {
      var control = $(id), text = String(value);
      control.value = Array.from(control.options || []).some(function (option) { return option.value === text; }) ? text : fallback;
    }
    S.execMode = options.executionMode === 'waves' ? 'waves' : 'sequential';
    restoreSelect('optWorkers', options.maxWorkers, '2');
    restoreSelect('optPolicy', options.failurePolicy, 'skip-dependents');
    $('optProduction').checked = options.productionOnly === true;
    $('optDeleteLogs').checked = false;
  }

  function loadPlan() {
    return api('POST', '/api/plan', { root: S.root, orderMode: 'dependency' }).then(function (plan) {
      S.plan = plan;
      if (S.mode === 'manual' && !S.manualOrder.length) S.manualOrder = plan.order.slice();
      updateRunState();
    });
  }

  function refreshStudy() {
    var button = $('btnRefreshStudy');
    if (!S.root || button.classList.contains('is-busy')) return Promise.resolve();
    var before = S.programs.map(function (p) { return p.name; });
    button.disabled = true;
    button.classList.add('is-busy');
    return openStudy(S.root).then(function (opened) {
      if (opened === false) return;
      if (S.tab === 'log') {
        S.logFor = null;
        if (S.focus) openLog(S.focus, null, { keepScroll: true });
        else {
          S.logModel = null;
          $('logCounts').innerHTML = '';
          $('logMeta').textContent = '';
          $('logView').innerHTML = '<div class="grid-empty">Select a program to see its log.</div>';
          updateLogNav();
        }
      }
      var after = S.programs.map(function (p) { return p.name; });
      var added = after.filter(function (name) { return before.indexOf(name) < 0; }).length;
      var removed = before.filter(function (name) { return after.indexOf(name) < 0; }).length;
      toast('Refreshed: ' + after.length + ' programs' + (added ? ', +' + added + ' new' : '') +
        (removed ? ', \u2212' + removed + ' removed' : ''));
    }).finally(function () {
      button.disabled = false;
      button.classList.remove('is-busy');
    });
  }

  /* ------------------------------------------------------------ render */
  function renderAll() {
    renderChips();
    renderRail();
    renderOrder();
    renderWorkHead();
    renderCards();
    if (S.tab === 'deps') renderGraph();
  }

  function renderChips() {
    var present = {};
    S.programs.forEach(function (p) { present[p.class] = (present[p.class] || 0) + 1; });
    $('classChips').innerHTML = U.CLASSES.filter(function (c) { return present[c]; }).map(function (c) {
      var on = S.chips[c] !== false;
      return '<button type="button" class="chip bs-class-chip' + (on ? '' : ' is-off') + '" data-chip="' + c + '" aria-pressed="' + on +
        '"><span class="bs-dot bs-dot-' + c + '"></span>' + U.CLASS_LABEL[c] + ' <span class="bs-muted">' + present[c] + '</span></button>';
    }).join('');
  }

  function renderRail() {
    var filter = S.railFilter.toLowerCase();
    var hasSubfolders = RL.hasSubfolders(S.programs);
    var showSubfolders = subfoldersShown();
    $('subfolderRow').hidden = !hasSubfolders;
    $('btnSubfolders').setAttribute('aria-checked', String(showSubfolders));
    $('btnSubfolders').classList.toggle('is-on', showSubfolders);
    $('subfoldersText').textContent = showSubfolders ? 'Show' : 'Hide';
    var groups = {};
    order().forEach(function (n) {
      var p = S.byName[n];
      if (!RL.railVisible(p, filter, showSubfolders)) return;
      (groups[p.class] = groups[p.class] || []).push(n);
    });
    var html = U.CLASSES.filter(function (c) { return groups[c]; }).map(function (c) {
      var collapsed = S['collapsed_' + c];
      return '<button type="button" class="rail-group' + (collapsed ? ' is-collapsed' : '') + '" data-group="' + c + '" aria-expanded="' + !collapsed + '">' +
        '<span class="rail-group-chevron">▾</span><span class="rail-group-name">' + U.CLASS_LABEL[c] + '</span>' +
        '<span class="rail-group-count mono">' + groups[c].length + '</span></button>' +
        (collapsed ? '' : groups[c].map(function (n) {
          var p = S.byName[n];
          var st = statusOf(n);
          var counts = RL.railCounts(p, S.runRows[n]);
          var group = S.plan ? S.plan.waveOf[n] : 0;
          var dot = st === 'error' ? ' error' : st === 'warning' ? ' warning' : st === 'none' || st === 'idle' || st === 'skipped' || st === 'cancelled' ? ' bs-dot-none' : st === 'running' ? ' bs-dot-running' : '';
          var off = S.chips[c] === false;
          return '<div class="rail-item' + (S.focus === n ? ' is-selected' : '') + (off ? ' is-run-excluded' : '') +
            '" data-name="' + U.esc(n) + '" role="button" tabindex="0"' +
            (off ? ' title="Not in the run: ' + U.esc(U.CLASS_LABEL[c]) + ' is switched off"' : '') + '>' +
            '<input type="checkbox" class="rail-check" data-check="' + U.esc(n) + '"' + (S.selected[n] ? ' checked' : '') + ' aria-label="Include ' + U.esc(n) + '">' + RL.linkIcon(n, S.selected, S.linked) +
            '<span class="rail-dot' + dot + '" title="' + U.esc(RL.statusInfo(p, S.runRows[n], isRunning()).label) + '"></span>' +
            '<span class="rail-item-body"><span class="rail-name-line"><span class="rail-number mono" title="' + U.esc(n) + '">' + U.esc(U.baseName(n)) + '</span>' + RL.changeBadgeHtml(p.change) + '</span>' +
            '<span class="rail-program">' + U.esc(p.domainGroup || p.folder) + '</span></span>' +
            RL.railMetaHtml(counts, group) + '</div>';
        }).join(''));
    }).join('');
    var noTopPrograms = !showSubfolders && !S.programs.some(function (p) { return RL.railVisible(p, '', false); });
    $('railTree').innerHTML = html || '<div class="rail-empty">' + (!S.programs.length ? U.esc(noProgramsText())
      : noTopPrograms ? 'No programs in the top folder.' : 'No programs match.') + '</div>';
    $('statPrograms').textContent = S.programs.length;
    $('statStale').textContent = S.plan ? S.plan.stale.length : 0;
    $('statFailed').textContent = S.programs.filter(function (p) { return statusOf(p.name) === 'error'; }).length;
    var all = S.programs.length && S.programs.every(function (p) { return S.selected[p.name]; });
    $('btnSelectAll').textContent = all ? 'Select None' : 'Select All';
    $('btnSelectAll').setAttribute('aria-pressed', String(!!all));
  }

  function noProgramsText() {
    var label = { sas: 'SAS', r: 'R', python: 'Python' }[S.language] || 'SAS';
    return 'No ' + label + ' programs in this folder. To list another language, change it in ⋯ → Settings.';
  }

  function updateRunOptions() {
    var busy = isRunning() || S.runPending;
    document.querySelectorAll('#runBar [data-mode]').forEach(function (button) { button.disabled = busy; });
    ['optPolicy', 'optProduction', 'optDeleteLogs'].forEach(function (id) { $(id).disabled = busy; });
    $('optWorkers').disabled = busy || S.execMode !== 'waves';
    $('runBar').title = busy ? 'These apply to the next run' : '';
  }

  function syncExecutionMode() {
    document.querySelectorAll('.bs-mode-seg .seg-btn').forEach(function (button) {
      var selected = button.getAttribute('data-mode') === S.execMode;
      button.classList.toggle('is-on', selected);
      button.setAttribute('aria-checked', String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
  }

  function renderOrder() {
    syncExecutionMode();
    updateRunOptions();
    if (!S.plan) return;
    var ord = order();
    $('runTable').innerHTML = RL.renderTable({
      order: ord, byName: S.byName, selected: S.selected, linked: S.linked, runRows: S.runRows, activeRun: isRunning(), focus: S.focus, mode: S.mode,
      waveOf: S.plan.waveOf, edges: S.plan.edges, cycles: S.plan.cycles, chips: S.chips, showSubfolders: subfoldersShown(),
      emptyText: S.programs.length ? '' : noProgramsText()
    });
    var orderItem = document.querySelector('#orderMenu [data-order="' + S.mode + '"]');
    $('orderModeLabel').textContent = orderItem ? orderItem.querySelector('.menu-label').textContent : 'Custom order';
    $('btnOrderMode').querySelector('.menu-icon').innerHTML = orderItem ? orderItem.querySelector('.menu-icon').innerHTML : '';
    document.querySelectorAll('#orderMenu [data-order]').forEach(function (b) {
      b.setAttribute('aria-checked', String(b.getAttribute('data-order') === S.mode));
    });
    var inRun = runOrder();
    $('selectionCount').textContent = inRun.length + ' of ' + S.programs.length + ' selected';
    var canMove = !!S.focus && !isRunning();
    $('btnUp').disabled = !canMove;
    $('btnDown').disabled = !canMove;
    var bad = RL.violations(inRun, S.plan.edges, S.plan.cycles);
    $('btnFixOrder').hidden = !bad.length;
    var notices = [];
    if (bad.length) {
      notices.push('<div class="dialog-warn bs-notice">' + U.plural(bad.length, 'program') + ' would run before data it reads is written (' +
        bad.slice(0, 3).map(function (v) { return U.esc(v.consumer + ' before ' + v.producer); }).join(', ') + (bad.length > 3 ? ', …' : '') +
        '). Use <strong>Fix order</strong>, or confirm when you run.</div>');
    }
    var sel = {};
    inRun.forEach(function (n) { sel[n] = true; });
    var missing = RL.missingProducers(sel, S.plan.edges, S.plan.order);
    if (missing.length && inRun.length) {
      notices.push('<div class="banner banner-warn bs-notice"><span class="banner-text">' + U.plural(missing.length, 'upstream program') +
        ' not selected (' + U.esc(missing.slice(0, 4).join(', ')) + (missing.length > 4 ? ', …' : '') +
        ') — their datasets will be used as they are on disk.</span><span class="banner-actions"><button type="button" class="btn btn-xs" id="btnAddUpstream">Add them</button></span></div>');
    }
    $('orderNotices').innerHTML = notices.join('');
    var addBtn = $('btnAddUpstream');
    if (addBtn) addBtn.addEventListener('click', function () { S.linked = {}; missing.forEach(function (n) { S.selected[n] = true; S.chips[S.byName[n].class] = true; }); renderAll(); });
    var busy = isRunning() || S.runPending;
    var done = !busy && S.runDoneUntil > Date.now();
    var percent = S.runPending ? 1 : U.runPercent(S.run && S.run.summary, S.run && S.run.status);
    var runLabel = 'Run ' + U.plural(inRun.length, 'program');
    ['btnRun', 'btnRunBar'].forEach(function (id) {
      var button = $(id);
      button.disabled = !inRun.length || busy || done;
      if (busy || done) button.innerHTML = U.runButtonHtml(done ? 100 : percent, busy);
      else button.textContent = runLabel;
      button.setAttribute('aria-label', busy ? 'Running, ' + percent + '% complete' : done ? 'Run complete, 100%' : runLabel);
      button.setAttribute('aria-busy', String(!!busy));
    });
    $('btnCancelRun').hidden = !isRunning();
  }

  function renderWorkHead() {
    $('workEyebrow').textContent = '\u200e' + S.root + '\u200e';
    $('workEyebrow').title = S.root;
    $('workStudyName').textContent = S.name || U.baseName(S.root);
    $('workStudyName').title = S.root;
    var p = S.focus && S.byName[S.focus];
    var showProgram = p && (S.tab === 'program' || S.tab === 'log');
    $('workTitle').hidden = !showProgram;
    if (showProgram) $('workTitle').textContent = p.name;
    var chips = [];
    if (showProgram) {
      chips.push('<span class="chip"><span class="bs-dot bs-dot-' + p.class + '"></span>' + U.CLASS_LABEL[p.class] + '</span>');
      chips.push('<span class="chip">group ' + S.plan.waveOf[p.name] + '</span>');
      if (p.domainGroup) chips.push('<span class="chip">' + U.esc(p.domainGroup) + '</span>');
      chips.push('<span class="chip">log: ' + U.esc(p.log.state) + '</span>');
    } else if (S.plan) {
      chips.push('<span class="chip">' + U.plural(S.programs.length, 'program') + '</span>');
      chips.push('<span class="chip">' + U.plural(S.plan.waves.length, 'group') + '</span>');
      chips.push('<span class="chip">' + U.plural(S.plan.edges.length, 'dependency', 'dependencies') + '</span>');
      if (S.plan.stale.length) chips.push('<span class="chip">' + S.plan.stale.length + ' out of date</span>');
    }
    $('workMeta').innerHTML = chips.join('');
    $('refreshStudyActions').hidden = !S.root;
    $('workActions').hidden = !p;
  }

  function renderCards() {
    var p = S.focus && S.byName[S.focus];
    if (!p) {
      $('summaryBadge').textContent = 'no program';
      $('summaryBadge').className = 'ctx-badge';
      $('summaryLines').innerHTML = '<div><dd class="none">Select a program to see where its data comes from and goes.</dd></div>';
      $('issuesBadge').textContent = '—';
      $('issuesBadge').className = 'ctx-badge mono';
      $('issueList').innerHTML = '<li class="issue-empty">No program selected.</li>';
      $('depsBadge').textContent = '—';
      $('depsLines').innerHTML = '';
    } else {
      $('summaryBadge').textContent = U.CLASS_LABEL[p.class];
      $('summaryBadge').className = 'ctx-badge';
      var folder = U.dirName(p.path) || S.root || p.folder || '—';
      var lines = [
        ['program', U.esc(p.name), 'mono'], ['folder', '<span title="' + U.esc(folder) + '">' + U.esc(folder) + '</span>', 'mono'],
        ['class', U.CLASS_LABEL[p.class] + ' <span class="bs-muted">(' + U.esc(p.classSource) + ')</span>', ''],
        ['category', U.esc(p.domainGroup || '—'), ''], ['group', String(S.plan.waveOf[p.name]), 'mono'],
        ['log', U.esc(p.log.state) + (p.log.modifiedAt ? ' · ' + U.esc(U.shortTime(p.log.modifiedAt)) : ''), 'mono']
      ];
      if (p.warnings.length) lines.push(['notes', U.esc(p.warnings.slice(0, 3).join(' · ')), '']);
      $('summaryLines').innerHTML = lines.map(function (l) { return '<div><dt>' + l[0] + '</dt><dd class="' + l[2] + '">' + l[1] + '</dd></div>'; }).join('');
      var ups = RL.directProducers(p.name, S.plan.edges);
      var downs = S.plan.edges.filter(function (e) { return e.producer === p.name; }).map(function (e) { return e.consumer; });
      $('depsBadge').textContent = ups.length + ' ↑ · ' + downs.length + ' ↓';
      var link = function (n) { return '<button type="button" class="bs-link mono" data-focus="' + U.esc(n) + '">' + U.esc(n) + '</button>'; };
      $('depsLines').innerHTML =
        '<div><dt>reads</dt><dd class="mono">' + (p.reads.map(function (r) { return U.fileIconHtml(U.fileKind(r.label)) + ' ' + U.esc(r.label) + (r.source === 'source' ? '*' : ''); }).join(', ') || '<span class="none">—</span>') + '</dd></div>' +
        '<div><dt>writes</dt><dd class="mono">' + (p.writes.map(function (r) { return U.fileIconHtml(U.fileKind(r.label)) + ' ' + U.esc(r.label); }).join(', ') || '<span class="none">—</span>') + '</dd></div>' +
        '<div><dt>after</dt><dd>' + (ups.map(link).join(', ') || '<span class="none">nothing upstream</span>') + '</dd></div>' +
        '<div><dt>before</dt><dd>' + (downs.map(link).join(', ') || '<span class="none">nothing downstream</span>') + '</dd></div>' +
        (S.plan.externalInputs[p.name] ? '<div><dt>external</dt><dd class="mono">' + U.esc(S.plan.externalInputs[p.name].join(', ')) + '</dd></div>' : '') +
        '<div><dd class="bs-muted bs-small">* from the program source only (no log line)</dd></div>';
      loadIssues(p);
    }
    renderLastRunCard();
  }

  function loadIssues(p) {
    var badge = $('issuesBadge');
    if (!p.log.path) {
      badge.textContent = 'no log';
      badge.className = 'ctx-badge mono';
      $('issueList').innerHTML = '<li class="issue-empty">This program has no log yet.</li>';
      return;
    }
    api('GET', '/api/log?path=' + q(p.log.path) + '&tail=1').then(function (payload) {
      if (S.focus !== p.name) return;
      var a = payload.actionable;
      badge.textContent = a.errors + ' E · ' + a.warnings + ' W · ' + payload.counts.notable + ' N';
      badge.className = 'ctx-badge mono ' + (a.errors ? 'error' : a.warnings ? 'warning' : 'ok');
      var items = payload.issues.slice(0, 3).map(function (i) {
        var cls = i.kind === 'error' ? 'err' : i.kind === 'warning' ? 'warn' : 'bs-notable';
        return '<li class="' + cls + ' clickable" data-issue-line="' + i.line + '"><button type="button" class="bs-link">' + U.esc(i.text.replace(/^\d+\s+/, '').slice(0, 140)) +
          '<span class="where">line ' + i.line + (i.criterion ? ' · ' + i.criterion + ' ' + U.esc(i.condition) : '') + '</span></button></li>';
      });
      if (payload.issues.length > 3) items.push('<li class="issue-empty">+' + (payload.issues.length - 3) + ' more in the Log tab</li>');
      $('issueList').innerHTML = items.join('') || '<li class="issue-empty">Clean log.</li>';
    }).catch(function () {
      $('issueList').innerHTML = '<li class="issue-empty">Could not read the log.</li>';
    });
  }

  function renderLastRunCard() {
    var r = S.run || S.runs[0];
    if (!r) {
      $('lastRunBadge').textContent = '—';
      $('lastRunLines').innerHTML = '<div><dd class="none">No runs yet.</dd></div>';
      return;
    }
    var s = r.summary || {};
    $('lastRunBadge').textContent = r.status;
    $('lastRunBadge').className = 'ctx-badge mono ' + (s.errors ? 'error' : (s.skipped || r.status === 'cancelled') ? 'warning' : r.status === 'finished' ? 'ok' : '');
    $('lastRunLines').innerHTML =
      '<div><dt>when</dt><dd class="mono">' + U.esc(U.shortTime(r.startedAt || r.createdAt)) + '</dd></div>' +
      '<div><dt>result</dt><dd>' + (s.ran || 0) + ' ran · ' + U.plural(s.errors || 0, 'error') + ' · ' + (s.skipped || 0) + ' skipped</dd></div>' +
      '<div><dt>mode</dt><dd class="mono">' + U.esc(U.modeLabel((r.options || {}).executionMode)) + '</dd></div>';
  }

  function updateRunState() {
    var el = $('runState');
    if (isRunning()) {
      var s = S.run.summary || {};
      el.textContent = 'running ' + (s.finished || 0) + '/' + (s.total || 0) + ' \u00b7 ' + U.runPercent(s, S.run.status) + '%';
      el.className = 'save-state mono offline';
    } else if (S.run || S.runs[0]) {
      var r = S.run || S.runs[0];
      var bad = (r.summary || {}).errors;
      el.textContent = 'last run ' + (bad ? U.plural(bad, 'error') : r.status === 'cancelled' ? 'cancelled' : 'ok');
      el.className = 'save-state mono ' + (bad || r.status === 'cancelled' ? 'dirty' : 'clean');
    } else {
      el.textContent = S.root ? U.plural(S.programs.length, 'program') : 'no study';
      el.className = 'save-state mono';
    }
  }

  /* -------------------------------------------------------------- tabs */
  function setTab(tab) {
    S.tab = tab;
    document.querySelectorAll('#tabs .seg-btn').forEach(function (b) {
      var on = b.getAttribute('data-tab') === tab;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-selected', String(on));
    });
    document.querySelectorAll('.tab-panel').forEach(function (p) { p.classList.toggle('is-on', p.getAttribute('data-panel') === tab); });
    renderWorkHead();
    if (tab === 'deps') { S.depsFocus = null; renderGraph(); }
    if (tab === 'order' && S.focus) scrollOrderTo(S.focus);
    if (tab === 'history') renderHistory();
    if (tab === 'program' && S.focus && (!S.programPayload || S.programPayload.name !== S.focus)) openProgram(S.focus);
    if (tab === 'log') showLogTab();
  }

  function scrollOrderTo(name, block, focusRow) {
    if (S.tab !== 'order') return;
    var row = document.querySelector('#runTable tr[data-name="' + CSS.escape(name) + '"]');
    if (row) {
      if (focusRow) row.focus({ preventScroll: true });
      row.scrollIntoView({ block: block || 'nearest' });
    }
  }

  function focus(name, opts) {
    if (!S.byName[name]) return;
    S.focus = name;
    renderRail();
    renderOrder();
    renderWorkHead();
    renderCards();
    if (S.tab === 'deps') renderGraph();
    if (S.tab === 'program') openProgram(name);
    if (S.tab === 'log') { if (runOrder().length > 1) S.logDrill = name; showLogTab(opts && opts.kind); }
    document.body.classList.remove('rail-open');
    scrollOrderTo(name, opts && opts.center ? 'center' : 'nearest', opts && opts.focusRow);
  }

  /* ----------------------------------------------------------- program */
  function openProgram(name) {
    var p = S.byName[name];
    if (!p) return;
    $('programStatus').textContent = 'Loading ' + name + '…';
    api('GET', '/api/program?path=' + q(p.path) + '&root=' + q(S.root)).then(function (payload) {
      clearProgramSearchMark();
      S.programPayload = payload;
      $('programView').innerHTML = PG.render(payload);
      if (!$('programSearch').hidden) programSearch(0);
      var writes = payload.io.filter(function (i) { return i.kind === 'write'; }).length;
      var reads = payload.io.filter(function (i) { return i.kind === 'read'; }).length;
      $('programStatus').innerHTML = '<span class="mono">' + U.esc(p.path) + '</span> · ▲ ' + writes + ' write · ▼ ' + reads + ' read · log ' + U.esc(payload.logState);
      if (S.split) renderSplitLog();
    }).catch(function (err) { $('programStatus').textContent = 'Could not read program: ' + err.message; });
  }

  function renderSplitLog() {
    var p = S.byName[S.focus];
    var el = $('splitLogView');
    if (!p || !p.log.path) { el.innerHTML = '<div class="grid-empty">No log for this program.</div>'; return; }
    api('GET', '/api/log?path=' + q(p.log.path)).then(function (payload) {
      var model = LV.create(payload);
      el.innerHTML = model.renderHtml({ idPrefix: 'S' });
    }).catch(function (err) { el.textContent = 'Could not read log: ' + err.message; });
  }

  var programSearchHits = [], programSearchIndex = -1, programSearchHit = null;

  function clearProgramSearchMark() {
    if (!programSearchHit) return;
    programSearchHit.code.innerHTML = programSearchHit.original;
    programSearchHit.line.classList.remove('is-target');
    programSearchHit = null;
  }

  function markProgramText(code, query) {
    var pattern = new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
    var matches = Array.from(code.textContent.matchAll(pattern));
    var walker = document.createTreeWalker(code, NodeFilter.SHOW_TEXT);
    var nodes = [], offset = 0, index = 0;
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(function (node) {
      var text = node.nodeValue, end = offset + text.length;
      if (index < matches.length && matches[index].index < end) {
        var fragment = document.createDocumentFragment(), cursor = 0;
        while (index < matches.length && matches[index].index < end) {
          var match = matches[index];
          var start = Math.max(0, match.index - offset);
          var stop = Math.min(text.length, match.index + match[0].length - offset);
          var mark = document.createElement('mark');
          mark.className = 'log-hit';
          mark.textContent = text.slice(start, stop);
          fragment.append(text.slice(cursor, start), mark);
          cursor = stop;
          if (match.index + match[0].length > end) break;
          index += 1;
        }
        fragment.append(text.slice(cursor));
        node.replaceWith(fragment);
      }
      offset = end;
    });
  }

  function programSearch(dir) {
    var query = $('programSearchInput').value;
    clearProgramSearchMark();
    if (dir === 0) {
      programSearchHits = S.programPayload ? PG.searchLines(S.programPayload.text, query) : [];
      programSearchIndex = programSearchHits.length ? 0 : -1;
    } else if (programSearchHits.length) {
      programSearchIndex = (programSearchIndex + dir + programSearchHits.length) % programSearchHits.length;
    }
    $('programSearchCounter').textContent = !query ? '' : programSearchHits.length
      ? (programSearchIndex + 1) + ' of ' + programSearchHits.length : 'No results';
    var line = programSearchIndex >= 0 && $('P' + programSearchHits[programSearchIndex]);
    var code = line && line.querySelector('.pt');
    if (!code) return;
    programSearchHit = { line: line, code: code, original: code.innerHTML };
    markProgramText(code, query);
    line.classList.add('is-target');
    line.scrollIntoView({ block: 'center' });
  }

  function openProgramSearch() {
    $('programSearch').hidden = false;
    $('btnProgramSearch').setAttribute('aria-expanded', 'true');
    $('programSearchInput').focus();
  }

  function closeProgramSearch() {
    clearProgramSearchMark();
    programSearchHits = [];
    programSearchIndex = -1;
    $('programSearch').hidden = true;
    $('programSearchInput').value = '';
    $('programSearchCounter').textContent = '';
    $('btnProgramSearch').setAttribute('aria-expanded', 'false');
    $('btnProgramSearch').focus();
  }

  /* --------------------------------------------------------------- log */
  function showLogTab(kind) {
    var names = runOrder(), summary = names.length > 1 && !S.logDrill;
    var panel = $('logSummary');
    if (!panel) { panel = document.createElement('div'); panel.id = 'logSummary'; panel.className = 'log-summary'; $('logPanel').appendChild(panel); }
    var head = document.querySelector('#logPanel .bs-log-head');
    head.hidden = summary;
    ['logNav', 'logView'].forEach(function (id) { $(id).hidden = summary; });
    $('logSearch').hidden = true;
    panel.hidden = !summary;
    var back = $('btnLogSummaryBack');
    if (back) back.hidden = summary || names.length <= 1;
    if (summary) {
      S.logFor = null; clearTimeout(S.logTail);
      return renderLogSummary(names);
    }
    S.logSummaryToken = (S.logSummaryToken || 0) + 1;
    BSCharts.destroyIn(panel);
    if (names.length > 1 && S.logDrill) {
      if (!back) {
        back = document.createElement('button'); back.id = 'btnLogSummaryBack'; back.type = 'button'; back.className = 'btn btn-xs';
        back.addEventListener('click', function () { S.logDrill = null; showLogTab(); }); head.prepend(back);
      }
      back.hidden = false; back.textContent = '‹ Summary (' + names.length + ' programs)';
    }
    var name = S.logDrill || (names.length === 1 ? names[0] : S.focus);
    if (name) return openLog(name, kind);
  }

  function logExportButtonHtml(ready) {
    return '<button type="button" class="excel-compact" data-export-xlsx="log" title="Download Excel (.xlsx)" aria-label="Download Excel"' + (ready ? '' : ' disabled') + '>' +
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/></svg><span>Excel</span></button>';
  }

  var logIssuesSearchTimer = null;

  function renderLogIssues() {
    var table = $('logIssuesTable');
    if (!table) return;
    var result = LV.issuesTableHtml(S.logIssueRows || [], { query: S.logIssuesQuery });
    table.innerHTML = result.html;
    $('logIssuesCounter').textContent = result.matched.toLocaleString('en-US') + ' of ' + result.total.toLocaleString('en-US') + ' issues';
  }

  function toggleLogIssuesSearch(open) {
    var bar = $('logIssuesSearch');
    if (!bar) return;
    S.logIssuesSearchOpen = open === undefined ? !S.logIssuesSearchOpen : open;
    bar.hidden = !S.logIssuesSearchOpen;
    $('btnLogIssuesSearch').setAttribute('aria-expanded', String(S.logIssuesSearchOpen));
    if (S.logIssuesSearchOpen) $('logIssuesSearchInput').focus();
    else {
      clearTimeout(logIssuesSearchTimer);
      S.logIssuesQuery = '';
      $('logIssuesSearchInput').value = '';
      renderLogIssues();
    }
  }

  function setLogIssuesExpanded(on) {
    var card = $('logIssuesCard');
    if (!card) return;
    S.logIssuesExpanded = on;
    card.classList.toggle('is-expanded', on);
    var button = $('btnLogIssuesExpand');
    button.setAttribute('aria-pressed', String(on));
    button.setAttribute('aria-label', on ? 'Restore issues' : 'Expand issues');
    button.title = on ? 'Restore issues' : 'Expand issues';
  }

  function renderLogSummary(names) {
    var token = S.logSummaryToken = (S.logSummaryToken || 0) + 1, root = S.root, panel = $('logSummary');
    S.logSummaryCache = S.logSummaryCache || {};
    S.logSummaryData = null;
    S.logIssueRows = [];
    clearTimeout(logIssuesSearchTimer);
    BSCharts.destroyIn(panel);
    panel.innerHTML = '<div class="log-summary-heading">' + logExportButtonHtml(false) + '</div><div role="status"><span class="spinner" aria-hidden="true"></span> Summarizing ' + names.length + ' logs…</div>';
    function current() { return token === S.logSummaryToken && root === S.root && S.tab === 'log'; }
    function batches(items, fn) {
      var results = [], next = 0;
      function worker() {
        if (!current() || next >= items.length) return Promise.resolve();
        var index = next++;
        return Promise.resolve().then(function () { return fn(items[index]); }).then(function (result) { results[index] = result; return worker(); });
      }
      return Promise.all(items.slice(0, 4).map(worker)).then(function () { return results; });
    }
    return batches(names, function (name) {
      var p = S.byName[name], log = p.log || {}, row = S.runRows[name] || {};
      var path = row.logPath || log.path || p.path.replace(/\.(sas|r|py)$/i, '.log');
      var stamp = row.endedAt || log.modifiedAt, key = JSON.stringify([path, stamp]);
      if (stamp && S.logSummaryCache[key]) return { name: name, payload: S.logSummaryCache[key] };
      return api('GET', '/api/log?path=' + q(path)).then(function (payload) {
        if (current() && stamp && row.status !== 'Running') S.logSummaryCache[key] = payload;
        return { name: name, payload: payload };
      });
    }).then(function (entries) {
      if (!current()) return null;
      return batches((S.runs || []).slice(0, 10), function (run) { return api('GET', '/api/runs/' + q(run.runId || run.id)); })
        .then(function (records) { return { entries: entries, summary: BSCharts.summarizeLogs(entries), points: BSCharts.trendPoints(records, names) }; });
    }).then(function (data) {
      if (!data || !current()) return;
      var summary = data.summary, points = data.points;
      S.logIssueRows = BSExport.issueRows(data.entries);
      var tiles = Object.keys(BSCharts.COLORS).map(function (key) {
        return '<div class="log-summary-tile" style="border-color:' + BSCharts.colorOf(key) + '"><span>' + key[0].toUpperCase() + key.slice(1) + '</span><strong>' + summary.totals[key] + '</strong></div>';
      }).join('');
      var rows = summary.rows.map(function (row) {
        function countCell(kind, count) {
          if (!count) return '<td>0</td>';
          return '<td><button type="button" class="bs-count-link mono" data-summary-log="' + U.esc(row.name) +
            '" data-summary-kind="' + kind + '" aria-label="' + U.esc('Open ' + row.name + ' at the first ' + kind + ' (' + count + ')') + '">' + count + '</button></td>';
        }
        return '<tr><th scope="row"><button type="button" class="bs-link mono" data-summary-log="' + U.esc(row.name) + '">' + U.esc(row.name) + '</button></th>' +
          countCell('error', row.errors) + countCell('warning', row.warnings) + countCell('note', row.notes) + '</tr>';
      }).join('');
      function trendLabel(key) {
        if (points[points.length - 1][key] === null || points[points.length - 2][key] === null) return key[0].toUpperCase() + key.slice(1) + ' —';
        var delta = points[points.length - 1][key] - points[points.length - 2][key], dir = BSCharts.direction(points, key);
        return key[0].toUpperCase() + key.slice(1) + ' ' + (dir === 'up' ? '▲ +' : dir === 'down' ? '▼ −' : '→ ') + Math.abs(delta);
      }
      BSCharts.destroyIn(panel);
      panel.innerHTML = '<div class="log-summary-heading"><h2>Log summary · ' + names.length + ' programs</h2>' + logExportButtonHtml(true) + '</div><p>' + summary.missing.length + ' without a log</p><div class="log-summary-tiles">' + tiles + '</div>' +
        '<div class="log-summary-grid"><section><h3>Overall totals</h3><div class="log-summary-chart"><canvas id="logSummaryDonut" role="img" aria-label="Total errors, warnings and notes"></canvas></div></section>' +
        '<section><h3>Per-program counts</h3><div class="log-summary-chart" style="height:' + Math.max(240, summary.rows.length * 22) + 'px"><canvas id="logSummaryBars" role="img" aria-label="Errors, warnings and notes by program"></canvas></div></section></div>' +
        '<table class="log-summary-table"><caption>Per-log issue counts</caption><thead><tr><th scope="col">Program</th><th scope="col">Errors</th><th scope="col">Warnings</th><th scope="col">Notes</th></tr></thead><tbody>' + rows + '</tbody></table>' +
        (points.length >= 2 ? '<h3>Recent run trend</h3><p>' + trendLabel('errors') + ' vs previous run · ' + trendLabel('warnings') + ' · ' + trendLabel('notes') + '</p><div class="log-summary-chart"><canvas id="logSummaryTrend" role="img" aria-label="Error, warning and note counts across recent runs"></canvas></div>' : '<p>Not enough run history for a trend.</p>') +
        '<section class="log-issues-card" id="logIssuesCard" aria-labelledby="logIssuesTitle"><div class="log-issues-head"><h3 id="logIssuesTitle">Issues · ' + S.logIssueRows.length.toLocaleString('en-US') + '</h3><div class="sas-view-controls">' +
        '<button type="button" class="sas-icon-btn" id="btnLogIssuesSearch" aria-label="Search issues" title="Search issues" aria-expanded="false" aria-controls="logIssuesSearch"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6"></circle><path d="m20 20-4.5-4.5"></path></svg></button>' +
        '<button type="button" class="sas-icon-btn" id="btnLogIssuesExpand" aria-label="Expand issues" title="Expand issues" aria-pressed="false"><svg viewBox="0 0 24 24"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"></path></svg></button></div></div>' +
        '<div class="bs-search" id="logIssuesSearch" hidden><input type="search" class="mini-search" id="logIssuesSearchInput" aria-label="Search issues" placeholder="Search issues"><span class="bs-counter mono" id="logIssuesCounter" role="status" aria-live="polite"></span></div>' +
        '<div id="logIssuesTable" class="log-issues-scroll" tabindex="0" role="region" aria-label="Log issues"></div></section>';
      $('logIssuesSearchInput').value = S.logIssuesQuery || '';
      $('logIssuesSearch').hidden = !S.logIssuesSearchOpen;
      $('btnLogIssuesSearch').setAttribute('aria-expanded', String(!!S.logIssuesSearchOpen));
      $('btnLogIssuesSearch').addEventListener('click', function () { toggleLogIssuesSearch(); });
      $('btnLogIssuesExpand').addEventListener('click', function () { setLogIssuesExpanded(!S.logIssuesExpanded); });
      $('logIssuesSearchInput').addEventListener('input', function () {
        clearTimeout(logIssuesSearchTimer);
        S.logIssuesQuery = this.value;
        logIssuesSearchTimer = setTimeout(function () { if (current()) renderLogIssues(); }, 150);
      });
      renderLogIssues();
      setLogIssuesExpanded(!!S.logIssuesExpanded);
      panel.querySelectorAll('[data-summary-log]').forEach(function (button) { button.addEventListener('click', function () { drillLog(button.getAttribute('data-summary-log'), button.getAttribute('data-summary-kind') || undefined); }); });
      BSCharts.mount($('logSummaryDonut'), BSCharts.donutConfig(summary.totals));
      var bars = BSCharts.stackedBarConfig(summary.rows);
      bars.options.onClick = function (event, items) { if (items.length) drillLog(summary.rows[items[0].index].name); };
      BSCharts.mount($('logSummaryBars'), bars);
      if (points.length >= 2) BSCharts.mount($('logSummaryTrend'), BSCharts.trendConfig(points));
      S.logSummaryData = { root: root, names: names.slice(), entries: data.entries, summary: summary, points: points };
    }).catch(function (err) {
      if (current()) { BSCharts.destroyIn(panel); panel.innerHTML = '<div class="grid-empty">Could not summarize logs: ' + U.esc(err.message) + '</div>'; }
    });
  }

  function drillLog(name, kind) {
    S.logDrill = name;
    return showLogTab(kind);
  }

  function exportLogXlsx() {
    var names = runOrder(), summaryMode = names.length > 1 && !S.logDrill;
    var now = new Date(), colors = {}, data;
    ['errors', 'warnings', 'notes'].forEach(function (key) {
      colors[key] = BSCharts.colorOf ? BSCharts.colorOf(key) : BSCharts.COLORS[key];
    });
    if (summaryMode) {
      var snapshot = S.logSummaryData;
      if (!snapshot || snapshot.root !== S.root || JSON.stringify(snapshot.names) !== JSON.stringify(names)) {
        toast('Log summary is still loading.'); return;
      }
      data = { mode: 'summary', study: S.name || S.root, generated: now.toISOString(), entries: snapshot.entries,
        summary: snapshot.summary, points: snapshot.points, colors: colors };
    } else {
      var name = S.logDrill || (names.length === 1 ? names[0] : S.focus);
      if (S.logLoading || !name || name !== S.logFor || !S.logModel || !S.logModel.payload || !S.logModel.payload.found) {
        toast('Log summary is still loading.'); return;
      }
      data = { mode: 'single', name: name, payload: S.logModel.payload, colors: colors };
    }
    try {
      var bytes = BSXlsx.workbook(BSExport.logSheets(data));
      download('Log-' + BSXlsx.fileStamp(now) + '.xlsx', bytes, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
    } catch (err) { toast('Could not export log: ' + err.message, 'err'); }
  }

  function openLog(name, kind, opts) {
    var p = S.byName[name];
    if (!p) return;
    S.logLoading = true;
    var exportButton = $('btnLogExcel');
    if (exportButton) exportButton.disabled = true;
    var scrollTop = opts && opts.keepScroll ? $('logView').scrollTop : null;
    S.logFor = name;
    var path = (S.runRows[name] && S.runRows[name].logPath) || p.log.path || p.path.replace(/\.(sas|r|py)$/i, '.log');
    $('logMeta').textContent = 'loading…';
    var running = S.runRows[name] && S.runRows[name].status === 'Running';
    api('GET', '/api/log?path=' + q(path) + (running ? '&tail=400' : '')).then(function (payload) {
      if (S.logFor !== name) return;
      if (!payload.found) {
        S.logLoading = false;
        S.logModel = null;
        $('logCounts').innerHTML = '';
        $('logView').innerHTML = '<div class="grid-empty">' + U.esc(name) + ' has no log yet. Run it from the Run Order tab.</div>';
        $('logMeta').textContent = '';
        updateLogNav();
        return;
      }
      S.logModel = LV.create(payload);
      S.logLoading = false;
      if (exportButton) exportButton.disabled = false;
      $('logCounts').innerHTML = LV.countsHtml(payload);
      $('logMeta').textContent = U.baseName(payload.logPath) + ' · ' + payload.lineCount.toLocaleString() + ' lines · ' +
        U.shortTime(payload.modifiedAt) + (payload.realTime ? ' · ' + payload.realTime : '') + (payload.tail ? ' · tailing' : '') +
        (payload.truncated ? ' · ' + payload.truncationNote : '');
      var only = $('logOnlyIssues').checked ? 'all' : null;
      S.logModel.onlyIssues(only);
      if ($('logSearchInput').value) runLogSearch(false);
      paintLog(function () {
        if (running) { $('logView').scrollTop = $('logView').scrollHeight; return; }
        if (kind) {
          var n = S.logModel.firstIssue(kind);
          if (n !== null) {
            S.logModel.seek(kind, n);
            scrollToLine(n);
            updateLogNav();
          } else $('logView').scrollTop = 0;
        }
        else if (scrollTop !== null) $('logView').scrollTop = scrollTop;
        else if (location.hash && /^#L\d+$/.test(location.hash)) scrollToLine(+location.hash.slice(2));
      });
      scheduleTail(name, running);
    }).catch(function (err) {
      if (S.logFor !== name) return;
      S.logLoading = true;
      if (exportButton) exportButton.disabled = true;
      $('logMeta').textContent = 'Could not read log: ' + err.message;
    });
  }

  function scheduleTail(name, running) {
    clearTimeout(S.logTail);
    if (!running) return;
    S.logTail = setTimeout(function () {
      if (S.tab === 'log' && S.logFor === name) openLog(name);
    }, 2000);
  }

  function paintLog(after) {
    var el = $('logView');
    var items = S.logModel.items();
    el.innerHTML = '';
    var i = 0, CHUNK = 2000;
    function chunk() {
      var html = '';
      for (var k = 0; k < CHUNK && i < items.length; k++, i++) html += S.logModel.rowHtml(items[i]);
      el.insertAdjacentHTML('beforeend', html);
      if (i < items.length) requestAnimationFrame(chunk);
      else { updateLogNav(); if (after) after(); }
    }
    chunk();
  }

  function scrollToLine(n) {
    var el = $('logView');
    el.querySelectorAll('.log-line.is-target').forEach(function (x) { x.classList.remove('is-target'); });
    var line = el.querySelector('.log-line[data-n="' + n + '"]');
    if (!line && S.logModel && S.logModel.state.only) {
      S.logModel.onlyIssues(null);
      $('logOnlyIssues').checked = false;
      paintLog(function () { scrollToLine(n); });
      return;
    }
    if (line) {
      line.classList.add('is-target');
      line.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
  }

  function jumpLog(kind, dir) {
    if (!S.logModel) return;
    var n = dir > 0 ? S.logModel.next(kind) : S.logModel.prev(kind);
    if (n != null) scrollToLine(n);
    updateLogNav();
  }

  function updateLogNav() {
    document.querySelectorAll('#logNav .bs-nav-group').forEach(function (g) {
      var kind = g.getAttribute('data-kind');
      var has = S.logModel && S.logModel.positions[kind].length;
      g.querySelectorAll('button').forEach(function (b) { b.disabled = !has; });
      g.querySelector('.bs-counter').textContent = S.logModel ? S.logModel.counter(kind) : '';
    });
    $('logSearchCounter').textContent = S.logModel ? S.logModel.counterText() : '';
  }

  function runLogSearch(scroll) {
    if (!S.logModel) return;
    S.logModel.search($('logSearchInput').value, {
      caseSensitive: $('logCaseBtn').getAttribute('aria-pressed') === 'true',
      regex: $('logRegexBtn').getAttribute('aria-pressed') === 'true'
    });
    if (scroll !== false) paintLog(function () { if (S.logModel.state.target) scrollToLine(S.logModel.state.target); });
    updateLogNav();
  }

  function toggleLogSearch(open) {
    var box = $('logSearch');
    box.hidden = open === false ? true : open === true ? false : !box.hidden;
    if (!box.hidden) $('logSearchInput').focus();
    else if (S.logModel && S.logModel.state.query) { $('logSearchInput').value = ''; runLogSearch(true); }
  }

  /* ------------------------------------------------------------- graph */
  function renderGraph() {
    hideGraphTip();
    if (!S.plan) return;
    var listView = S.depsView === 'list';
    if ($('depsSearch')) $('depsSearch').hidden = !listView;
    ['btnGraphFit', 'graphDatasetsControl', 'graphLegend'].forEach(function (id) { $(id).hidden = listView; });
    document.querySelectorAll('#depsViewSeg [data-view]').forEach(function (button) {
      var selected = button.getAttribute('data-view') === S.depsView;
      button.classList.toggle('is-on', selected);
      button.setAttribute('aria-selected', String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
    var status = {}, hasLog = Object.create(null), startedAt = Object.create(null);
    S.programs.forEach(function (p) {
      var row = S.runRows[p.name];
      status[p.name] = statusOf(p.name);
      if (status[p.name] === 'running' && row && row.startedAt) startedAt[p.name] = row.startedAt;
      hasLog[p.name] = !!((row && row.logPath) || (p.log && p.log.path));
    });
    var actions = { canRun: !isRunning() && !S.runPending, hasLog: hasLog };
    var wrap = $('graphWrap');
    var keep = S.graphScroll && S.graphScroll.root === S.root ? S.graphScroll :
      { left: wrap.scrollLeft, top: wrap.scrollTop };
    if (listView) {
      var listOrder = S.graphSelectedOnly ? runOrder() : order();
      setGraphHtml(wrap, GR.renderList(GR.listLayout(GR.matchOrder(listOrder, S.byName, S.depsSearch), S.plan.edges, S.depsFocus, S.byName), {
        focus: S.depsFocus, byName: S.byName, waveOf: S.plan.waveOf, query: S.depsSearch,
        actions: actions, status: status, startedAt: startedAt, planEdges: S.plan.edges
      }));
    } else {
      var names = S.graphSelectedOnly ? runOrder() : null;
      var lay = GR.layout(S.plan, S.byName, names, { datasets: S.graphDatasets });
      setGraphHtml(wrap, lay.nodes.length ? GR.renderSvg(lay, {
        focus: S.depsFocus, status: status, datasets: S.graphDatasets, fit: $('btnGraphFit').getAttribute('aria-pressed') === 'true',
        planEdges: S.plan.edges, actions: actions, startedAt: startedAt
      }) : '<div class="grid-empty">No programs to draw.</div>');
      S.graphLayout = lay;
    }
    wrap.scrollLeft = keep.left;
    wrap.scrollTop = keep.top;
    S.graphScroll = null;
  }

  function setGraphHtml(wrap, html) {
    if (S.graphHtml !== html || !wrap.firstChild) {
      wrap.innerHTML = html;
      S.graphHtml = html;
    }
    wrap.querySelectorAll('.bs-act-spin').forEach(function (spinner) {
      if (!spinner.style.animationDelay) {
        spinner.style.animationDelay = Math.round(-(performance.now() % 800)) + 'ms';
      }
    });
    if (tickElapsed() && S.elapsedTimer == null) S.elapsedTimer = setInterval(tickElapsed, 1000);
  }

  function tickElapsed() {
    var labels = S.tab === 'deps' ? document.querySelectorAll('#graphWrap .bs-elapsed[data-run-start]') : [];
    if (!labels.length) {
      if (S.elapsedTimer != null) {
        clearInterval(S.elapsedTimer);
        S.elapsedTimer = null;
      }
      return false;
    }
    var now = Date.now();
    labels.forEach(function (label) {
      var text = U.elapsedLabel(now - Date.parse(label.dataset.runStart));
      if (label.textContent !== text) label.textContent = text;
    });
    return true;
  }

  var graphTipTimer = null;

  function hideGraphTip() {
    if (graphTipTimer !== null) clearTimeout(graphTipTimer);
    graphTipTimer = null;
    var tip = $('graphTip');
    if (tip) tip.hidden = true;
  }

  function showGraphTip(button) {
    hideGraphTip();
    graphTipTimer = setTimeout(function () {
      graphTipTimer = null;
      var tip = $('graphTip'), rect = button.getBoundingClientRect();
      tip.textContent = button.dataset.tip;
      tip.hidden = false;
      tip.style.left = Math.max(8, Math.min(rect.left, document.documentElement.clientWidth - tip.offsetWidth - 8)) + 'px';
      tip.style.top = (rect.bottom + 6) + 'px';
    }, 300);
  }

  function toggleDepsFocus(name) {
    S.depsFocus = S.depsFocus === name ? null : name;
    if (S.depsFocus !== null) focus(name);
    renderGraph();
  }

  function focusGraphNode(name) {
    Array.from($('graphWrap').querySelectorAll('.bs-node[data-name], .dep-card[data-name]')).some(function (item) {
      if (item.getAttribute('data-name') !== name) return false;
      item.focus();
      return true;
    });
  }

  function depsNodeClick(name, clicks) {
    if (clicks >= 2) {
      focus(name);
      setTab('program');
      return;
    }
    toggleDepsFocus(name);
  }

  function graphAction(act, name) {
    if (act === 'run') {
      if (!isRunning() && !S.runPending) {
        var downstream = GR.related(name, S.plan.edges).downstream;
        var inChain = function (program) { return program === name || downstream[program]; };
        var chain = order().filter(inChain);
        if (RL.violations(chain, S.plan.edges, S.plan.cycles).length) chain = S.plan.order.filter(inChain);
        startRun(chain, { onStarted: function (id) { S.graphRunId = id; } });
      }
      return;
    }
    var keep = S.graphScroll;
    if (S.tab === 'deps' && S.depsView === 'graph') {
      var wrap = $('graphWrap');
      keep = { root: S.root, left: wrap.scrollLeft, top: wrap.scrollTop };
    }
    focus(name);
    // focus() redraws the graph while its panel is still visible.
    S.graphScroll = keep;
    if (act === 'log') S.logDrill = name;
    setTab(act);
  }

  function handleGraphAction(e) {
    var button = e.target.closest('[data-act]');
    if (!button) return false;
    e.stopPropagation();
    if (e.type === 'keydown') e.preventDefault();
    hideGraphTip();
    if (button.getAttribute('aria-disabled') !== 'true') graphAction(button.dataset.act, button.dataset.name);
    return true;
  }

  function previewGraph(node, clear) {
    var svg = node.closest('.bs-graph');
    if (!svg || !S.graphLayout) return;
    svg.classList.toggle('is-previewing', !clear);
    var name = node.getAttribute('data-name');
    var preview = clear ? null : GR.previewSet(name, S.graphLayout.edges);
    svg.querySelectorAll('.bs-node').forEach(function (item) {
      item.classList.toggle('is-lit', !!preview && !!preview.nodes[item.getAttribute('data-name')]);
    });
    svg.querySelectorAll('.bs-edge, .bs-edge-halo').forEach(function (item) {
      item.classList.toggle('is-lit', !!preview && (item.getAttribute('data-producer') === name || item.getAttribute('data-consumer') === name));
    });
    svg.querySelectorAll('.bs-ds-pill').forEach(function (item) {
      item.classList.toggle('is-lit', !!preview && item.getAttribute('data-producer') === name);
    });
  }

  /* ----------------------------------------------------------- history */
  function updateHistoryScope() {
    var menu = $('historyScopeMenu');
    var selected = menu.querySelector('[data-scope="' + S.historyScope + '"]');
    $('historyScopeLabel').textContent = selected.querySelector('.menu-label').textContent;
    $('btnHistoryScope').querySelector('.menu-icon').innerHTML = selected.querySelector('.menu-icon').innerHTML;
    menu.querySelectorAll('[data-scope]').forEach(function (item) {
      item.setAttribute('aria-checked', String(item.getAttribute('data-scope') === S.historyScope));
      if (item.getAttribute('data-scope') === 'mine') {
        item.disabled = !S.me;
        item.title = S.me ? '' : "Couldn't identify the current user";
      }
    });
  }

  function loadRuns(attach) {
    if (!S.root) return Promise.resolve();
    return Promise.resolve(S.historyIdentityReady).then(function () {
      var root = S.root, scope = S.historyScope;
      var token = S.historyLoadToken = (S.historyLoadToken || 0) + 1;
      var url = '/api/runs?root=' + q(root) + '&limit=50';
      if (scope === 'mine' && S.me) url += '&user=' + q(S.me.id);
      return api('GET', url).then(function (data) {
        if (root !== S.root || scope !== S.historyScope || token !== S.historyLoadToken) return;
        S.runs = data.runs;
        if (!S.runs.some(function (run) { return run.runId === S.historySel; })) {
          S.historySel = null;
          S.historyRecord = null;
        }
        if (attach && data.active) attachRun(data.active);
        else if (attach && S.runs[0] && !S.run) {
          api('GET', '/api/runs/' + q(S.runs[0].runId)).then(function (rec) { S.lastRecord = rec; });
        }
        updateRunState();
        renderLastRunCard();
        if (S.tab === 'history') {
          if (S.historyQuery) searchHistory();
          else renderHistory();
        }
      });
    });
  }

  var historyResizeObserver = null;
  var historySearchTimer = null;

  function historyCache() {
    if (S.historyRoot !== S.root) {
      S.historyRoot = S.root;
      S.historyRecords = {};
    }
    return S.historyRecords = S.historyRecords || {};
  }

  function paintHistoryDetail(record) {
    var panel = $('historyDetail'), html = HI.renderDetail(record);
    var marked = record && S.historyQuery ? HI.markHtml(html, S.historyQuery) : { html: html, count: 0 };
    panel.innerHTML = marked.html;
    S.historyDetailHits = marked.count;
    updateHistoryCounter();
    var first = marked.count ? panel.querySelector('.log-hit.is-current') : null;
    if (first) first.scrollIntoView({ block: 'nearest' });
  }

  function updateHistoryCounter() {
    var counter = $('historySearchCounter');
    if (!counter) return;
    var matches = S.historyMatches || [], index = matches.indexOf(S.historySel);
    counter.textContent = S.historySearching ? 'Searching…' : !S.historyQuery ? '' : !matches.length ? 'No results' :
      (Math.max(0, index) + 1) + ' of ' + matches.length + ' runs' +
      (S.historyDetailHits ? ' · ' + S.historyDetailHits + ' in details' : '');
  }

  function searchHistory() {
    clearTimeout(historySearchTimer);
    var token = S.historySearchToken = (S.historySearchToken || 0) + 1;
    var root = S.root, query = S.historyQuery, runs = S.runs.slice(), cache = historyCache(), next = 0;
    function current() { return token === S.historySearchToken && root === S.root && query === S.historyQuery; }
    if (!query) {
      S.historyMatches = []; S.historySearching = false;
      renderHistory();
      return Promise.resolve();
    }
    S.historySearching = true;
    updateHistoryCounter();
    function worker() {
      if (!current() || next >= runs.length) return Promise.resolve();
      var run = runs[next++], rec = cache[run.runId];
      var request = rec && rec.status !== 'queued' && rec.status !== 'running' ? Promise.resolve(rec) :
        api('GET', '/api/runs/' + q(run.runId));
      return request.then(function (record) {
        if (current()) cache[run.runId] = record;
        return worker();
      });
    }
    return Promise.all(runs.slice(0, 4).map(worker)).then(function () {
      if (!current()) return;
      S.historyMatches = HI.matchRuns(runs, cache, query);
      S.historySearching = false;
      if (S.historyMatches.indexOf(S.historySel) < 0) S.historySel = S.historyMatches[0] || null;
      renderHistory();
    }).catch(function (err) {
      if (!current()) return;
      S.historySearching = false;
      S.historyMatches = HI.matchRuns(runs, cache, query);
      renderHistory();
      toast('Could not search all run records: ' + err.message, 'warn');
    });
  }

  function stepHistorySearch(dir) {
    if (S.historySearching || !S.historyQuery || !S.historyMatches.length) return;
    var matches = S.historyMatches, index = matches.indexOf(S.historySel);
    S.historySel = matches[index < 0 ? (dir < 0 ? matches.length - 1 : 0) : (index + dir + matches.length) % matches.length];
    renderHistory();
    var row = $('historyList').querySelector('.version-row.is-selected');
    if (row) row.scrollIntoView({ block: 'nearest' });
  }

  function toggleHistorySearch(open) {
    var bar = $('historySearch');
    bar.hidden = open === undefined ? !bar.hidden : !open;
    $('btnHistorySearch').setAttribute('aria-expanded', String(!bar.hidden));
    if (!bar.hidden) $('historySearchInput').focus();
    else {
      clearTimeout(historySearchTimer);
      S.historyQuery = ''; $('historySearchInput').value = '';
      searchHistory();
    }
  }

  function updateHistoryOverflow() {
    HI.markOverflow($('historyList'));
    var runs = historyRunsToExpand();
    var open = runs.length > 0 && runs.every(function (run) { return S.historyOpen[run.runId]; });
    $('btnHistoryExpandAll').textContent = open ? 'Collapse all' : 'Expand all';
    $('btnHistoryExpandAll').setAttribute('aria-pressed', String(open));
  }

  function historyRunsToExpand() {
    return S.historyQuery ? S.runs.filter(function (run) { return S.historyMatches.indexOf(run.runId) >= 0; }) : S.runs;
  }

  function renderHistory() {
    $('historyList').innerHTML = HI.renderList(S.runs, S.historySel, undefined, {
      open: S.historyOpen, query: S.historyQuery, matches: S.historyMatches, showUser: S.historyScope === 'all'
    });
    S.historyDetailHits = 0;
    updateHistoryCounter();
    updateHistoryOverflow();
    if (!historyResizeObserver && window.ResizeObserver) {
      historyResizeObserver = new window.ResizeObserver(updateHistoryOverflow);
      historyResizeObserver.observe($('historyList'));
    }
    var detailToken = S.historyDetailToken = (S.historyDetailToken || 0) + 1;
    if (S.historySel) {
      var id = S.historySel, root = S.root, cache = historyCache(), cached = cache[id];
      var request = cached && cached.status !== 'queued' && cached.status !== 'running' ? Promise.resolve(cached) : api('GET', '/api/runs/' + q(id));
      request.then(function (rec) {
        if (detailToken !== S.historyDetailToken || root !== S.root || id !== S.historySel) return;
        cache[id] = rec;
        S.historyRecord = rec;
        paintHistoryDetail(rec);
      }).catch(function (err) {
        if (detailToken === S.historyDetailToken && root === S.root) {
          S.historyDetailHits = 0;
          $('historyDetail').innerHTML = '<div class="detail-note">Could not read run: ' + U.esc(err.message) + '</div>';
          updateHistoryCounter();
        }
      });
    } else {
      S.historyRecord = null;
      paintHistoryDetail(null);
    }
  }

  function exportHistoryXlsx() {
    if (S.historySearching) { toast('History search is still loading.'); return; }
    var runs = S.runs.filter(function (run) {
      return !S.historyQuery || (S.historyMatches || []).indexOf(run.runId) >= 0;
    });
    if (!runs.length) { toast('No runs to export.'); return; }
    var now = new Date(), root = S.root, id = S.historySel;
    function save(record) {
      if (root !== S.root || id !== S.historySel) { toast('History changed. Please export again.'); return; }
      var bytes = BSXlsx.workbook(BSExport.historySheets({ runs: runs, record: record, generated: now.toISOString(), study: S.name || root }));
      download('History-' + BSXlsx.fileStamp(now) + '.xlsx', bytes, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
    }
    try {
      if (!id) { save(null); return; }
      if (S.historyRecord && S.historyRecord.runId === id) { save(S.historyRecord); return; }
      return api('GET', '/api/runs/' + q(id)).then(save).catch(function (err) { toast('Could not export history: ' + err.message, 'err'); });
    } catch (err) { toast('Could not export history: ' + err.message, 'err'); }
  }

  /* --------------------------------------------------------------- run */
  function graphRunRowHasError(row) {
    return row.status === 'Error' || (row.status === 'Ran' && row.issues && row.issues.errors > 0);
  }

  function finishGraphRun(rec, runId) {
    if (S.graphRunId !== runId) return;
    S.graphRunId = null;
    if (rec.programs.some(graphRunRowHasError)) showRunSummary(rec);
  }

  function showRunSummary(rec) {
    var dialog = $('runSummaryDialog'), body = $('runSummaryBody');
    var ran = 0, errors = 0, skipped = 0, cancelled = 0;
    var rows = rec.programs.map(function (row) {
      var issues = row.issues || {}, label = row.status, badge = 'chip', log = '';
      var name = U.esc(row.name);
      if (graphRunRowHasError(row)) {
        errors++;
        label = 'Error';
        badge = 'pill pill-error';
        log = '<button type="button" class="btn btn-xs" data-summary-log="' + name + '">View log</button>';
      } else if (row.status === 'Ran') {
        ran++;
        label = issues.warnings > 0 ? 'Warnings' : 'Clean';
        badge = issues.warnings > 0 ? 'pill pill-warning' : 'pill pill-ok';
      } else if (row.status === 'Skipped') {
        skipped++;
        if (row.skipReason) label += ' · ' + row.skipReason;
      } else if (row.status === 'Cancelled') {
        cancelled++;
      }
      return '<tr><td class="mono">' + name + '</td><td><span class="' + badge + '">' + U.esc(label) +
        '</span></td><td>' + U.esc(issues.errors || 0) + '</td><td>' + U.esc(issues.warnings || 0) +
        '</td><td>' + log + '</td></tr>';
    });
    $('runSummaryCounts').textContent = ran + ' ran · ' + errors + ' with errors · ' + skipped + ' skipped' +
      (cancelled ? ' · ' + cancelled + ' cancelled' : '');
    body.innerHTML = '<table class="row-grid"><thead><tr><th scope="col">Program</th><th scope="col">Status</th>' +
      '<th scope="col">Errors</th><th scope="col">Warnings</th><th scope="col">Log</th></tr></thead><tbody>' +
      rows.join('') + '</tbody></table>';
    body.onclick = function (event) {
      var button = event.target.closest('[data-summary-log]');
      if (!button) return;
      dialog.close();
      graphAction('log', button.dataset.summaryLog);
    };
    dialog.showModal();
  }

  function startRun(names, opts) {
    opts = opts || {};
    if (S.runPending) return;
    if (!names.length) { toast('Select at least one program.', 'warn'); return; }
    prepareRunChime();
    var bad = RL.violations(names, S.plan.edges, S.plan.cycles);
    var go = function (confirmed, list) {
      var body = {
        root: S.root, programs: list, orderMode: S.mode, confirmViolations: !!confirmed,
        options: {
          executionMode: S.execMode, maxWorkers: +$('optWorkers').value, failurePolicy: $('optPolicy').value,
          productionOnly: $('optProduction').checked, deleteOldLogs: $('optDeleteLogs').checked
        }
      };
      var previousRun = S.run, previousRows = S.runRows;
      S.run = {status:'queued', programs:list.map(function(n) { return {name:n, status:'Not started', issues:{}}; })};
      S.runRows = Object.assign({}, previousRows);
      S.run.programs.forEach(function(r) { S.runRows[r.name] = r; });
      S.runPending = true;
      S.runDoneUntil = 0;
      clearTimeout(S.runDoneTimer);
      renderOrder();
      renderRail();
      return api('POST', '/api/runs', body).then(function (res) {
        if (body.root !== S.root) return;
        toast('Run started: ' + U.plural(list.length, 'program'));
        attachRun(res.runId, true);
        if (opts.onStarted) opts.onStarted(res.runId);
      }).catch(function (err) {
        if (body.root !== S.root) return;
        S.runPending = false;
        S.run = previousRun;
        S.runRows = previousRows;
        renderOrder();
        renderRail();
        if (err.status === 409) { toast('A run is already active for this study.', 'warn'); attachRun(err.body.activeRunId); }
        else toast('Run not started: ' + err.message, 'err', 6000);
      });
    };
    if (bad.length && !opts.confirmed) {
      var body = '<p>These programs are listed before programs that write data they read:</p><ul class="bs-violations">' +
        bad.map(function (v) { return '<li class="mono">' + U.esc(v.consumer) + ' reads data from ' + U.esc(v.producer) + '</li>'; }).join('') +
        '</ul><p>Run anyway uses whatever those datasets hold on disk at the time. Fix order moves each program after what it reads.</p>';
      confirmDialog('Order breaks dependencies', body, 'Run anyway', 'Fix order').then(function (choice) {
        if (choice === 'ok') go(true, names);
        else if (choice === 'alt') { fixOrder(); go(false, runOrder()); }
      });
      return;
    }
    go(false, names);
  }

  function prepareRunChime() {
    if (typeof window === 'undefined') return;
    var Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) return;
    try {
      // Resume audio during the Run gesture so polling can play it later.
      if (!S.runAudio || S.runAudio.state === 'closed') S.runAudio = new Audio();
      if (S.runAudio.state !== 'running') S.runAudio.resume().catch(function () { /* Audio is unavailable. */ });
    } catch (e) { /* Keep the run available when audio initialization fails. */ }
  }

  function attachRun(runId, chimeOnFinish) {
    if (chimeOnFinish) S.runChimeId = runId;
    clearTimeout(S.polling);
    var root=S.root, monitor={offset:0,loaded:false,final:false,done:false,failures:0,progress:null};
    S.runMonitor=monitor;
    function current() { return S.runMonitor===monitor && S.root===root; }
    function render() {
      updateRunState();
      renderRail();
      renderOrder();
      renderLastRunCard();
      if(S.tab==='deps') renderGraph();
      if(S.tab==='log' && S.focus && S.runRows[S.focus] && S.runRows[S.focus].status==='Running' && !S.logTail) openLog(S.focus);
    }
    function readRecord() {
      return api('GET','/api/runs/'+q(runId)).then(function(rec) {
        if(!current()) return 0;
        if (rec.studyRoot && rec.studyRoot !== root) { monitor.done = true; return 0; }
        S.run=rec;
        S.runPending=false;
        S.runRows=Object.assign({},S.runRows);
        rec.programs.forEach(function(row) { S.runRows[row.name]=row; });
        if(!monitor.loaded) {
          monitor.progress={total:(rec.summary || {}).total || rec.programs.length,
            finished:(rec.summary || {}).finished || 0, rows:Object.create(null),ended:false};
          rec.programs.forEach(function(row) { monitor.progress.rows[row.name]=row; });
          monitor.loaded=true;
        }
        if(!isRunning()) {
          monitor.done=true;
          S.runDoneUntil=Date.now()+2000;
          clearTimeout(S.runDoneTimer);
          S.runDoneTimer=setTimeout(renderOrder,2000);
        }
        render();
        if(monitor.done) {
          if (S.runChimeId === runId) {
            S.runChimeId = null;
            if (rec.status === 'finished') playRunChime();
          }
          var summary=rec.summary;
          toast('Run finished: '+summary.ran+' ran, '+U.plural(summary.errors,'error')+', '+summary.skipped+' skipped'+
            (summary.cancelled?', '+summary.cancelled+' cancelled':''),summary.errors?'err':(summary.skipped || summary.cancelled)?'warn':'',6000);
          finishGraphRun(rec, runId);
          openStudy(root).then(function() { if(!current()) return; loadRuns(false); if(S.tab==='log' && S.focus) openLog(S.focus); });
          return 0;
        }
        return 1000;
      });
    }
    function readProgress() {
      return api('GET','/api/runs/'+q(runId)+'/progress?offset='+monitor.offset).then(function(reply) {
        if(!current()) return 0;
        if(!reply.exists) {
          // Older runs and Python-engine workers have no progress sidecar.
          // Check again next time so a queued R worker can create its file.
          return readRecord().then(function() { return 1500; });
        }
        var events=U.parseProgress(reply.lines);
        U.applyProgress(monitor.progress,events);
        if(events.length && !monitor.progress.ended) S.run.status='running';
        monitor.offset=reply.offset;
        var progress=monitor.progress, rows=Object.keys(progress.rows).map(function(name) { return progress.rows[name]; });
        rows.forEach(function(row) { S.runRows[row.name]=row; });
        var count=function(status) { return rows.filter(function(row) { return row.status===status; }).length; };
        S.run.summary=Object.assign({},S.run.summary,{total:progress.total,finished:progress.finished,ended:progress.ended,
          ran:count('Ran'),errors:count('Error'),running:count('Running'),skipped:count('Skipped'),cancelled:count('Cancelled'),
          warnings:rows.filter(function(row) { return row.status==='Ran' && row.issues && row.issues.warnings; }).length});
        S.runPending=false;
        render();
        if(progress.ended) { monitor.final=true; return readRecord(); }
        return 1000;
      });
    }
    function tick() {
      if(!current() || monitor.done) return;
      var request=(!monitor.loaded || monitor.final)?readRecord():readProgress();
      request.then(function(delay) {
        if(!current() || monitor.done) return;
        monitor.failures=0;
        S.polling=setTimeout(tick,delay || 1000);
      }).catch(function() {
        if(!current()) return;
        monitor.failures+=1;
        $('runState').textContent='reconnecting\u2026';
        $('runState').className='save-state mono offline';
        // A restarted R process destroys its Shiny session. Once HTTP is back,
        // reload the page to establish a new bridge and reattach the active run.
        if(typeof window!=='undefined' && window.BSBridge && window.BSBridge.state.disconnected && !window.BSBridge.state.exiting) {
          fetch(window.location.href,{cache:'no-store'}).then(function(response) {
            if(current() && response.ok) window.location.reload();
          }).catch(function() { /* The server is still down; the next retry probes again. */ });
        }
        if(monitor.failures>=10) {
          monitor.done=true;
          toast('Progress updates stopped after 10 failed attempts. Reload to reconnect to the run.','err',6000);
          return;
        }
        S.polling=setTimeout(tick,Math.min(8000,1000*Math.pow(2,monitor.failures-1)));
      });
    }
    tick();
  }

  function playRunChime() {
    var audio = S.runAudio;
    if (!audio || audio.state !== 'running') return;
    try {
      [660, 880].forEach(function (frequency, i) {
        var osc = audio.createOscillator(), volume = audio.createGain();
        var start = audio.currentTime + 0.02 + i * 0.12, stop = start + 0.18;
        osc.frequency.value = frequency;
        volume.gain.setValueAtTime(0, start);
        volume.gain.linearRampToValueAtTime(0.08, start + 0.025);
        volume.gain.linearRampToValueAtTime(0, stop);
        osc.connect(volume);
        volume.connect(audio.destination);
        osc.onended = function () { osc.disconnect(); volume.disconnect(); };
        osc.start(start);
        osc.stop(stop);
      });
    } catch (e) { /* The completion toast still reports the result. */ }
  }

  function cancelRun() {
    if (!isRunning() || $('confirmDialog').open) return;
    var id = S.run.runId;
    return confirmDialog('Cancel run', 'Stop this batch? Programs that are running now are stopped and the rest are not started.',
      'Stop the batch', null, 'Keep running').then(function (choice) {
      if (choice !== 'ok' || !isRunning() || S.run.runId !== id) return;
      return api('POST', '/api/runs/' + q(id) + '/cancel').then(function () { toast('Cancelling…', 'warn'); });
    }).catch(function (err) { toast('Could not cancel run: ' + err.message, 'err'); });
  }

  /* --------------------------------------------------------- ordering */
  function setMode(mode) {
    if (mode === 'manual' && S.mode !== 'manual') S.manualOrder = order();
    S.mode = mode;
    renderRail();
    renderOrder();
  }

  function moveFocus(delta) {
    if (!S.focus || isRunning()) return;
    if (S.mode !== 'manual') setMode('manual');
    S.manualOrder = RL.move(order(), S.focus, delta);
    renderOrder();
    renderRail();
    scrollOrderTo(S.focus);
  }

  function fixOrder() {
    if (S.mode !== 'manual') setMode('manual');
    S.manualOrder = RL.fixOrder(order(), S.plan.edges, S.plan.cycles);
    renderOrder();
    renderRail();
    toast('Order fixed: every program now follows what it reads.');
  }

  function toggleProgram(name, checked) {
    var result = RL.applyCheck(S.selected, S.linked, name, checked, S.plan.edges, order());
    S.selected = result.selected;
    S.linked = result.linked;
    if (checked) {
      RL.downstreamOf(name, S.plan.edges, order()).forEach(function (n) { S.chips[S.byName[n].class] = true; });
      if (result.added.length) toast('Also selected ' + result.added.length + ' dependent programs');
    }
    S.logDrill = null;
    renderRail();
    renderOrder();
    if (S.tab === 'log') showLogTab();
  }

  function selectChanged() {
    if (!S.plan) return;
    var result = RL.changedSelection(S.byName, S.plan.edges, S.plan.order);
    if (!result.changed.length) {
      toast('No new or modified programs since the last run.');
    } else {
      S.selected = result.selected;
      S.linked = result.linked;
      Object.keys(S.selected).forEach(function (name) { S.chips[S.byName[name].class] = true; });
      S.logDrill = null;
      if (S.tab === 'log') showLogTab();
    }
    renderRail();
    renderOrder();
  }

  function selectBy(kind) {
    if (kind === 'changed') { setMode('changed'); selectChanged(); return; }
    var target = {};
    if (kind === 'all') S.programs.forEach(function (p) { target[p.name] = true; });
    S.selected = {};
    S.linked = {};
    S.programs.forEach(function (p) { S.selected[p.name] = !!target[p.name]; });
    Object.keys(target).forEach(function (n) { S.chips[S.byName[n].class] = true; });
    renderAll();
    S.logDrill = null; if (S.tab === 'log') showLogTab();
  }

  /* -------------------------------------------------------- schedules */
  function loadSchedules() {
    return api('GET', '/api/schedules?root=' + q(S.root)).then(function (data) {
      S.schedules = data.schedules;
      $('scheduleList').innerHTML = SC.renderList(S.schedules);
      $('scheduleBadge').textContent = String(S.schedules.length);
      var missed = S.schedules.filter(function (s) { return s.history && s.history[0] && s.history[0].result === 'missed'; });
      if (missed.length) banner(U.plural(missed.length, 'scheduled run') + ' missed while Batch Studio was closed: ' + missed.map(function (s) { return s.name; }).join(', ') + '.', 'warn');
    }).catch(function (err) { toast('Could not load schedules: ' + err.message, 'err'); });
  }

  function openScheduleDialog(rec) {
    S.editingSchedule = rec || null;
    var r = rec ? rec.recurrence : SC.defaults();
    $('scheduleDialogTitle').textContent = rec ? 'Edit schedule' : 'Schedule batch run';
    $('schSubmit').textContent = rec ? 'Save' : 'Schedule';
    $('schName').value = rec ? rec.name : (S.name + ' nightly');
    S.scheduleType = r.type;
    S.scheduleDays = (r.daysOfWeek && r.daysOfWeek.length ? r.daysOfWeek : ['Mon']).slice();
    $('schInterval').value = r.interval || 1;
    $('schWeekdays').checked = !!r.weekdaysOnly;
    $('schDayOfMonth').innerHTML = Array.from({ length: 28 }, function (_, i) { return '<option value="' + (i + 1) + '">' + (i + 1) + '</option>'; }).join('');
    $('schDayOfMonth').value = r.dayOfMonth || 1;
    $('schTime').innerHTML = SC.timeOptions().map(function (o) { return '<option value="' + o.value + '">' + o.label + '</option>'; }).join('');
    $('schTime').value = r.time;
    $('schStart').value = r.startDate;
    $('schEnd').value = r.endDate;
    $('schSelection').value = rec ? rec.selection.mode : 'programs';
    $('schMissed').value = rec ? rec.missedRunPolicy : 'skip';
    $('schRemove').hidden = !rec;
    $('schOsCommand').hidden = !rec;
    $('schError').hidden = true;
    syncScheduleForm();
    $('scheduleDialog').showModal();
  }

  function scheduleRecurrence() {
    return { type: S.scheduleType, interval: S.scheduleType === 'daily' ? +$('schInterval').value : 1, weekdaysOnly: $('schWeekdays').checked,
      daysOfWeek: S.scheduleDays.slice(), dayOfMonth: +$('schDayOfMonth').value || 1, time: $('schTime').value,
      startDate: $('schStart').value, endDate: $('schEnd').value };
  }

  function syncScheduleForm() {
    document.querySelectorAll('.bs-sch-type .seg-btn').forEach(function (b) {
      var on = b.getAttribute('data-type') === S.scheduleType;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-checked', String(on));
    });
    document.querySelectorAll('#scheduleForm [data-for]').forEach(function (el) { el.hidden = el.getAttribute('data-for') !== S.scheduleType; });
    document.querySelectorAll('#schDays button').forEach(function (b) {
      b.setAttribute('aria-pressed', String(S.scheduleDays.indexOf(b.getAttribute('data-day')) >= 0));
    });
    $('schWeekdays').disabled = (+$('schInterval').value || 1) > 1;
    var count = $('schSelection').value === 'programs' ? runOrder().length : 0;
    var sel = $('schSelection').value === 'programs' ? U.plural(count, 'selected program')
      : $('schSelection').value === 'classes' ? 'all ' + U.CLASSES.filter(function (c) { return S.chips[c] !== false; }).map(function (c) { return U.CLASS_LABEL[c]; }).join(', ') + ' programs'
        : 'programs out of date at run time';
    $('schSummary').textContent = SC.summaryText(scheduleRecurrence()) + ' Runs ' + sel + ', ' + (S.execMode === 'waves' ? 'in parallel groups' : 'sequentially') + '.';
  }

  function showScheduleError(message, field) {
    $('schError').textContent = message;
    $('schError').hidden = false;
    if (field) $(field).focus();
  }

  function saveSchedule() {
    var submit = $('schSubmit');
    if (submit.disabled) return;
    $('schError').hidden = true;
    var name = $('schName').value.trim();
    if (!name) { showScheduleError('Give the schedule a name.', 'schName'); return; }
    var recurrence = scheduleRecurrence();
    if (recurrence.type === 'daily' && (!Number.isInteger(recurrence.interval) || recurrence.interval < 1)) {
      showScheduleError('Every (days) must be 1 or more.', 'schInterval');
      return;
    }
    var sel = $('schSelection').value;
    var body = {
      id: S.editingSchedule ? S.editingSchedule.id : undefined, name: name, studyRoot: S.root,
      recurrence: recurrence, missedRunPolicy: $('schMissed').value,
      selection: { mode: sel, programs: sel === 'programs' ? runOrder() : (S.editingSchedule ? S.editingSchedule.selection.programs : []),
        classes: U.CLASSES.filter(function (c) { return S.chips[c] !== false; }), replanAtRun: true },
      options: { executionMode: S.execMode, maxWorkers: +$('optWorkers').value, failurePolicy: $('optPolicy').value,
        productionOnly: $('optProduction').checked },
      enabled: S.editingSchedule ? S.editingSchedule.enabled : true
    };
    submit.disabled = true;
    return api('POST', '/api/schedules', body).then(function (rec) {
      $('scheduleDialog').close();
      toast('Scheduled: ' + rec.summaryText);
      loadSchedules();
    }).catch(function (err) {
      showScheduleError(err.message);
    }).finally(function () { submit.disabled = false; });
  }

  function showOsCommand(rec, os) {
    S.osSchedule = rec;
    os = os || (navigator.platform.indexOf('Win') === 0 ? 'windows' : 'linux');
    document.querySelectorAll('#osSeg .seg-btn').forEach(function (b) {
      var on = b.getAttribute('data-os') === os;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-checked', String(on));
    });
    api('GET', '/api/schedules/' + q(rec.id) + '/os-command?os=' + os).then(function (cmd) {
      $('osCommand').textContent = cmd.command;
      $('osNotes').textContent = cmd.notes;
      if (!$('osDialog').open) $('osDialog').showModal();
    }).catch(function (err) { toast('Could not load the scheduler command: ' + err.message, 'err'); });
  }

  /* ---------------------------------------------------------- dialogs */
  function openStudyDialog() {
    // With no study open, start the folder picker on the bundled sample study.
    var start = S.root || S.sampleRoot || '';
    S.studyDialogVersion = (S.studyDialogVersion || 0) + 1;
    $('studyError').hidden = true;
    $('studyPath').value = start;
    S.batchNameEdited = false;
    syncBatchName();
    browseTo(start);
    $('studyDialog').showModal();
    $('studyPath').focus();
  }

  function batchNameFor(root) {
    var row = (S.recent || []).filter(function (s) { return s.root === root; })[0];
    return row && row.name !== U.baseName(root) ? row.name : '';
  }

  function syncBatchName() {
    if (!S.batchNameEdited) $('studyBatchName').value = batchNameFor($('studyPath').value);
  }

  function submitStudyDialog(event) {
    if (event) event.preventDefault();
    var submit = $('studySubmit'), input = $('studyPath'), error = $('studyError'), dialog = $('studyDialog');
    if (submit.disabled) return;
    var root = input.value.trim(), version = S.studyDialogVersion;
    if (!root) {
      error.textContent = 'Type or pick a folder.';
      error.hidden = false;
      input.focus();
      return;
    }
    error.hidden = true;
    submit.disabled = true;
    ++S.browseVersion;
    function cancelled() { return !dialog.open || S.studyDialogVersion !== version; }
    return openStudy(root, $('studyBatchName').value.trim(), {
      showLoading: true, cancelled: cancelled,
      onError: function (err) {
        if (cancelled()) return;
        error.textContent = err.message.replace(/^not found: /, '');
        error.hidden = false;
      }
    }).then(function (opened) {
      if (opened && !cancelled()) dialog.close();
    }).finally(function () { submit.disabled = false; });
  }

  function studyPathChanged() {
    syncBatchName();
    if (!S.studyPointerDown) browseTo($('studyPath').value);
  }

  function loadDir(path) {
    path = path || '';
    if (S.dirCache[path]) return Promise.resolve(S.dirCache[path]);
    $('studyBrowse').innerHTML = '<div class="bs-browse-note" role="status"><span class="spinner"></span> Reading folders…</div>';
    $('studyPathList').innerHTML = '';
    if (!S.dirPending[path]) {
      S.dirPending[path] = api('GET', '/api/browse?path=' + q(path)).then(function (data) {
        S.dirCache[data.path] = data;
        delete S.dirPending[path];
        return data;
      }, function (err) {
        delete S.dirPending[path];
        throw err;
      });
    }
    return S.dirPending[path];
  }

  function renderStudyDir(data) {
    var rows = [];
    if (data.parent) rows.push('<button type="button" class="bs-browse-row mono" data-browse="' + U.esc(data.parent) + '">↑ ..</button>');
    data.dirs.forEach(function (d) {
      rows.push('<button type="button" class="bs-browse-row mono" data-browse="' + U.esc(U.joinPath(data.path, d)) + '">📁 ' + U.esc(d) + '</button>');
    });
    $('studyBrowse').innerHTML = (data.hasPrograms ? '<div class="bs-browse-note">This folder has programs.</div>' : '') + rows.join('');
    $('studyPathList').innerHTML = data.dirs.map(function (d) {
      return '<option value="' + U.esc(U.joinPath(data.path, d)) + '"></option>';
    }).join('');
  }

  function studyBrowseError(version) {
    if (version !== S.browseVersion) return;
    $('studyBrowse').innerHTML = '<div class="bs-browse-note">Folder not found.</div>';
    $('studyPathList').innerHTML = '';
  }

  function browseTo(path) {
    var typed = S.studyPathVersion, version = ++S.browseVersion;
    loadDir(path).then(function (data) {
      if (version !== S.browseVersion) return;
      if (typed === S.studyPathVersion) { $('studyPath').value = data.path; syncBatchName(); }
      renderStudyDir(data);
    }).catch(function () { studyBrowseError(version); });
  }

  function studyPathInput(e) {
    S.studyPathVersion += 1;
    var version = ++S.browseVersion;
    var input = $('studyPath'), value = input.value;
    if (!e.inputType || e.inputType === 'insertReplacementText') { browseTo(value); return; }
    var parts = U.splitPath(value);
    if (!parts) {
      $('studyBrowse').innerHTML = '';
      $('studyPathList').innerHTML = '';
      return;
    }
    var insert = e.inputType.indexOf('insert') === 0 && !e.isComposing;
    function complete(data) {
      if (version !== S.browseVersion || input.value !== value) return;
      renderStudyDir(data);
      var fill = U.completeDir(parts.partial, data.dirs).fill;
      if (insert && fill.length > parts.partial.length) {
        input.value = U.joinPath(parts.dir, fill);
        input.setSelectionRange(input.value.length - (fill.length - parts.partial.length), input.value.length);
      }
    }
    if (S.dirCache[parts.dir]) complete(S.dirCache[parts.dir]);
    else loadDir(parts.dir).then(complete).catch(function () { studyBrowseError(version); });
  }

  var releaseNotesLoaded = false;
  var releaseNotesLoading = false;

  function showReleaseNotes() {
    var body = $('releaseNotesBody');
    $('releaseNotesVersion').textContent = S.displayVersion || (S.version ? 'v' + S.version : $('aboutVersion').textContent);
    if ($('aboutDialog').open) $('aboutDialog').close();
    $('releaseNotesDialog').showModal();
    body.scrollTop = 0;
    if (releaseNotesLoaded || releaseNotesLoading) return;
    releaseNotesLoading = true;
    body.innerHTML = '<p class="release-notes-status">Loading release notes\u2026</p>';
    api('GET', '/api/release-notes').then(function (text) {
      body.innerHTML = U.renderReleaseNotes(text);
      releaseNotesLoaded = true;
      releaseNotesLoading = false;
    }).catch(function (err) {
      releaseNotesLoading = false;
      body.innerHTML = '<p class="release-notes-status">Could not load CHANGELOG.md (' + U.esc(err.message) + ').</p>';
    });
  }

  // The language buttons and the list above them always show the same language; Save uses the list.
  function selectSettingsLanguage(lang) {
    if (!S.settingsReadOnly) $('setLanguage').value = lang;
    document.querySelectorAll('#settingsLangSeg [data-lang]').forEach(function (button) {
      var selected = button.getAttribute('data-lang') === lang;
      button.classList.toggle('is-on', selected);
      button.setAttribute('aria-selected', String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
    document.querySelectorAll('#settingsForm [data-lang-panel]').forEach(function (panel) {
      panel.hidden = panel.getAttribute('data-lang-panel') !== lang;
    });
  }

  function openSettings() {
    var root = S.root;
    Promise.all([api('GET', '/api/config/settings'), root ? api('GET', '/api/config/language?root=' + q(root)) : Promise.resolve({ language: 'sas' }), S.historyIdentityReady]).then(function (replies) {
      var cfg = replies[0];
      S.settings = cfg;
      S.settingsRoot = root;
      S.settingsInitialLanguage = replies[1].language;
      S.settingsReadOnly = S.me && S.me.isAdmin === false;
      $('setLanguageField').hidden = !root;
      $('setLanguage').value = S.settingsInitialLanguage;
      $('settingsReadOnly').hidden = !S.settingsReadOnly;
      $('settingsError').hidden = true;
      document.querySelectorAll('#settingsForm input, #setLanguage, #btnROptionsDefault, #btnPyOptionsDefault').forEach(function (field) {
        field.disabled = !!S.settingsReadOnly;
      });
      $('setSas').value = cfg.sasExecutable;
      $('setOptions').value = cfg.sasOptions;
      $('setSetup').value = (cfg.setupNames || []).join(', ');
      $('setR').value = cfg.rExecutable || 'Rscript';
      $('setRTrace').checked = cfg.rTrace !== false;
      $('setROptions').value = cfg.rOptions && cfg.rOptions.trim() ? cfg.rOptions :
        (cfg.rInfo && cfg.rInfo.defaultOptions) || '--verbose --slave';
      var rInfo = cfg.rInfo;
      $('setRInfo').textContent = rInfo ? 'Detected: ' + cfg.rExecutable + ' \u00b7 R ' + (rInfo.rscriptVersion || 'unknown') + ' \u00b7 default: ' + rInfo.defaultOptions : 'Rscript or a full path to the Rscript executable.';
      $('setPy').value = cfg.pythonExecutable || 'python3';
      $('setPyTrace').checked = cfg.pythonTrace !== false;
      $('setPyOptions').value = cfg.pythonOptions && cfg.pythonOptions.trim() ? cfg.pythonOptions :
        (cfg.pyInfo && cfg.pyInfo.defaultOptions) || '-u -W always -X tracemalloc=25';
      var pyInfo = cfg.pyInfo;
      $('setPyInfo').textContent = pyInfo ? 'Detected: ' + pyInfo.python + ' \u00b7 Python ' + (pyInfo.version || 'unknown') + ' \u00b7 default: ' + pyInfo.defaultOptions : 'python3 or a full path to the Python executable.';
      $('setTimeout').value = cfg.timeoutMinutes || 0;
      $('setTheme').value = window.MXTheme.preference();
      selectSettingsLanguage(S.settingsInitialLanguage);
      $('settingsDialog').showModal();
    }).catch(function (err) { toast('Could not load settings: ' + err.message, 'err'); });
  }

  function saveSettings(event) {
    event.preventDefault();
    var save = $('btnSaveSettings');
    if (save.disabled) return;
    var root = S.settingsRoot, language = $('setLanguage').value, theme = $('setTheme').value;
    var error = $('settingsError');
    error.hidden = true;
    save.disabled = true;
    $('btnCancelSettings').disabled = true;
    var pending = S.settingsReadOnly ? Promise.resolve() : postSettings(root, language);
    return pending.then(function (cfg) {
      try { localStorage.setItem('bs-theme', theme); } catch (e) { /* storage unavailable */ }
      window.MXTheme.apply();
      $('settingsDialog').close();
      if (cfg && root && language === 'sas' && cfg.sasInfo && cfg.sasInfo.found === false) {
        toast('Settings saved. The SAS command was not found on this server.', 'warn');
      } else {
        toast('Settings saved');
      }
      if (cfg && root && root === S.root) {
        S.language = language;
        refreshStudy();
      }
    }).catch(function (err) {
      error.textContent = err.message;
      error.hidden = false;
    }).finally(function () {
      save.disabled = false;
      $('btnCancelSettings').disabled = false;
    });
  }

  function postSettings(root, language) {
    if (!$('setROptions').value.trim()) {
      var rInfo = S.settings && S.settings.rInfo;
      $('setROptions').value = (rInfo && rInfo.defaultOptions) || '--verbose --slave';
    }
    if (!$('setPyOptions').value.trim()) {
      var pyInfo = S.settings && S.settings.pyInfo;
      $('setPyOptions').value = (pyInfo && pyInfo.defaultOptions) || '-u -W always -X tracemalloc=25';
    }
    return api('POST', '/api/config/settings', {
      sasExecutable: $('setSas').value.trim() || 'sas', sasOptions: $('setOptions').value,
      rExecutable: $('setR').value.trim() || 'Rscript', rOptions: $('setROptions').value, rTrace: $('setRTrace').checked,
      pythonExecutable: $('setPy').value.trim() || 'python3', pythonOptions: $('setPyOptions').value, pythonTrace: $('setPyTrace').checked,
      setupNames: $('setSetup').value.split(',').map(function (s) { return s.trim(); }).filter(Boolean),
      timeoutMinutes: +$('setTimeout').value || 0
    }).then(function (cfg) {
      S.settings = cfg;
      if (root && language !== S.settingsInitialLanguage) {
        return api('POST', '/api/config/language?root=' + q(root), { language: language }).then(function () { return cfg; });
      }
      return cfg;
    });
  }

  function openDomainOrder() {
    return api('GET', '/api/config/domain-order?root=' + q(S.root)).then(function (order) {
      var payload = { description: order.description || '', sdtm_domains: order.sdtm.map(function (r) { return { domain: r.name, groupName: r.groupName }; }),
        adam_datasets: order.adam.map(function (r) { return { dataset: r.name, groupName: r.groupName }; }) };
      $('domainText').value = JSON.stringify(payload, null, 2);
      $('domainError').hidden = true;
      $('domainDialog').showModal();
    }).catch(function (err) { toast('Could not open domain order: ' + err.message, 'err'); });
  }

  function saveDomainOrder() {
    var body;
    try { body = JSON.parse($('domainText').value); } catch (e) {
      $('domainError').hidden = false; $('domainError').textContent = 'Not valid JSON: ' + e.message; return;
    }
    api('POST', '/api/config/domain-order?root=' + q(S.root), body).then(function () {
      $('domainDialog').close();
      toast('Domain order saved for ' + S.name);
      refreshStudy();
    }).catch(function (err) { $('domainError').hidden = false; $('domainError').textContent = err.message; });
  }

  function checkRunScript() {
    var item = document.querySelector('#mainMenu [data-action="open-script"]'), root = S.root;
    var token = S.runScriptCheck = (S.runScriptCheck || 0) + 1;
    item.hidden = true;
    if (!root || !S.serverOs) return Promise.resolve({ found: false });
    return api('GET', '/api/run-script?root=' + q(root)).then(function (reply) {
      if (root === S.root && token === S.runScriptCheck) item.hidden = !reply.found;
      return reply;
    }).catch(function () { return { found: false }; });
  }

  function saveRunScript() {
    var root = S.root, names = runOrder().slice();
    if (!names.length) { toast('Select at least one program.'); return Promise.resolve(); }
    if (!root || !S.serverOs) return Promise.resolve();
    return api('GET', '/api/run-script?root=' + q(root)).then(function (reply) {
      if (root !== S.root) return 'cancel';
      return reply.found ? confirmDialog('Replace run script', 'Replace ' + U.esc(reply.name) + ' in ' + U.esc(root) + '?', 'Replace') : 'ok';
    }).then(function (choice) {
      if (choice !== 'ok' || root !== S.root) return;
      return api('POST', '/api/run-script', { root: root, order: names }).then(function (reply) {
        toast('Saved ' + reply.name + ' to the study folder');
        return checkRunScript();
      });
    }).catch(function (err) { toast('Could not save run script: ' + err.message, 'err'); });
  }

  function openRunScript() {
    var root = S.root;
    if (!root || !S.serverOs) return Promise.resolve();
    return api('GET', '/api/run-script?root=' + q(root)).then(function (reply) {
      if (root !== S.root) return;
      if (!reply.found) { checkRunScript(); toast('No run script found in the study folder.'); return; }
      var selection = RL.selectionFromScript(S.programs, reply.programs);
      S.selected = selection.selected;
      S.linked = {};
      Object.keys(S.selected).forEach(function (name) { S.chips[S.byName[name].class] = true; });
      S.logDrill = null;
      renderAll();
      if (S.tab === 'log') showLogTab();
      if (selection.missing.length) toast(selection.missing.length + ' programs in the script are no longer in this study: ' + selection.missing.join(', '));
    }).catch(function (err) { toast('Could not open run script: ' + err.message, 'err'); });
  }

  function exportDepsPdf() {
    if (!S.root || !S.plan) { toast('Open a study first.', 'warn'); return Promise.resolve(); }
    // Capture one study snapshot, even if the user opens another while metadata loads.
    var root=S.root, name=S.name, names=order().slice(), edges=S.plan.edges, waveOf=S.plan.waveOf, byName=S.byName;
    return api('GET', '/api/program-info?root=' + q(root)).then(function(reply) {
      var meta=Object.create(null), classOf=Object.create(null);
      reply.programs.forEach(function(p) { meta[p.name]=p; });
      var programs=names.map(function(n) {
        var p=byName[n], m=meta[n] || {};
        classOf[n]=p.class;
        return {name:n,folder:U.dirName(m.path || p.path) || root,wave:waveOf[n],size:m.size,
          modified:m.modifiedAt ? m.modifiedAt.slice(0,16).replace('T',' ') : ''};
      });
      var now=new Date(), pad=function(n) { return String(n).padStart(2,'0'); };
      var generated=now.getFullYear()+'-'+pad(now.getMonth()+1)+'-'+pad(now.getDate())+' '+pad(now.getHours())+':'+pad(now.getMinutes());
      var bytes=GR.buildDepsPdf(window.BSPdf,{study:name,root:root,generated:generated,
        programs:programs,order:names,edges:edges,classOf:classOf,byName:byName});
      download(name + '-dependencies.pdf', bytes, 'application/pdf');
    }).catch(function(err) { toast('Export failed: ' + err.message, 'err'); });
  }

  function renderRecent(list) {
    S.recent = list;
    var html = list.slice(0, 8).map(function (s) {
      return '<button type="button" role="menuitem" data-recent="' + U.esc(s.root) + '" title="' + U.esc(s.name + ' — ' + s.root) + '"><span class="menu-label"><strong>' + U.esc(s.name) +
        '</strong> <span class="bs-muted mono">' + U.esc(s.root) + '</span></span></button>';
    }).join('');
    $('studyMenu').innerHTML = (html || '<button type="button" role="menuitem" aria-disabled="true" disabled><span class="menu-label">No recent studies</span></button>') +
      '<div class="menu-sep"></div><button type="button" role="menuitem" data-action="open-study"><span class="menu-label">Open another folder…</span></button>';
    $('emptyRecent').innerHTML = list.slice(0, 5).map(function (s) {
      return '<li><button type="button" class="bs-link" data-recent="' + U.esc(s.root) + '"><strong>' + U.esc(s.name) + '</strong> <span class="mono bs-muted">' + U.esc(s.root) + '</span></button></li>';
    }).join('');
  }

  // A listed study whose folder is gone can be taken off the list.
  function openRecent(root) {
    var missing = null;
    return openStudy(root, '', { onError: function (err) {
      if (err.status === 404) missing = err;
      else toast('Could not open study: ' + err.message, 'err', 6000);
    } }).then(function () {
      if (!missing) return;
      return confirmDialog('Folder not found', '<span class="mono">' + U.esc(root) + '</span> is no longer there. Remove it from the recent studies? No files are deleted.',
        'Remove from list', null, 'Keep').then(function (choice) {
        if (choice === 'ok') return api('DELETE', '/api/studies?root=' + q(root)).then(renderRecent);
      });
    }).catch(function (err) { toast('Could not update the recent studies: ' + err.message, 'err'); });
  }

  /* ------------------------------------------------------------ events */
  function closeMenus() {
    menuVersion += 1;
    document.querySelectorAll('.menu').forEach(function (m) { m.hidden = true; });
    document.querySelectorAll('[aria-haspopup="true"]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
  }

  var menuVersion = 0;
  function toggleMenu(btn, menu) {
    var open = menu.hidden;
    closeMenus();
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
  }

  function wireMenuKeys(btn, menu, prepare) {
    var pending;
    function move(key) {
      var items = Array.from(menu.querySelectorAll('[role^="menuitem"]')).filter(function (item) {
        return !item.hidden && !item.disabled && item.getAttribute('aria-disabled') !== 'true' && item.offsetWidth !== 0;
      });
      if (!items.length) return;
      var i = items.indexOf(document.activeElement);
      if (key === 'Home') i = 0;
      else if (key === 'End') i = items.length - 1;
      else if (i < 0) i = key === 'ArrowUp' ? items.length - 1 : 0;
      else i = (i + (key === 'ArrowUp' ? -1 : 1) + items.length) % items.length;
      items[i].focus();
    }
    function waiting() { return pending && pending.version === menuVersion; }
    function open(key) {
      if (waiting()) {
        if (key) pending.key = key;
        return pending.promise;
      }
      closeMenus();
      var request = { version: menuVersion, key: key };
      function show(ok) {
        if (ok === false || request.version !== menuVersion) return;
        toggleMenu(btn, menu);
        if (request.key) move(request.key);
      }
      var ready = prepare && prepare();
      if (!ready) { show(); return; }
      pending = request;
      request.promise = ready.then(show).finally(function () { if (pending === request) pending = null; });
      return request.promise;
    }
    function onKey(event) {
      var key = event.key;
      if (key === 'Escape' || key === 'Tab') {
        if (menu.hidden && !waiting()) return;
        closeMenus();
        btn.focus();
        if (key === 'Escape') { event.preventDefault(); event.stopPropagation(); }
        return;
      }
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].indexOf(key) < 0) return;
      event.preventDefault();
      event.stopPropagation();
      if (menu.hidden) return open(key);
      move(key);
    }
    btn.addEventListener('click', function () {
      if (!menu.hidden || waiting()) closeMenus();
      else open();
    });
    btn.addEventListener('keydown', onKey);
    menu.addEventListener('keydown', onKey);
  }

  // Main-menu actions that need an open study (Settings, About and Open study do not).
  var STUDY_ACTIONS = ['save-script', 'open-script', 'export-deps-pdf', 'copy-plan', 'domain-order', 'schedule'];
  function prepareMainMenu(menu) {
    menu.querySelectorAll('[data-action]').forEach(function (item) {
      var action = item.getAttribute('data-action');
      if (action === 'schedule') item.disabled = $('btnSchedule').disabled;
      else if (STUDY_ACTIONS.indexOf(action) >= 0) item.disabled = !S.root;
    });
  }

  function menuAction(action) {
    closeMenus();
    if (STUDY_ACTIONS.indexOf(action) >= 0 && !S.root) { toast('Open a study first.', 'warn'); return; }
    if (action === 'open-study') openStudyDialog();
    else if (action === 'schedule') { if (!$('btnSchedule').disabled) openScheduleDialog(null); }
    else if (action === 'save-script') saveRunScript();
    else if (action === 'open-script') openRunScript();
    else if (action === 'export-deps-pdf') { if (S.root) exportDepsPdf(); else toast('Open a study first.', 'warn'); }
    else if (action === 'copy-plan') {
      U.copyText(JSON.stringify(S.plan, null, 2)).then(function (copied) {
        if (copied) toast('Plan copied');
        else toast('Could not copy the plan in this browser.', 'err');
      });
    } else if (action === 'settings') openSettings();
    else if (action === 'domain-order') { if (S.root) openDomainOrder(); else toast('Open a study first.', 'warn'); }
    else if (action === 'about') $('aboutDialog').showModal();
  }

  function setExpanded(on) {
    document.body.classList.toggle('bs-expanded', on);
    ['btnExpand', 'btnLogExpand', 'btnHistoryExpand'].forEach(function (id) {
      $(id).setAttribute('aria-pressed', String(on));
    });
  }

  function historyRunKey(event) {
    if ((event.key !== 'Enter' && event.key !== ' ') || !event.target.matches('.version-head')) return;
    var row = event.target.closest('[data-run]');
    if (!row) return;
    event.preventDefault();
    S.historySel = row.getAttribute('data-run');
    renderHistory();
    var head = $('historyList').querySelector('.version-row.is-selected .version-head');
    if (head) head.focus();
  }

  function bind() {
    window.addEventListener('unhandledrejection', reportUnhandledApiError);
    document.addEventListener('click', function (e) {
      if (!e.target.closest('.menu-wrap')) closeMenus();
      var t;
      if ((t = e.target.closest('[data-export-xlsx]')) && t.getAttribute('data-export-xlsx') === 'log') { exportLogXlsx(); return; }
      if (t && t.getAttribute('data-export-xlsx') === 'history') { exportHistoryXlsx(); return; }
      if ((t = e.target.closest('[data-recent]'))) { closeMenus(); openRecent(t.getAttribute('data-recent')); return; }
      if ((t = e.target.closest('[data-action]'))) { menuAction(t.getAttribute('data-action')); return; }
      if ((t = e.target.closest('[data-focus]'))) { focus(t.getAttribute('data-focus')); return; }
      if ((t = e.target.closest('[data-close]'))) { t.closest('dialog').close(); }
    });
    wireMenuKeys($('btnMainMenu'), $('mainMenu'), function () { prepareMainMenu($('mainMenu')); });
    wireMenuKeys($('btnStudyMenu'), $('studyMenu'), function () {
      return api('GET', '/api/studies').then(renderRecent).catch(function (err) {
        toast('Could not load recent studies: ' + err.message, 'err');
        return false;
      });
    });
    $('skipToPrograms').addEventListener('click', function (e) {
      e.preventDefault();
      if (window.matchMedia('(max-width:1024px)').matches && !document.body.classList.contains('rail-open')) $('btnBurger').click();
      (document.querySelector('#railTree .rail-item') || $('btnOpenStudyEmpty')).focus();
    });
    $('navLabel').addEventListener('click', openStudyDialog);
    $('btnPickFolder').addEventListener('click', openStudyDialog);
    $('btnOpenStudyEmpty').addEventListener('click', openStudyDialog);
    $('btnAbout').addEventListener('click', function () { $('aboutDialog').showModal(); });
    $('btnReleaseNotes').addEventListener('click', showReleaseNotes);
    $('btnRefreshStudy').addEventListener('click', refreshStudy);
    $('btnRun').addEventListener('click', function () { startRun(runOrder()); });
    $('btnRunBar').addEventListener('click', function () { startRun(runOrder()); });
    $('btnCancelRun').addEventListener('click', cancelRun);
    $('btnSchedule').addEventListener('click', function () { openScheduleDialog(null); });
    $('btnNewSchedule').addEventListener('click', function () { if (S.root) openScheduleDialog(null); });
    $('btnBurger').addEventListener('click', function () {
      var open = !document.body.classList.contains('rail-open');
      document.body.classList.toggle('rail-open', open);
      $('btnBurger').setAttribute('aria-expanded', String(open));
    });

    // study dialog
    var studyPathList = document.createElement('datalist');
    studyPathList.id = 'studyPathList';
    $('studyForm').appendChild(studyPathList);
    $('studyPath').setAttribute('list', 'studyPathList');
    $('studyBrowse').setAttribute('aria-live', 'polite');
    $('studyPath').addEventListener('input', studyPathInput);
    $('studyBrowse').addEventListener('click', function (e) {
      var b = e.target.closest('[data-browse]');
      if (b) browseTo(b.getAttribute('data-browse'));
    });
    $('studyPath').addEventListener('keydown', function (e) {
      if (e.key === 'Tab' && !e.shiftKey) browseTo($('studyPath').value);
    });
    // A click on a dialog button blurs the path field first. Re-rendering the
    // folder list on that 'change' would move the buttons before the click lands.
    $('studyForm').addEventListener('pointerdown', function (e) { S.studyPointerDown = !!e.target.closest('button'); });
    document.addEventListener('pointerup', function () { setTimeout(function () { S.studyPointerDown = false; }, 0); });
    $('studyPath').addEventListener('change', studyPathChanged);
    $('studyBatchName').addEventListener('input', function () { S.batchNameEdited = true; });
    $('studyForm').addEventListener('submit', submitStudyDialog);

    // tabs
    $('tabs').addEventListener('click', function (e) {
      var b = e.target.closest('[data-tab]');
      if (b && S.root) setTab(b.getAttribute('data-tab'));
    });

    // rail
    $('programFilter').addEventListener('input', function () { S.railFilter = this.value; renderRail(); });
    $('btnSubfolders').addEventListener('click', function () {
      S.showSubfolders = !S.showSubfolders;
      try { localStorage.setItem('bs-show-subfolders', String(S.showSubfolders)); } catch (e) { /* storage unavailable */ }
      renderRail();
      renderOrder();
    });
    $('btnSelectAll').addEventListener('click', function () {
      var all = S.programs.every(function (p) { return S.selected[p.name]; });
      selectBy(all ? 'none' : 'all');
    });
    $('classChips').addEventListener('click', function (e) {
      var b = e.target.closest('[data-chip]');
      if (!b) return;
      var c = b.getAttribute('data-chip');
      S.chips[c] = S.chips[c] === false;
      renderAll();
    });
    $('railTree').addEventListener('click', function (e) {
      var g = e.target.closest('[data-group]');
      if (g) { var c = g.getAttribute('data-group'); S['collapsed_' + c] = !S['collapsed_' + c]; renderRail(); return; }
      var chk = e.target.closest('[data-check]');
      if (chk) { var name = chk.getAttribute('data-check'); toggleProgram(name, chk.checked); scrollOrderTo(name, 'center'); return; }
      var item = e.target.closest('.rail-item');
      if (item) focus(item.getAttribute('data-name'), { center: true });
    });
    $('railTree').addEventListener('keydown', function (e) {
      if (e.target.closest('[data-check]')) return;
      var item = e.target.closest('.rail-item');
      if (item && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); focus(item.getAttribute('data-name'), { center: true }); }
    });

    // run order
    wireMenuKeys($('btnOrderMode'), $('orderMenu'));
    $('orderMenu').addEventListener('click', function (e) {
      var b = e.target.closest('[data-order]');
      if (!b) return;
      closeMenus();
      S.manualOrder = [];
      var mode = b.getAttribute('data-order');
      setMode(mode);
      if (mode === 'changed') selectChanged();
      $('btnOrderMode').focus();
    });
    document.querySelector('.bs-select-links').addEventListener('click', function (e) {
      var b = e.target.closest('[data-select]');
      if (b) selectBy(b.getAttribute('data-select'));
    });
    $('btnUp').addEventListener('click', function () { moveFocus(-1); });
    $('btnDown').addEventListener('click', function () { moveFocus(1); });
    $('btnFixOrder').addEventListener('click', fixOrder);
    // A press on a row also focuses it. Drawing the table again then would cancel a drag, so wait for the click.
    var rowPressed = false;
    $('runTable').addEventListener('pointerdown', function () { rowPressed = true; });
    ['pointerup', 'pointercancel'].forEach(function (type) {
      document.addEventListener(type, function () { rowPressed = false; });
    });
    $('runTable').addEventListener('focusin', function (event) {
      var row = event.target;
      if (rowPressed || !row.matches('tr.bs-row')) return;
      var name = row.getAttribute('data-name');
      if (S.focus !== name) focus(name, { focusRow: true });
    });
    $('runTable').addEventListener('keydown', function (event) {
      var row = event.target, key = event.key;
      if (!row.matches('tr.bs-row') || event.ctrlKey || event.metaKey) return;
      if (['ArrowUp', 'ArrowDown', ' ', 'Enter'].indexOf(key) < 0) return;
      var name = row.getAttribute('data-name');
      event.preventDefault();
      event.stopPropagation();
      if (key === 'Enter') { focus(name); setTab('program'); return; }
      if (key === ' ') {
        toggleProgram(name, !S.selected[name]);
        scrollOrderTo(name, 'nearest', true);
        return;
      }
      var delta = key === 'ArrowUp' ? -1 : 1;
      if (event.altKey) {
        moveFocus(delta);
        scrollOrderTo(name, 'nearest', true);
        return;
      }
      var visible = order().filter(orderVisible);
      var next = visible[Math.max(0, Math.min(visible.length - 1, visible.indexOf(name) + delta))];
      if (next && next !== name) focus(next, { focusRow: true });
    });
    $('runTable').addEventListener('click', function (e) {
      var t;
      if ((t = e.target.closest('[data-select-all]'))) {
        var visible = order().filter(orderVisible);
        S.linked = {};
        visible.forEach(function (n) { S.selected[n] = t.checked; });
        S.logDrill = null; if (S.tab === 'log') showLogTab();
        renderRail(); renderOrder(); return;
      }
      if ((t = e.target.closest('[data-select]'))) { toggleProgram(t.getAttribute('data-select'), t.checked); return; }
      if ((t = e.target.closest('[data-open]'))) { focus(t.getAttribute('data-open')); setTab('program'); return; }
      if ((t = e.target.closest('[data-log]'))) {
        var name = t.getAttribute('data-log');
        S.focus = name;
        S.logFor = null;
        S.logDrill = name;
        setTab('log');
        renderCards(); renderRail(); renderOrder();
        return;
      }
      if ((t = e.target.closest('tr.bs-row'))) focus(t.getAttribute('data-name'), { focusRow: true });
    });
    var dragName = null;
    $('runTable').addEventListener('dragstart', function (e) {
      var row = e.target.closest('tr.bs-row');
      if (!row || isRunning()) return;
      dragName = row.getAttribute('data-name');
      row.classList.add('is-dragging');
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', dragName);
    });
    $('runTable').addEventListener('dragover', function (e) {
      var row = e.target.closest('tr.bs-row');
      if (!row || !dragName) return;
      e.preventDefault();
      var after = e.offsetY > row.offsetHeight / 2;
      document.querySelectorAll('#runTable tr').forEach(function (r) { r.classList.remove('drop-before', 'drop-after'); });
      row.classList.add(after ? 'drop-after' : 'drop-before');
    });
    $('runTable').addEventListener('drop', function (e) {
      var row = e.target.closest('tr.bs-row');
      if (!row || !dragName) return;
      e.preventDefault();
      var after = row.classList.contains('drop-after');
      if (S.mode !== 'manual') setMode('manual');
      S.manualOrder = RL.moveTo(order(), dragName, row.getAttribute('data-name'), after);
      dragName = null;
      renderOrder();
      renderRail();
    });
    $('runTable').addEventListener('dragend', function () { dragName = null; renderOrder(); });
    var executionModes = document.querySelector('.bs-mode-seg');
    var modeButtons = Array.from(executionModes.querySelectorAll('[data-mode]'));
    function selectExecutionMode(b) {
      if (!b || b.disabled) return;
      S.execMode = b.getAttribute('data-mode');
      syncExecutionMode();
      updateRunOptions();
      saveRunOptions();
    }
    executionModes.addEventListener('click', function (e) { selectExecutionMode(e.target.closest('[data-mode]')); });
    executionModes.addEventListener('keydown', function (e) {
      var delta = e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : e.key === 'ArrowUp' || e.key === 'ArrowLeft' ? -1 : 0;
      var index = modeButtons.indexOf(e.target);
      if (!delta || index < 0 || e.target.disabled) return;
      e.preventDefault();
      e.stopPropagation();
      var next = modeButtons[(index + delta + modeButtons.length) % modeButtons.length];
      selectExecutionMode(next);
      next.focus();
    });
    ['optWorkers', 'optPolicy', 'optProduction'].forEach(function (id) { $(id).addEventListener('change', saveRunOptions); });
    updateRunOptions();

    // program tab
    $('btnRunThis').addEventListener('click', function () { if (S.focus) startRun([S.focus]); });
    $('btnRunFromHere').addEventListener('click', function () {
      if (!S.focus) return;
      var list = RL.downstreamOf(S.focus, S.plan.edges, order());
      startRun(list);
    });
    $('programView').addEventListener('click', function (e) {
      var io = e.target.closest('[data-goto]');
      if (io && io.getAttribute('data-goto')) focus(io.getAttribute('data-goto'));
    });
    $('btnSplit').addEventListener('click', function () {
      S.split = !S.split;
      this.setAttribute('aria-pressed', String(S.split));
      $('splitLogView').hidden = !S.split;
      $('programSplit').classList.toggle('is-split', S.split);
      if (S.split) renderSplitLog();
    });
    $('splitLogView').addEventListener('click', function (e) {
      var line = e.target.closest('.log-line');
      if (!line || !S.programPayload) return;
      var n = PG.matchEcho(line.querySelector('.lt').textContent, S.programPayload.text);
      if (n) {
        var target = $('P' + n);
        $('programView').querySelectorAll('.is-target').forEach(function (x) { x.classList.remove('is-target'); });
        target.classList.add('is-target');
        target.scrollIntoView({ block: 'center', behavior: 'smooth' });
        setTimeout(function () { target.classList.remove('is-target'); }, 1600);
      }
    });
    $('btnProgramSearch').addEventListener('click', function () {
      if ($('programSearch').hidden) openProgramSearch();
      else closeProgramSearch();
    });
    $('programSearchInput').addEventListener('input', function () { programSearch(0); });
    $('programSearchInput').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); programSearch(e.shiftKey ? -1 : 1); } });
    document.querySelector('#programSearch').addEventListener('click', function (e) {
      var b = e.target.closest('[data-psearch]');
      if (!b) return;
      var action = b.getAttribute('data-psearch');
      if (action === 'close') closeProgramSearch();
      else programSearch(action === 'prev' ? -1 : 1);
    });
    $('btnExpand').addEventListener('click', function () {
      setExpanded(!document.body.classList.contains('bs-expanded'));
    });
    $('btnLogExpand').addEventListener('click', function () { setExpanded(!document.body.classList.contains('bs-expanded')); });
    $('btnHistoryExpand').addEventListener('click', function () { setExpanded(!document.body.classList.contains('bs-expanded')); });

    // log tab
    $('logNav').addEventListener('click', function (e) {
      var b = e.target.closest('[data-nav]');
      if (!b) return;
      jumpLog(b.closest('[data-kind]').getAttribute('data-kind'), b.getAttribute('data-nav') === 'next' ? 1 : -1);
    });
    $('logCounts').addEventListener('click', function (e) {
      var b = e.target.closest('[data-only]');
      if (!b || !S.logModel) return;
      var kind = b.getAttribute('data-only');
      var same = S.logModel.state.only === kind;
      S.logModel.onlyIssues(same ? null : kind);
      $('logOnlyIssues').checked = !same;
      document.querySelectorAll('#logCounts [data-only]').forEach(function (x) { x.setAttribute('aria-pressed', String(!same && x === b)); });
      paintLog(function () { if (!same) jumpLog(kind === 'note' ? 'note' : kind, 1); });
    });
    $('logOnlyIssues').addEventListener('change', function () {
      if (!S.logModel) return;
      S.logModel.onlyIssues(this.checked ? 'all' : null);
      paintLog();
    });
    $('logView').addEventListener('click', function (e) {
      var gap = e.target.closest('[data-gap]');
      if (gap && S.logModel) {
        var r = gap.getAttribute('data-gap').split('-');
        S.logModel.expandGap(+r[0], +r[1]);
        paintLog();
        return;
      }
      var ln = e.target.closest('a.ln');
      if (ln) {
        e.preventDefault();
        history.replaceState(null, '', ln.getAttribute('href'));
        scrollToLine(+ln.closest('.log-line').dataset.n);
      }
    });
    $('btnLogSearch').addEventListener('click', function () { toggleLogSearch(); });
    $('logSearchInput').addEventListener('input', function () { runLogSearch(true); });
    $('logSearchInput').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); stepSearch(e.shiftKey ? -1 : 1); }
      if (e.key === 'Escape') toggleLogSearch(false);
    });
    function stepSearch(dir) {
      if (!S.logModel) return;
      var n = dir > 0 ? S.logModel.searchNext() : S.logModel.searchPrev();
      updateLogNav();
      if (n != null) {
        $('logView').querySelectorAll('.log-hit.is-current').forEach(function (x) { x.classList.remove('is-current'); });
        paintLog(function () { scrollToLine(n); });
      }
    }
    document.querySelector('#logSearch').addEventListener('click', function (e) {
      var b = e.target.closest('[data-lsearch]');
      if (!b) return;
      var a = b.getAttribute('data-lsearch');
      if (a === 'close') toggleLogSearch(false); else stepSearch(a === 'next' ? 1 : -1);
    });
    ['logCaseBtn', 'logRegexBtn'].forEach(function (id) {
      $(id).addEventListener('click', function () {
        this.setAttribute('aria-pressed', String(this.getAttribute('aria-pressed') !== 'true'));
        runLogSearch(true);
      });
    });

    // issues card
    $('issueList').addEventListener('click', function (e) {
      var li = e.target.closest('[data-issue-line]');
      if (!li || !S.focus) return;
      var n = +li.getAttribute('data-issue-line');
      setTab('log');
      if (S.logFor === S.focus && S.logModel) { S.logModel.goTo(n); scrollToLine(n); }
      else {
        S.logFor = null;
        openLog(S.focus);
        setTimeout(function () { scrollToLine(n); }, 600);
      }
    });

    // graph
    if (!$('depsSearch')) {
      var depsSearch = document.createElement('input');
      depsSearch.type = 'search';
      depsSearch.className = 'mini-search dep-search';
      depsSearch.id = 'depsSearch';
      depsSearch.placeholder = 'Search text for items in dependencies';
      depsSearch.setAttribute('aria-label', 'Search dependencies');
      depsSearch.autocomplete = 'off';
      depsSearch.spellcheck = false;
      depsSearch.value = S.depsSearch;
      depsSearch.hidden = S.depsView !== 'list';
      document.querySelector('.tab-panel[data-panel="deps"] .grid-toolbar-left').prepend(depsSearch);
      depsSearch.addEventListener('input', function () { S.depsSearch = this.value; renderGraph(); });
      depsSearch.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') { e.preventDefault(); this.value = ''; S.depsSearch = ''; renderGraph(); }
      });
    }
    if (!$('graphTip')) {
      var graphTip = document.createElement('div');
      graphTip.id = 'graphTip';
      graphTip.className = 'bs-graph-tip';
      graphTip.setAttribute('role', 'tooltip');
      graphTip.hidden = true;
      document.querySelector('.tab-panel[data-panel="deps"]').appendChild(graphTip);
    }
    $('depsViewSeg').addEventListener('click', function (e) {
      var button = e.target.closest('[data-view]');
      if (button) { S.depsView = button.getAttribute('data-view'); renderGraph(); }
    });
    $('depsViewSeg').addEventListener('keydown', function (e) {
      var buttons = Array.from(this.querySelectorAll('[data-view]'));
      var index = buttons.indexOf(e.target);
      if (index < 0 || ['ArrowLeft', 'ArrowRight', 'Home', 'End'].indexOf(e.key) < 0) return;
      e.preventDefault();
      index = e.key === 'Home' ? 0 : e.key === 'End' ? buttons.length - 1 : (index + (e.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
      S.depsView = buttons[index].getAttribute('data-view');
      renderGraph();
      buttons[index].focus();
    });
    ['mouseover', 'focusin', 'mouseout', 'focusout'].forEach(function (type) {
      $('graphWrap').addEventListener(type, function (e) {
        var node = e.target.closest('.bs-node');
        if (!node || node.contains(e.relatedTarget)) return;
        previewGraph(node, type === 'mouseout' || type === 'focusout');
      });
    });
    $('graphWrap').addEventListener('click', function (e) {
      if (handleGraphAction(e)) return;
      hideGraphTip();
      if (e.target.closest('[data-deps-all]')) { S.depsFocus = null; renderGraph(); return; }
      var node = e.target.closest('.bs-node, .dep-card');
      if (node) depsNodeClick(node.getAttribute('data-name'), e.detail);
    });
    $('graphWrap').addEventListener('keydown', function (e) {
      if ((e.key === 'Enter' || e.key === ' ') && handleGraphAction(e)) return;
      var node = e.target.closest('.bs-node, .dep-card');
      if (node && (e.key === 'Enter' || e.key === ' ')) {
        e.preventDefault();
        var name = node.getAttribute('data-name');
        toggleDepsFocus(name);
        focusGraphNode(name);
      }
    });
    ['mouseover', 'focusin', 'mouseout', 'focusout'].forEach(function (type) {
      $('graphWrap').addEventListener(type, function (e) {
        var button = e.target.closest('[data-act]');
        if (!button || button.contains(e.relatedTarget)) return;
        if (type === 'mouseover' || type === 'focusin') showGraphTip(button);
        else hideGraphTip();
      });
    });
    $('graphWrap').addEventListener('scroll', hideGraphTip);
    $('btnGraphFit').addEventListener('click', function () {
      this.setAttribute('aria-pressed', String(this.getAttribute('aria-pressed') !== 'true'));
      renderGraph();
    });
    $('graphDatasets').addEventListener('change', function () { S.graphDatasets = this.checked; renderGraph(); });
    $('graphSelectedOnly').addEventListener('change', function () { S.graphSelectedOnly = this.checked; renderGraph(); });
    $('btnGraphExport').addEventListener('click', exportDepsPdf);

    // history
    wireMenuKeys($('btnHistoryScope'), $('historyScopeMenu'));
    $('historyScopeMenu').addEventListener('click', function (e) {
      var item = e.target.closest('[data-scope]');
      if (!item || item.disabled) return;
      S.historyScope = item.getAttribute('data-scope');
      closeMenus();
      updateHistoryScope();
      clearTimeout(historySearchTimer);
      S.historySearchToken = (S.historySearchToken || 0) + 1;
      S.historyDetailToken = (S.historyDetailToken || 0) + 1;
      S.runs = [];
      S.historyMatches = [];
      S.historyRecord = null;
      $('historyList').innerHTML = '<div class="history-empty">Loading runs…</div>';
      paintHistoryDetail(null);
      loadRuns().catch(function (err) { toast('Could not load history: ' + err.message, 'err'); });
      $('btnHistoryScope').focus();
    });
    $('btnHistorySearch').addEventListener('click', function () { toggleHistorySearch(); });
    $('historySearchInput').addEventListener('input', function () {
      clearTimeout(historySearchTimer);
      S.historySearchToken += 1;
      S.historyDetailToken = (S.historyDetailToken || 0) + 1;
      S.historyQuery = this.value;
      S.historySearching = !!S.historyQuery;
      updateHistoryCounter();
      if (!S.historyQuery) searchHistory();
      else historySearchTimer = setTimeout(searchHistory, 150);
    });
    $('historySearch').addEventListener('click', function (e) {
      var button = e.target.closest('[data-hsearch]');
      if (button) stepHistorySearch(button.getAttribute('data-hsearch') === 'prev' ? -1 : 1);
    });
    $('btnHistorySplit').addEventListener('click', function () {
      S.historySplit = !S.historySplit;
      document.querySelector('.history-split').classList.toggle('is-stacked', !S.historySplit);
      this.setAttribute('aria-pressed', String(S.historySplit));
      try { localStorage.setItem('bs-history-split', String(S.historySplit)); } catch (e) { /* storage unavailable */ }
    });
    $('btnHistoryExpandAll').addEventListener('click', function () {
      var runs = historyRunsToExpand();
      if (!runs.length) return;
      var collapse = runs.every(function (run) { return S.historyOpen[run.runId]; });
      S.historyOpen = {};
      if (!collapse) runs.forEach(function (run) { S.historyOpen[run.runId] = true; });
      renderHistory();
    });
    $('historyList').addEventListener('click', function (e) {
      var toggle = e.target.closest('[data-toggle-run]');
      if (toggle) {
        var id = toggle.getAttribute('data-toggle-run');
        S.historyOpen[id] = !S.historyOpen[id];
        renderHistory();
        return;
      }
      var row = e.target.closest('[data-run]');
      if (row) { S.historySel = row.getAttribute('data-run'); renderHistory(); }
    });
    $('historyList').addEventListener('keydown', historyRunKey);
    $('historyDetail').addEventListener('click', function (e) {
      var b = e.target.closest('[data-rerun]');
      if (b && S.historyRecord) {
        var progs = S.historyRecord.programs;
        var list = b.getAttribute('data-rerun') === 'failed'
          ? progs.filter(function (p) { return p.status !== 'Ran'; }).map(function (p) { return p.name; })
          : progs.map(function (p) { return p.name; });
        list = list.filter(function (n) { return S.byName[n]; });
        if (!list.length) { toast('Nothing to re-run: every program ran.', 'warn'); return; }
        startRun(S.plan.order.filter(function (n) { return list.indexOf(n) >= 0; }));
        return;
      }
      var open = e.target.closest('[data-open]');
      if (open) { focus(open.getAttribute('data-open')); setTab('log'); }
    });

    // schedules
    $('scheduleList').addEventListener('click', function (e) {
      var b = e.target.closest('[data-sch]');
      if (!b) return;
      var id = b.closest('[data-schedule]').getAttribute('data-schedule');
      var rec = S.schedules.filter(function (s) { return s.id === id; })[0];
      var act = b.getAttribute('data-sch');
      if (act === 'edit') openScheduleDialog(rec);
      else if (act === 'run') {
        prepareRunChime();
        api('POST', '/api/schedules/' + q(id) + '/run-now').then(function (r) {
          toast('Scheduled run started');
          attachRun(r.runId, true);
          loadSchedules();
        }).catch(function (err) { toast(err.message, 'err'); });
      } else if (act === 'toggle') {
        api('POST', '/api/schedules/' + q(id) + '/enable', { enabled: !rec.enabled }).then(loadSchedules)
          .catch(function (err) { toast('Could not ' + (rec.enabled ? 'pause' : 'resume') + ' schedule: ' + err.message, 'err'); });
      }
    });
    document.querySelector('.bs-sch-type').addEventListener('click', function (e) {
      var b = e.target.closest('[data-type]');
      if (b) { S.scheduleType = b.getAttribute('data-type'); syncScheduleForm(); }
    });
    $('schDays').addEventListener('click', function (e) {
      var b = e.target.closest('[data-day]');
      if (!b) return;
      var d = b.getAttribute('data-day');
      var i = S.scheduleDays.indexOf(d);
      if (i >= 0) S.scheduleDays.splice(i, 1); else S.scheduleDays.push(d);
      syncScheduleForm();
    });
    ['schInterval', 'schWeekdays', 'schDayOfMonth', 'schTime', 'schStart', 'schEnd', 'schSelection'].forEach(function (id) {
      $(id).addEventListener('change', syncScheduleForm);
      $(id).addEventListener('input', syncScheduleForm);
    });
    $('scheduleForm').addEventListener('submit', function (e) { e.preventDefault(); saveSchedule(); });
    $('schRemove').addEventListener('click', function () {
      var rec = S.editingSchedule;
      if (!rec || $('schSubmit').disabled) return;
      return confirmDialog('Remove schedule', 'Remove ' + U.esc(rec.name) + '? This cannot be undone.', 'Remove').then(function (choice) {
        if (choice !== 'ok') return;
        $('schError').hidden = true;
        return api('DELETE', '/api/schedules/' + q(rec.id)).then(function () {
          $('scheduleDialog').close();
          toast('Schedule removed');
          loadSchedules();
        });
      }).catch(function (err) { showScheduleError('Could not remove schedule: ' + err.message); });
    });
    $('schOsCommand').addEventListener('click', function () { showOsCommand(S.editingSchedule); });
    $('osSeg').addEventListener('click', function (e) {
      var b = e.target.closest('[data-os]');
      if (b && S.osSchedule) showOsCommand(S.osSchedule, b.getAttribute('data-os'));
    });
    $('osCopy').addEventListener('click', function () {
      var command = $('osCommand');
      U.copyText(command.textContent).then(function (copied) {
        if (copied) { toast('Command copied'); return; }
        var selection = window.getSelection();
        if (selection) {
          var range = document.createRange();
          range.selectNodeContents(command);
          selection.removeAllRanges();
          selection.addRange(range);
        }
        toast('Could not copy. Press Ctrl+C (Cmd+C on a Mac).', 'err');
      });
    });

    // settings + domain order
    $('setLanguage').addEventListener('change', function () { selectSettingsLanguage(this.value); });
    $('settingsLangSeg').addEventListener('click', function (e) {
      var button = e.target.closest('[data-lang]');
      if (button) selectSettingsLanguage(button.getAttribute('data-lang'));
    });
    $('settingsLangSeg').addEventListener('keydown', function (e) {
      var buttons = Array.from(this.querySelectorAll('[data-lang]'));
      var index = buttons.indexOf(e.target);
      if (index < 0 || ['ArrowLeft', 'ArrowRight', 'Home', 'End'].indexOf(e.key) < 0) return;
      e.preventDefault();
      index = e.key === 'Home' ? 0 : e.key === 'End' ? buttons.length - 1 : (index + (e.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
      selectSettingsLanguage(buttons[index].getAttribute('data-lang'));
      buttons[index].focus();
    });
    $('btnROptionsDefault').addEventListener('click', function () {
      $('setROptions').value = (S.settings && S.settings.rInfo && S.settings.rInfo.defaultOptions) || '--verbose --slave';
    });
    $('btnPyOptionsDefault').addEventListener('click', function () {
      if (S.settings && S.settings.pyInfo) $('setPyOptions').value = S.settings.pyInfo.defaultOptions;
    });
    $('settingsForm').addEventListener('submit', saveSettings);
    $('settingsDialog').addEventListener('cancel', function (e) {
      if ($('btnSaveSettings').disabled) e.preventDefault();
    });
    $('domainForm').addEventListener('submit', function (e) { e.preventDefault(); saveDomainOrder(); });

    // keyboard
    document.addEventListener('keydown', function (e) {
      if (document.querySelector('dialog[open]')) return;
      if (e.key === 'Escape' && document.querySelector('.menu:not([hidden])')) return;
      if (S.tab === 'program' && e.key === 'Escape' && !$('programSearch').hidden) {
        e.preventDefault();
        closeProgramSearch();
        return;
      }
      if (S.tab === 'deps' && e.key === 'Escape' && S.depsFocus && !document.querySelector('.menu:not([hidden])')) {
        var graphName = S.depsFocus;
        e.preventDefault();
        S.depsFocus = null;
        renderGraph();
        focusGraphNode(graphName);
        return;
      }
      if (e.key === 'Escape' && document.body && document.body.classList.contains('bs-expanded')) {
        var issuesSearch = $('logIssuesSearch');
        var searching = S.tab === 'log' && (S.logIssuesExpanded || !$('logSearch').hidden || (issuesSearch && !issuesSearch.hidden)) ||
          S.tab === 'history' && !$('historySearch').hidden;
        if (!searching) {
          e.preventDefault();
          setExpanded(false);
          return;
        }
      }
      if (S.tab === 'order' && e.target.closest && e.target.closest('tr.bs-row')) return;
      var mod = e.ctrlKey || e.metaKey;
      if (S.tab === 'log') {
        if (e.key === 'F8') { e.preventDefault(); jumpLog('error', e.shiftKey ? -1 : 1); }
        else if (e.key === 'F7') { e.preventDefault(); jumpLog('warning', e.shiftKey ? -1 : 1); }
        else if (mod && e.key.toLowerCase() === 'f') {
          e.preventDefault();
          if ($('logSummary') && !$('logSummary').hidden) {
            toggleLogIssuesSearch(true);
            if ($('logIssuesSearchInput')) $('logIssuesSearchInput').focus();
          } else toggleLogSearch(true);
        }
        else if (e.key === 'Escape') {
          if ($('logSummary') && !$('logSummary').hidden) {
            e.preventDefault();
            if (S.logIssuesExpanded) { setLogIssuesExpanded(false); $('btnLogIssuesExpand').focus(); }
            else toggleLogIssuesSearch(false);
          } else toggleLogSearch(false);
        }
      } else if (S.tab === 'history') {
        if (mod && e.key.toLowerCase() === 'f') { e.preventDefault(); toggleHistorySearch(true); $('historySearchInput').focus(); }
        else if (e.key === 'Escape') { e.preventDefault(); toggleHistorySearch(false); }
        else if (e.key === 'Enter' && e.target === $('historySearchInput')) { e.preventDefault(); stepHistorySearch(e.shiftKey ? -1 : 1); }
      } else if (S.tab === 'program' && mod && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        openProgramSearch();
      } else if (S.tab === 'order' && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
        e.preventDefault();
        moveFocus(e.key === 'ArrowUp' ? -1 : 1);
      } else if (S.tab === 'order' && !mod && !e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown') &&
        !/input|select|textarea/i.test((e.target.tagName || ''))) {
        var ord = order().filter(function (n) { return S.chips[S.byName[n].class] !== false; });
        var i = ord.indexOf(S.focus);
        var next = ord[Math.max(0, Math.min(ord.length - 1, i + (e.key === 'ArrowUp' ? -1 : 1)))];
        if (next) { e.preventDefault(); focus(next); }
      } else if (S.tab === 'order' && e.key === ' ' && S.focus && !/input|select|textarea|button/i.test(e.target.tagName || '')) {
        e.preventDefault();
        toggleProgram(S.focus, !S.selected[S.focus]);
      }
    });
  }

  /* -------------------------------------------------------------- init */
  function init() {
    try { S.showSubfolders = localStorage.getItem('bs-show-subfolders') !== 'false'; } catch (e) { S.showSubfolders = true; }
    try { S.historySplit = localStorage.getItem('bs-history-split') !== 'false'; } catch (e) { S.historySplit = true; }
    document.querySelector('.history-split').classList.toggle('is-stacked', !S.historySplit);
    $('btnHistorySplit').setAttribute('aria-pressed', String(S.historySplit));
    bind();
    S.historyIdentityReady = api('GET', '/api/whoami').then(function (me) {
      if (!me || !me.id) throw new Error('Missing user id');
      S.me = me;
    }).catch(function () {
      S.me = null;
      S.historyScope = 'all';
    }).then(updateHistoryScope);
    var versionReady = api('GET', '/api/version').then(function (v) {
      S.serverOs = v.os;
      if (v.os === 'windows') $('studyPath').placeholder = 'C:\\studies\\xyz101';
      var ext = S.serverOs === 'windows' ? '.bat' : '.sh';
      $('saveScriptLabel').textContent = 'Save run script (' + ext + ')';
      $('openScriptLabel').textContent = 'Open run script (' + ext + ')';
      document.querySelector('#mainMenu [data-action="save-script"]').hidden = false;
      checkRunScript();
      if (v.sampleRoot) S.sampleRoot = v.sampleRoot;
      S.version = v.version;
      S.displayVersion = v.displayVersion || 'v' + v.version;
      if ($('releaseNotesDialog').open) $('releaseNotesVersion').textContent = S.displayVersion;
      $('aboutVersion').textContent = S.displayVersion;
      var build = $('aboutBuild');
      if (!build) {
        build = document.createElement('p');
        build.id = 'aboutBuild';
        build.className = 'about-build';
        $('aboutVersion').after(build);
      }
      build.textContent = v.buildDate ? 'Build date: ' + v.buildDate : 'Build date unavailable';
    });
    // The last-study key needs sampleRoot, so wait for the version reply.
    Promise.all([api('GET', '/api/studies'), versionReady.catch(function () {})]).then(function (replies) {
      renderRecent(replies[0]);
      var last = null;
      try { last = localStorage.getItem(lastStudyKey()); } catch (e) { last = null; }
      var params = new URLSearchParams(location.search);
      var root = params.get('root') || last;
      function openSample() {
        if (S.sampleRoot && !S.root) return openStudy(S.sampleRoot);
      }
      if (root) {
        return openStudy(root).then(function (ok) {
          // The remembered study is gone or no longer opens: forget it and fall back to the sample study.
          if (ok || params.get('root') || S.root) return;
          try { localStorage.removeItem(lastStudyKey()); } catch (e) { /* storage unavailable */ }
          return openSample();
        });
      }
      // First open (no ?root= and no last study): open the bundled sample study with its programs selected.
      return openSample();
    });
  }

  window.BatchStudio = { state: S, openStudy: openStudy, setTab: setTab, focus: focus };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
