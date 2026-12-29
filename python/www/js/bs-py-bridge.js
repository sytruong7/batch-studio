/*
 * Batch Studio - Python edition: the browser side of the HTTP server.
 *
 * The app's own code (bs-app.js and friends) is byte for byte the R edition's.
 * It calls fetch('/api/...'); this script, loaded before it, wraps window.fetch
 * so those calls resolve against the page's base URL (the app also works under a
 * proxy or Posit Connect path such as /content/<id>/), and adds what the R
 * edition's Shiny bridge (bs-shiny-bridge.js) adds to the same page:
 *
 *   - scan progress: POST api/scan carries X-BS-Scan-Id and api/scan-progress
 *     is polled while it runs; each change is dispatched as the window event
 *     'bs-scan-progress' that bs-app.js already listens for
 *   - a lost server shows the amber banner and sets BSBridge.state.disconnected
 *     (bs-app.js reloads the page once the server answers again)
 *   - access denied (BATCH_STUDIO_USERS) reuses the confirm dialog
 *   - the menu's Exit Batch Studio item (POST api/exit), menu icons, and the
 *     Posit Connect tab in the OS-command dialog
 *
 * Pattern: Migrate Studio R edition, www/js/mig-shiny-bridge.js
 * (Copyright (c) 2026 Meta-Xceed, Inc., SPDX-License-Identifier: Apache-2.0).
 */
(function (root) {
  'use strict';

  var ROUTES = [/^api\//];
  var SCAN_ROUTE = /^api\/scan(?:[?]|$)/;
  var POLL_MS = 250;

  var doc = root.document;
  var nativeFetch = root.fetch ? root.fetch.bind(root) : null;
  var state = { installed: false, disconnected: false, exiting: false, denied: false, scans: 0, seq: 0 };

  /* ----------------------------------------------------------- routing */
  function basePath() {
    var path;
    try { path = new URL(doc.baseURI).pathname; } catch (e) { path = '/'; }
    return path.slice(0, path.lastIndexOf('/') + 1);
  }

  function isApi(rel) {
    for (var i = 0; i < ROUTES.length; i++) if (ROUTES[i].test(rel)) return true;
    return false;
  }

  // 'api/...' plus the query string, or null when the URL is not an API call.
  function routeFor(input) {
    var url = typeof input === 'string' ? input : (input && input.url) || String(input || '');
    var u;
    try { u = new URL(url, doc.baseURI); } catch (e) { return null; }
    if (root.location && u.origin !== root.location.origin) return null;
    var base = basePath();
    var rel = null;
    if (u.pathname.indexOf(base) === 0 && isApi(u.pathname.slice(base.length))) rel = u.pathname.slice(base.length);
    else if (isApi(u.pathname.replace(/^\/+/, ''))) rel = u.pathname.replace(/^\/+/, '');
    if (rel === null) return null;
    return rel + (u.search || '');
  }

  function urlFor(rel) { return basePath() + rel; }

  function fail(message) {
    var err = new TypeError(message);
    err.fromApi = true;
    return err;
  }

  /* ------------------------------------------------------ scan progress */
  function dispatchProgress(detail) {
    if (typeof root.dispatchEvent === 'function' && typeof root.CustomEvent === 'function') {
      root.dispatchEvent(new root.CustomEvent('bs-scan-progress', { detail: detail }));
    }
  }

  function watchScan(token) {
    var last = '';
    var stopped = false;
    function poll() {
      if (stopped) return;
      nativeFetch(urlFor('api/scan-progress?id=' + encodeURIComponent(token)), { cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (detail) {
          if (stopped || !detail || detail.total === undefined) return;
          var key = JSON.stringify(detail);
          if (key !== last) { last = key; dispatchProgress(detail); }
        })
        .catch(function () { /* the scan request itself reports a lost server */ })
        .then(function () { if (!stopped) setTimeout(poll, POLL_MS); });
    }
    setTimeout(poll, POLL_MS);
    return function stop() { stopped = true; };
  }

  /* ---------------------------------------------------------------- fetch */
  function headersWith(init, name, value) {
    var out = {};
    var h = init.headers;
    if (h && typeof h.forEach === 'function' && !Array.isArray(h)) h.forEach(function (v, k) { out[k] = v; });
    else if (Array.isArray(h)) h.forEach(function (pair) { out[pair[0]] = pair[1]; });
    else if (h) Object.keys(h).forEach(function (k) { out[k] = h[k]; });
    out[name] = value;
    return out;
  }

  function bridgedFetch(input, init) {
    var rel = routeFor(input);
    if (rel === null) return nativeFetch(input, init);
    if (state.exiting) return Promise.reject(fail('Batch Studio has stopped.'));
    init = Object.assign({}, init || {});
    if (!init.method && input && typeof input === 'object' && input.method) init.method = input.method;
    if (init.cache === undefined) init.cache = 'no-store';
    var stop = null;
    var method = (init.method || 'GET').toUpperCase();
    if (method === 'POST' && SCAN_ROUTE.test(rel)) {
      var token = 'scan-' + (++state.seq) + '-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
      init.headers = headersWith(init, 'X-BS-Scan-Id', token);
      state.scans += 1;
      stop = watchScan(token);
    }
    return nativeFetch(urlFor(rel), init).then(function (response) {
      if (stop) stop();
      if (state.disconnected) clearDisconnected();
      return response;
    }, function () {
      if (stop) stop();
      if (!state.exiting) {
        state.disconnected = true;
        showDisconnected();
      }
      throw fail('Batch Studio lost its connection to the server. Reload the page.');
    });
  }

  /* ------------------------------------------------ banners and dialogs */
  function showDisconnected() {
    var el = doc.getElementById('banner');
    if (!el) return;
    el.hidden = false;
    el.className = 'banner banner-warn';
    var mark = doc.getElementById('bannerMark');
    var text = doc.getElementById('bannerText');
    var actions = doc.getElementById('bannerActions');
    if (mark) mark.textContent = 'attention';
    if (text) text.textContent = 'Batch Studio lost its connection to the server. Runs keep going on the server; reload the page to reconnect.';
    if (actions) actions.innerHTML = '';
  }

  function clearDisconnected() {
    // bs-app.js reloads the page once the server answers again; leave the flag
    // set until then so its run monitor knows to do that.
  }

  function showAccessDenied(msg) {
    state.denied = true;
    var dlg = doc.getElementById('confirmDialog');
    if (!dlg) return;
    doc.getElementById('confirmTitle').textContent = (msg && msg.title) || 'Access denied';
    doc.getElementById('confirmBody').textContent = (msg && msg.message) || 'You are not allowed to use Batch Studio on this server.';
    var ok = doc.getElementById('confirmOk');
    ok.textContent = 'OK';
    var alt = doc.getElementById('confirmAlt');
    if (alt) alt.hidden = true;
    var cancel = dlg.querySelector('[data-close]');
    if (cancel) cancel.hidden = true;
    dlg.addEventListener('close', function () { showExited({ stopped: false }); });
    if (typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
  }

  function checkAccess() {
    if (!nativeFetch) return Promise.resolve();
    return nativeFetch(urlFor('api/whoami'), { cache: 'no-store' }).then(function (r) {
      if (r.status !== 403) return;
      return r.json().then(function (body) { if (body && body.accessDenied) showAccessDenied(body); });
    }).catch(function () { /* the app's own calls report a lost server */ });
  }

  // A third tab in the OS-command dialog for Posit Connect.
  function addConnectTab() {
    if (!root.BATCH_STUDIO_EDITION) return;
    var seg = doc.getElementById('osSeg');
    if (!seg || seg.querySelector('[data-os="connect"]')) return;
    var b = doc.createElement('button');
    b.className = 'seg-btn';
    b.setAttribute('type', 'button');
    b.setAttribute('data-os', 'connect');
    b.setAttribute('role', 'radio');
    b.setAttribute('aria-checked', 'false');
    b.textContent = 'Posit Connect';
    seg.appendChild(b);
  }

  var MENU_ICONS = {
    'open-study': '<path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    'save-script': '<path d="m5 8 4 4-4 4"/><path d="M12 17h7"/>',
    'open-script': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 8h18"/><path d="m7 12 3 2.5L7 17"/><path d="M12 17h5"/>',
    'export-deps-pdf': '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.5 6H13a3 3 0 0 1 3 3v6.5"/><path d="m13 13 3 3 3-3"/>',
    'copy-plan': '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
    'domain-order': '<path d="M10 6h11M10 12h11M10 18h11"/><path d="M4 6h1v4M4 10h2"/><path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>',
    settings: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    about: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    exit: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>'
  };

  function addMenuIcons() {
    if (!root.BATCH_STUDIO_EDITION) return;
    var menu = doc.getElementById('mainMenu');
    if (!menu) return;
    var buttons = menu.querySelectorAll('[data-action]');
    for (var i = 0; i < buttons.length; i++) {
      var button = buttons[i];
      var action = button.getAttribute('data-action');
      if (!Object.prototype.hasOwnProperty.call(MENU_ICONS, action) || button.querySelector('.menu-icon')) continue;
      var icon = doc.createElement('span');
      icon.className = 'menu-icon';
      icon.setAttribute('aria-hidden', 'true');
      icon.innerHTML = '<svg viewBox="0 0 24 24" focusable="false">' + MENU_ICONS[action] + '</svg>';
      button.insertBefore(icon, button.firstChild);
    }
  }

  function requestExit() {
    state.exiting = true;
    return nativeFetch(urlFor('api/exit'), { method: 'POST', cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (reply) { showExited(reply); }, function () { showExited({ stopped: true }); });
  }

  function addExitItem() {
    if (!root.BATCH_STUDIO_EDITION) return;
    var menu = doc.getElementById('mainMenu');
    if (!menu || menu.querySelector('[data-action="exit"]')) return;
    var button = doc.createElement('button');
    button.setAttribute('type', 'button');
    button.setAttribute('role', 'menuitem');
    button.setAttribute('data-action', 'exit');
    var label = doc.createElement('span');
    label.className = 'menu-label';
    label.textContent = 'Exit Batch Studio';
    button.appendChild(label);
    button.addEventListener('click', function () {
      var dlg = doc.getElementById('confirmDialog');
      if (!dlg || dlg.open) return;
      doc.getElementById('confirmTitle').textContent = 'Exit Batch Studio?';
      doc.getElementById('confirmBody').textContent = 'This stops Batch Studio on this computer. Runs already started keep going; scheduled runs wait until you start it again.';
      doc.getElementById('confirmOk').textContent = 'Exit';
      doc.getElementById('confirmAlt').hidden = true;
      dlg.querySelector('[data-close]').hidden = false;
      dlg.returnValue = '';
      function onClose() {
        dlg.removeEventListener('close', onClose);
        if (dlg.returnValue === 'ok') requestExit();
      }
      dlg.addEventListener('close', onClose);
      dlg.showModal();
    });
    menu.appendChild(button);
  }

  function showExited(msg) {
    state.exiting = true;
    var stopped = msg && msg.stopped === true;
    if (stopped) doc.title = 'Batch Studio - stopped';
    doc.body.innerHTML = '<div class="logout-screen"><h1>' +
      (stopped ? 'Batch Studio has stopped' : 'Your session has ended') +
      '</h1><p>' + (stopped ? 'You can close this tab. To use it again, start Batch Studio from its icon or launcher.' : 'Reload the page to start again.') + '</p></div>';
    if (typeof root.close === 'function') root.close();
  }

  /* ------------------------------------------------------------ install */
  function install() {
    if (state.installed) return;
    state.installed = true;
    if (nativeFetch) root.fetch = bridgedFetch;
    addConnectTab();
    addExitItem();
    addMenuIcons();
    checkAccess();
  }

  root.BSBridge = {
    state: state, routeFor: routeFor, install: install, nativeFetch: nativeFetch,
    showExited: showExited, showAccessDenied: showAccessDenied, requestExit: requestExit
  };
  install();
})(typeof window !== 'undefined' ? window : this);
