/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* The Python edition's browser bridge (www/js/bs-py-bridge.js). Run: node tests/js/test_py_bridge.js */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SOURCE = fs.readFileSync(path.join(__dirname, '../../www/js/bs-py-bridge.js'), 'utf8');

/* ------------------------------------------------------- tiny fake DOM */
class El {
  constructor(tag, attrs) {
    this.tagName = tag.toUpperCase();
    this.attrs = Object.assign({}, attrs || {});
    this.children = [];
    this.nodeType = 1;
    this.textContent = '';
    this.hidden = false;
    this.listeners = {};
  }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  appendChild(c) { this.children.push(c); return c; }
  insertBefore(c, ref) {
    if (ref == null) return this.appendChild(c);
    const index = this.children.indexOf(ref);
    assert.ok(index >= 0, 'reference child exists');
    this.children.splice(index, 0, c);
    return c;
  }
  get firstChild() { return this.children[0] || null; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter(f => f !== fn); }
  set className(v) { this.attrs['class'] = v; }
  get className() { return this.attrs['class'] || ''; }
  all() { return this.children.reduce((acc, c) => acc.concat([c], c.all()), []); }
  querySelectorAll(sel) { return this.all().filter(e => matches(e, sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function matches(el, sel) {
  return sel.split(',').map(s => s.trim()).some(s => {
    if (/^\.[\w-]+$/.test(s)) return el.className.split(/\s+/).includes(s.slice(1));
    const m = s.match(/^([a-z]*)((?:\[[^\]]+\])*)$/i);
    if (!m) return false;
    if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
    const conds = m[2].match(/\[[^\]]+\]/g) || [];
    return conds.every(c => {
      const mm = c.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/);
      if (!mm) return false;
      if (mm[2] === undefined) return el.hasAttribute(mm[1]);
      return el.getAttribute(mm[1]) === mm[2];
    });
  });
}

const MENU_LABELS = {
  'open-study': 'Open study…',
  'save-script': 'Save run script (.sh)',
  'open-script': 'Open run script (.sh)',
  'export-deps-pdf': 'Export Dependencies (.pdf)',
  'copy-plan': 'Copy plan JSON',
  'domain-order': 'Domain order…',
  settings: 'Settings…',
  about: 'About Batch Studio'
};

function makeEnv(opts) {
  opts = opts || {};
  const body = new El('body');
  const byId = {};
  const add = (parent, el) => { parent.appendChild(el); if (el.attrs.id) byId[el.attrs.id] = el; return el; };
  const dialog = add(body, new El('dialog', { id: 'confirmDialog' }));
  dialog.showModal = function () { this.open = true; };
  const form = add(dialog, new El('form', { method: 'dialog', id: 'confirmForm' }));
  add(form, new El('h2', { id: 'confirmTitle' }));
  add(form, new El('div', { id: 'confirmBody' }));
  add(form, new El('button', { type: 'button', 'data-close': '' }));
  add(form, new El('button', { type: 'button', id: 'confirmAlt' }));
  add(form, new El('button', { type: 'submit', id: 'confirmOk', value: 'ok' }));
  const menu = add(body, new El('div', { id: 'mainMenu' }));
  Object.entries(MENU_LABELS).forEach(([action, label]) => {
    const button = add(menu, new El('button', { role: 'menuitem', 'data-action': action }));
    const span = add(button, new El('span', { class: 'menu-label' }));
    span.textContent = label;
  });
  if (opts.unknownAction) add(menu, new El('button', { 'data-action': 'unknown' }));
  const seg = add(body, new El('div', { id: 'osSeg' }));
  add(seg, new El('button', { type: 'button', 'data-os': 'linux' }));
  add(body, new El('div', { id: 'banner' }));
  add(body, new El('span', { id: 'bannerMark' }));
  add(body, new El('span', { id: 'bannerText' }));
  add(body, new El('span', { id: 'bannerActions' }));

  const calls = [];
  const routes = opts.routes || {};
  const document = {
    baseURI: opts.base || 'https://host/content/42/',
    body: body,
    getElementById: id => byId[id] || null,
    querySelectorAll: sel => body.querySelectorAll(sel),
    createElement: tag => new El(tag)
  };
  const events = [];
  const window = {
    close: () => { window.closeCalled = true; },
    document: document,
    location: { origin: 'https://host' },
    BATCH_STUDIO_EDITION: opts.edition === undefined ? 'python' : opts.edition,
    fetch: (input, init) => {
      calls.push([input, init || {}]);
      const key = String(input).replace(/\?.*$/, '');
      const handler = routes[key];
      if (handler) return handler(input, init || {});
      if (/api\/whoami$/.test(key)) return Promise.resolve(new Response('{"id":"me"}', { status: 200 }));
      return Promise.resolve(new Response('{"native":true}', { status: 200 }));
    },
    CustomEvent: function (type, o) { this.type = type; this.detail = o.detail; },
    dispatchEvent: e => events.push(e)
  };
  window.window = window;
  const ctx = vm.createContext({ window, URL, Response, Promise, setTimeout, clearTimeout, Date, Math, JSON,
                                 encodeURIComponent, Object, Array, String, console });
  vm.runInContext(SOURCE, ctx);
  return { window, document, byId, calls, events };
}

const tick = ms => new Promise(r => setTimeout(r, ms || 0));

let passed = 0;
const tests = [];
function test(name, fn) { tests.push([name, fn]); }

test('routes /api and api paths under a proxy base; other URLs go native', async () => {
  const env = makeEnv();
  const B = env.window.BSBridge;
  assert.strictEqual(B.routeFor('/api/runs/r1'), 'api/runs/r1');
  assert.strictEqual(B.routeFor('api/log?path=%2Fx&tail=400'), 'api/log?path=%2Fx&tail=400');
  assert.strictEqual(B.routeFor('https://host/content/42/api/version'), 'api/version');
  assert.strictEqual(B.routeFor('https://fonts.googleapis.com/x'), null);
  assert.strictEqual(B.routeFor('css/theme.css'), null);
  await env.window.fetch('/api/runs/r1?x=1');
  const last = env.calls[env.calls.length - 1];
  assert.strictEqual(last[0], '/content/42/api/runs/r1?x=1');
  assert.strictEqual(last[1].cache, 'no-store');
  await env.window.fetch('https://fonts.googleapis.com/x');
  assert.strictEqual(env.calls[env.calls.length - 1][0], 'https://fonts.googleapis.com/x');
});

test('a root-mounted app keeps /api paths', async () => {
  const env = makeEnv({ base: 'http://host/' });
  env.window.location.origin = 'http://host';
  await env.window.fetch('/api/version');
  assert.strictEqual(env.calls[env.calls.length - 1][0], '/api/version');
});

test('POST bodies, methods and headers pass through', async () => {
  const env = makeEnv();
  await env.window.fetch('/api/plan', { method: 'POST', body: '{"root":"/s"}', headers: { 'Content-Type': 'application/json' } });
  const [url, init] = env.calls[env.calls.length - 1];
  assert.strictEqual(url, '/content/42/api/plan');
  assert.strictEqual(init.method, 'POST');
  assert.strictEqual(init.body, '{"root":"/s"}');
  assert.strictEqual(init.headers['Content-Type'], 'application/json');
  await env.window.fetch('/api/schedules/s-1', { method: 'DELETE' });
  assert.strictEqual(env.calls[env.calls.length - 1][1].method, 'DELETE');
});

test('a scan carries a token and its progress is dispatched as bs-scan-progress', async () => {
  let finish;
  let polls = 0;
  const env = makeEnv({ routes: {
    '/content/42/api/scan': () => new Promise(resolve => { finish = () => resolve(new Response('{"root":"/s"}', { status: 200 })); }),
    '/content/42/api/scan-progress': () => {
      polls += 1;
      const body = polls === 1 ? '{}' : polls === 2 ? '{"done":3,"total":9}' : '{"done":9,"total":18,"logsDone":1,"logsTotal":2}';
      return Promise.resolve(new Response(body, { status: 200 }));
    }
  } });
  const scan = env.window.fetch('/api/scan', { method: 'POST', body: '{}' });
  const token = env.calls.find(c => /api\/scan$/.test(c[0]))[1].headers['X-BS-Scan-Id'];
  assert.ok(/^scan-/.test(token));
  await tick(1000);
  assert.ok(env.calls.some(c => c[0].indexOf('api/scan-progress?id=' + encodeURIComponent(token)) >= 0));
  assert.ok(env.events.length >= 2, 'progress events');
  assert.strictEqual(env.events[0].type, 'bs-scan-progress');
  assert.deepStrictEqual(env.events[0].detail, { done: 3, total: 9 });
  assert.deepStrictEqual(env.events[env.events.length - 1].detail, { done: 9, total: 18, logsDone: 1, logsTotal: 2 });
  const seen = env.events.length;
  finish();
  assert.strictEqual((await scan).status, 200);
  const pollsAtEnd = polls;
  await tick(700);
  assert.ok(polls <= pollsAtEnd + 1, 'polling stops once the scan settles');
  assert.strictEqual(env.events.length, seen);
});

test('a lost server rejects the call, shows the banner and sets disconnected', async () => {
  const env = makeEnv({ routes: { '/content/42/api/runs/r1': () => Promise.reject(new TypeError('Failed to fetch')) } });
  await assert.rejects(env.window.fetch('/api/runs/r1'), /lost its connection to the server/);
  assert.strictEqual(env.window.BSBridge.state.disconnected, true);
  assert.strictEqual(env.byId.banner.hidden, false);
  assert.strictEqual(env.byId.bannerMark.textContent, 'attention');
  assert.ok(env.byId.bannerText.textContent.indexOf('Runs keep going on the server') >= 0);
});

test('the Python edition adds a Posit Connect tab', () => {
  const env = makeEnv();
  const tab = env.byId.osSeg.querySelector('[data-os="connect"]');
  assert.ok(tab);
  assert.strictEqual(tab.textContent, 'Posit Connect');
  const plain = makeEnv({ edition: '' });
  assert.strictEqual(plain.byId.osSeg.querySelector('[data-os="connect"]'), null);
});

test('access denied reuses the confirm dialog and ends the page on close', async () => {
  const env = makeEnv({ routes: { '/content/42/api/whoami': () => Promise.resolve(new Response(
    '{"ok":false,"accessDenied":true,"title":"Access denied","message":"jdoe is not allowed"}', { status: 403 })) } });
  await tick(10);
  assert.strictEqual(env.byId.confirmTitle.textContent, 'Access denied');
  assert.strictEqual(env.byId.confirmBody.textContent, 'jdoe is not allowed');
  assert.strictEqual(env.byId.confirmDialog.open, true);
  env.byId.confirmDialog.listeners.close[0]();
  assert.ok(env.document.body.innerHTML.includes('Your session has ended'));
});

test('an allowed user sees no dialog', async () => {
  const env = makeEnv();
  await tick(10);
  assert.notStrictEqual(env.byId.confirmDialog.open, true);
});

test('Exit is the last menu item and is installed once', () => {
  const env = makeEnv();
  env.window.BSBridge.install();
  const items = env.byId.mainMenu.children;
  assert.strictEqual(items[items.length - 1].getAttribute('data-action'), 'exit');
  assert.strictEqual(items.filter(e => e.getAttribute('data-action') === 'exit').length, 1);
  assert.strictEqual(makeEnv({ edition: '' }).byId.mainMenu.querySelector('[data-action="exit"]'), null);
});

test('all nine menu items have decorative icons and unchanged labels', () => {
  const env = makeEnv();
  const buttons = env.byId.mainMenu.querySelectorAll('[data-action]');
  assert.strictEqual(buttons.length, 9);
  const labels = Object.assign({}, MENU_LABELS, { exit: 'Exit Batch Studio' });
  buttons.forEach(button => {
    const icon = button.firstChild;
    assert.strictEqual(icon.className, 'menu-icon');
    assert.strictEqual(icon.getAttribute('aria-hidden'), 'true');
    assert.ok(icon.innerHTML.includes('viewBox="0 0 24 24"'));
    assert.strictEqual(button.querySelector('.menu-label').textContent, labels[button.getAttribute('data-action')]);
  });
});

test('reinstalling keeps one icon per known action and ignores unknown actions', () => {
  const env = makeEnv({ unknownAction: true });
  env.window.BSBridge.state.installed = false;
  env.window.BSBridge.install();
  env.byId.mainMenu.querySelectorAll('[data-action]').forEach(button => {
    const expected = button.getAttribute('data-action') === 'unknown' ? 0 : 1;
    assert.strictEqual(button.querySelectorAll('.menu-icon').length, expected);
  });
});

test('Exit confirms, cancels, then posts api/exit and renders the stopped screen', async () => {
  const env = makeEnv({ routes: { '/content/42/api/exit': () => Promise.resolve(new Response('{"stopped":true}', { status: 200 })) } });
  const exit = env.byId.mainMenu.querySelector('[data-action="exit"]');
  const dlg = env.byId.confirmDialog;
  const close = value => { dlg.returnValue = value; dlg.open = false; (dlg.listeners.close || []).slice().forEach(fn => fn()); };
  exit.listeners.click[0]();
  assert.strictEqual(dlg.open, true);
  assert.strictEqual(env.byId.confirmTitle.textContent, 'Exit Batch Studio?');
  assert.strictEqual(env.byId.confirmOk.textContent, 'Exit');
  close('');
  assert.ok(!env.calls.some(c => /api\/exit$/.test(c[0])));
  exit.listeners.click[0]();
  close('ok');
  await tick(10);
  assert.strictEqual(env.calls.filter(c => /api\/exit$/.test(c[0])).length, 1);
  assert.ok(env.document.body.innerHTML.includes('has stopped'));
  assert.strictEqual(env.window.closeCalled, true);
  await assert.rejects(env.window.fetch('/api/version'), /stopped/);
});

test('a hosted exit ends only the page', async () => {
  const env = makeEnv({ routes: { '/content/42/api/exit': () => Promise.resolve(new Response('{"stopped":false}', { status: 200 })) } });
  await env.window.BSBridge.requestExit();
  assert.ok(env.document.body.innerHTML.includes('Your session has ended'));
  assert.ok(env.document.body.innerHTML.includes('Reload the page to start again.'));
});

(async () => {
  for (const [name, fn] of tests) {
    await fn();
    passed += 1;
    console.log('ok -', name);
  }
  console.log(`${passed} passed`);
})().catch(err => { console.error(err); process.exit(1); });
