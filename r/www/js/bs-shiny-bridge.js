/*
 * Batch Studio - R Shiny edition: the fetch() -> Shiny websocket bridge.
 *
 * The app's own code (bs-app.js and friends) is the Python edition's, byte for
 * byte. It calls fetch('/api/...'); this script, loaded before it, wraps
 * window.fetch so those calls travel as Shiny.setInputValue('bs_api', {id,
 * method, path, body}) and come back through the custom message 'bs-api-reply'
 * as {id, status, json | text + contentType | href}, rebuilt into a real
 * Response. Everything else (fonts, static files) goes to the real fetch.
 *
 *   - one request in flight at a time (the R session is single-threaded);
 *     an identical GET that is already queued is shared, so polls never pile up
 *   - 60 s timeout, 120 s for api/scan, api/plan and api/log
 *   - large replies arrive as an href (session$registerDataObj) and are fetched
 *   - nothing is sent before shiny:sessioninitialized; a disconnect rejects every call
 *
 * Shiny behaviours neutralised (each one silently breaks the app):
 *   1. submit-button mode: Shiny defers every input when a type="submit"
 *      button exists at start-up; they are made type="button" until Shiny has
 *      started, then restored (dialog.returnValue needs them).
 *   2. cancelled form submits: Shiny cancels submits of forms without an
 *      action; every <form method="dialog"> gets action="" (also later ones).
 *   3. input bindings: Shiny would bind every <input>/<select>; the binding
 *      registry is emptied. Shiny.setInputValue needs none.
 *
 * Pattern: Migrate Studio R edition, www/js/mig-shiny-bridge.js
 * (Copyright (c) 2026 Meta-Xceed, Inc., SPDX-License-Identifier: Apache-2.0).
 */
(function (root) {
  'use strict';

  var INPUT = 'bs_api';
  var REPLY = 'bs-api-reply';
  var ROUTES = [/^api\//];
  var LONG_ROUTE = /^api\/(?:scan|plan|log)(?:[/?]|$)/;
  var TIMEOUT_MS = 60000;
  var LONG_TIMEOUT_MS = 120000;

  var doc = root.document;
  var nativeFetch = root.fetch ? root.fetch.bind(root) : null;
  var state = {
    installed: false, connected: false, disconnected: false, exiting: false,
    queue: [], inflight: null, seq: 0, sent: 0, coalesced: 0
  };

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
  // Paths resolve against document.baseURI, so the app works under a proxy
  // path such as /content/<id>/; a leading-slash '/api/...' is caught too.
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

  /* ----------------------------------------------------------- replies */
  function base64Bytes(text) {
    var bin = root.atob(text);
    var out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function toResponse(reply) {
    var status = reply.status || 200;
    if (reply.href) {
      return nativeFetch(reply.href, { credentials: 'same-origin' }).then(function (r) {
        if (!r.ok) throw new TypeError('Batch Studio could not load a large reply (HTTP ' + r.status + ')');
        return r.text();
      }).then(function (text) {
        return new Response(text, { status: status, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
      });
    }
    if (reply.text !== undefined && reply.text !== null) {
      var headers = { 'Content-Type': reply.contentType || 'text/plain; charset=utf-8' };
      if (reply.filename) headers['Content-Disposition'] = 'attachment; filename="' + reply.filename + '"';
      return Promise.resolve(new Response(String(reply.text), { status: status, headers: headers }));
    }
    if (reply.base64 !== undefined && reply.base64 !== null) {
      return Promise.resolve(new Response(base64Bytes(reply.base64), {
        status: status, headers: { 'Content-Type': reply.contentType || 'application/octet-stream' } }));
    }
    var body = reply.json;
    if (body !== null && body !== undefined && typeof body !== 'string') body = JSON.stringify(body);
    return Promise.resolve(new Response(body == null ? 'null' : body, {
      status: status, headers: { 'Content-Type': 'application/json; charset=utf-8' } }));
  }

  /* ------------------------------------------------------------- queue */
  function fail(message) {
    var err = new TypeError(message);
    err.fromApi = true;
    return err;
  }

  function call(method, path, body) {
    method = (method || 'GET').toUpperCase();
    if (state.disconnected) {
      return Promise.reject(fail('Batch Studio lost its connection to R. Reload the page.'));
    }
    if (method === 'GET') {
      for (var i = 0; i < state.queue.length; i++) {
        var queued = state.queue[i];
        if (queued.method === 'GET' && queued.path === path) {
          state.coalesced += 1;
          return queued.promise.then(cloneResponse);
        }
      }
    }
    var item = {
      id: 'bs' + (++state.seq) + '-' + Date.now().toString(36),
      method: method, path: path, body: body == null ? null : String(body),
      timeout: LONG_ROUTE.test(path) ? LONG_TIMEOUT_MS : TIMEOUT_MS
    };
    item.promise = new Promise(function (resolve, reject) { item.resolve = resolve; item.reject = reject; });
    state.queue.push(item);
    pump();
    return item.promise.then(cloneResponse);
  }

  // Every caller gets its own copy, so callers sharing a coalesced GET can each read the body.
  function cloneResponse(resp) { return resp.clone(); }

  function pump() {
    if (!state.connected || state.inflight || !state.queue.length) return;
    var item = state.queue.shift();
    state.inflight = item;
    item.timer = setTimeout(function () {
      settle(item.id, null, fail('Batch Studio request timed out: ' + item.method + ' ' + item.path));
    }, item.timeout);
    state.sent += 1;
    root.Shiny.setInputValue(INPUT, { id: item.id, method: item.method, path: '/' + item.path, body: item.body },
      { priority: 'event' });
  }

  function settle(id, reply, error) {
    var item = state.inflight;
    if (!item || item.id !== id) return;
    clearTimeout(item.timer);
    state.inflight = null;
    if (error) item.reject(error);
    else toResponse(reply).then(item.resolve, item.reject);
    pump();
  }

  function rejectAll(error) {
    var pending = state.inflight ? [state.inflight] : [];
    pending = pending.concat(state.queue);
    if (state.inflight) clearTimeout(state.inflight.timer);
    state.inflight = null;
    state.queue = [];
    pending.forEach(function (item) { item.reject(error); });
  }

  function bridgedFetch(input, init) {
    var path = routeFor(input);
    if (path === null) return nativeFetch(input, init);
    init = init || {};
    var method = init.method || (input && typeof input === 'object' && input.method) || 'GET';
    return call(method, path, init.body);
  }

  /* ---------------------------------------------- Shiny neutralisers */
  function hideSubmitButtons() {
    var buttons = doc.querySelectorAll('button[type="submit"], input[type="submit"]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].setAttribute('data-bs-submit', '1');
      buttons[i].setAttribute('type', 'button');
    }
  }

  function restoreSubmitButtons() {
    var buttons = doc.querySelectorAll('[data-bs-submit]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].setAttribute('type', 'submit');
      buttons[i].removeAttribute('data-bs-submit');
    }
  }

  function markForm(form) {
    if ((form.getAttribute('method') || '').toLowerCase() === 'dialog' && !form.hasAttribute('action')) {
      form.setAttribute('action', '');
    }
  }

  function markDialogForms(scope) {
    scope = scope || doc;
    if (scope.tagName === 'FORM') markForm(scope);
    var forms = scope.querySelectorAll ? scope.querySelectorAll('form') : [];
    for (var i = 0; i < forms.length; i++) markForm(forms[i]);
  }

  function watchDialogForms() {
    if (!root.MutationObserver || !doc.body) return;
    new root.MutationObserver(function (records) {
      records.forEach(function (rec) {
        for (var i = 0; i < rec.addedNodes.length; i++) {
          var node = rec.addedNodes[i];
          if (node.nodeType === 1) markDialogForms(node);
        }
      });
    }).observe(doc.body, { childList: true, subtree: true });
  }

  function disableInputBindings() {
    var reg = root.Shiny && root.Shiny.inputBindings;
    if (reg && typeof reg.getBindings === 'function') reg.getBindings = function () { return []; };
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
    if (text) text.textContent = 'Batch Studio lost its connection to R. Runs keep going on the server; reload the page to reconnect.';
    if (actions) actions.innerHTML = '';
  }

  function showAccessDenied(msg) {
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
    dlg.addEventListener('close', function () {
      root.Shiny.setInputValue('bs_access_ack', Date.now(), { priority: 'event' });
    });
    if (typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
  }

  // R edition only: a third tab in the OS-command dialog for Posit Connect.
  function addConnectTab() {
    if (root.BATCH_STUDIO_EDITION !== 'r-shiny') return;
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
    if (root.BATCH_STUDIO_EDITION !== 'r-shiny') return;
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

  function addExitItem() {
    if (root.BATCH_STUDIO_EDITION !== 'r-shiny') return;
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
        if (dlg.returnValue === 'ok') {
          root.Shiny.setInputValue('bs_exit', Date.now(), { priority: 'event' });
        }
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
    root.close();
  }

  /* ------------------------------------------------------------ install */
  // Shiny has started (its submit-button check is done): restore the buttons.
  function onConnected() { restoreSubmitButtons(); }

  // The session exists on the server: requests may flow.
  function onSessionReady() {
    restoreSubmitButtons();
    if (state.disconnected) return;
    state.connected = true;
    pump();
  }

  function install() {
    if (state.installed) return;
    state.installed = true;
    root.fetch = bridgedFetch;
    hideSubmitButtons();
    markDialogForms(doc);
    watchDialogForms();
    disableInputBindings();
    addConnectTab();
    addExitItem();
    addMenuIcons();
    var $ = root.jQuery;
    if ($) {
      $(doc).on('shiny:connected', onConnected);
      $(doc).on('shiny:sessioninitialized', onSessionReady);
      $(doc).on('shiny:disconnected', function () {
        state.connected = false;
        state.disconnected = true;
        rejectAll(fail('Batch Studio lost its connection to R. Reload the page.'));
        if (!state.exiting) showDisconnected();
      });
    }
    if (root.Shiny && root.Shiny.addCustomMessageHandler) {
      root.Shiny.addCustomMessageHandler(REPLY, function (msg) { settle(msg && msg.id, msg, null); });
      root.Shiny.addCustomMessageHandler('bs-scan-progress', function (detail) {
        var item = state.inflight;
        if (item && /^api\/scan(?:[/?]|$)/.test(item.path)) {
          clearTimeout(item.timer);
          item.timer = setTimeout(function () {
            settle(item.id, null, fail('Batch Studio request timed out: ' + item.method + ' ' + item.path));
          }, LONG_TIMEOUT_MS);
        }
        if (typeof root.dispatchEvent === 'function' && typeof root.CustomEvent === 'function') {
          root.dispatchEvent(new root.CustomEvent('bs-scan-progress', { detail: detail }));
        }
      });
      root.Shiny.addCustomMessageHandler('bs-access-denied', showAccessDenied);
      root.Shiny.addCustomMessageHandler('bs-exited', showExited);
    }
  }

  root.BSBridge = {
    call: call, state: state, routeFor: routeFor, toResponse: toResponse,
    install: install, restoreSubmitButtons: restoreSubmitButtons, nativeFetch: nativeFetch
  };
  install();
})(typeof window !== 'undefined' ? window : this);
