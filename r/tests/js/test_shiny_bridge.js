/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/* The fetch -> Shiny bridge. Run: node tests/js/test_shiny_bridge.js */
'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SOURCE = fs.readFileSync(path.join(__dirname, '../../www/js/bs-shiny-bridge.js'), 'utf8');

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
  const plainForm = add(body, new El('form', { id: 'plain' }));
  add(plainForm, new El('input', { type: 'submit' }));

  const handlers = {};
  const sent = [];
  const nativeCalls = [];
  const jq = {};
  const document = {
    baseURI: opts.base || 'https://host/content/42/',
    body: body,
    getElementById: id => byId[id] || null,
    querySelectorAll: sel => body.querySelectorAll(sel),
    createElement: tag => new El(tag)
  };
  const window = {
    close: () => { window.closeCalled = true; },
    document: document,
    location: { origin: 'https://host' },
    BATCH_STUDIO_EDITION: opts.edition === undefined ? 'r-shiny' : opts.edition,
    fetch: (input, init) => { nativeCalls.push([input, init]); return Promise.resolve(new Response('{"native":true}', { status: 200 })); },
    atob: s => Buffer.from(s, 'base64').toString('binary'),
    Shiny: {
      inputBindings: { getBindings: () => ['text', 'select'] },
      setInputValue: (name, value, o) => sent.push({ name, value, o }),
      addCustomMessageHandler: (name, fn) => { handlers[name] = fn; }
    },
    jQuery: target => ({ on: (ev, fn) => { (jq[ev] = jq[ev] || []).push(fn); } })
  };
  window.window = window;
  const ctx = vm.createContext({ window, URL, Response, Promise, setTimeout, clearTimeout, Date, Uint8Array, Buffer, console });
  vm.runInContext(SOURCE, ctx);
  return {
    window, document, byId, sent, handlers, nativeCalls,
    fire: ev => (jq[ev] || []).forEach(fn => fn({})),
    reply: msg => handlers['bs-api-reply'](msg)
  };
}

let passed = 0;
const tests = [];
function test(name, fn) { tests.push([name, fn]); }

test('scan progress resets only scan timers and dispatches the detail', async () => {
  const env=makeEnv(),events=[];
  env.window.CustomEvent=function(type,opts){this.type=type;this.detail=opts.detail;};
  env.window.dispatchEvent=e=>events.push(e);
  env.fire('shiny:sessioninitialized');
  const promise=env.window.fetch('/api/scan',{method:'POST',body:'{}'});
  const old=env.window.BSBridge.state.inflight.timer;
  try {
    env.handlers['bs-scan-progress']({done:3,total:9});
    assert.notStrictEqual(env.window.BSBridge.state.inflight.timer,old);
    assert.strictEqual(events.length,1);assert.strictEqual(events[0].type,'bs-scan-progress');
    assert.deepStrictEqual(events[0].detail,{done:3,total:9});
  } finally {env.reply({id:env.sent[0].value.id,status:200,json:{}});await promise;}
  const runs=env.window.fetch('/api/runs');const timer=env.window.BSBridge.state.inflight.timer;
  try {env.handlers['bs-scan-progress']({done:4,total:9});assert.strictEqual(env.window.BSBridge.state.inflight.timer,timer);}
  finally {env.reply({id:env.sent[1].value.id,status:200,json:{}});await runs;}
});

/* -------------------------------------------------------------- cases */
test('routes /api and api paths under a proxy base; other URLs go native', async () => {
  const env = makeEnv();
  const B = env.window.BSBridge;
  assert.strictEqual(B.routeFor('/api/runs/r1'), 'api/runs/r1');
  assert.strictEqual(B.routeFor('api/log?path=%2Fx&tail=400'), 'api/log?path=%2Fx&tail=400');
  assert.strictEqual(B.routeFor('https://host/content/42/api/version'), 'api/version');
  assert.strictEqual(B.routeFor('https://fonts.googleapis.com/x'), null);
  assert.strictEqual(B.routeFor('css/theme.css'), null);
  await env.window.fetch('https://fonts.googleapis.com/x');
  assert.strictEqual(env.nativeCalls.length, 1);
});

test('submit buttons are hidden before Shiny starts and restored after', () => {
  const env = makeEnv();
  const ok = env.byId.confirmOk;
  assert.strictEqual(ok.getAttribute('type'), 'button');
  env.fire('shiny:connected');
  assert.strictEqual(ok.getAttribute('type'), 'submit');
  assert.strictEqual(env.document.body.querySelectorAll('input[type="submit"]').length, 1);
});

test('dialog forms get action="" and others are left alone', () => {
  const env = makeEnv();
  assert.strictEqual(env.byId.confirmForm.getAttribute('action'), '');
  assert.strictEqual(env.byId.plain.hasAttribute('action'), false);
});

test('input bindings are disabled', () => {
  const env = makeEnv();
  assert.strictEqual(env.window.Shiny.inputBindings.getBindings().length, 0);
});

test('nothing is sent before the session is ready; then one request at a time', async () => {
  const env = makeEnv();
  const p1 = env.window.fetch('/api/version');
  const p2 = env.window.fetch('/api/studies');
  assert.strictEqual(env.sent.length, 0);
  env.fire('shiny:sessioninitialized');
  assert.strictEqual(env.sent.length, 1);
  assert.strictEqual(env.sent[0].name, 'bs_api');
  assert.strictEqual(env.sent[0].value.path, '/api/version');
  assert.strictEqual(env.sent[0].o.priority, 'event');
  env.reply({ id: env.sent[0].value.id, status: 200, json: '{"version":"0.1.0"}' });
  const r1 = await p1;
  assert.strictEqual(r1.ok, true);
  assert.strictEqual((await r1.json()).version, '0.1.0');
  assert.strictEqual(env.sent.length, 2);
  env.reply({ id: env.sent[1].value.id, status: 404, json: '{"ok":false,"error":"nope"}' });
  const r2 = await p2;
  assert.strictEqual(r2.status, 404);
  assert.strictEqual(r2.ok, false);
});

test('POST bodies and DELETE methods pass through', async () => {
  const env = makeEnv();
  env.fire('shiny:sessioninitialized');
  const p = env.window.fetch('/api/schedules/s-1', { method: 'DELETE' });
  assert.strictEqual(env.sent[0].value.method, 'DELETE');
  env.reply({ id: env.sent[0].value.id, status: 200, json: '{"ok":true}' });
  await p;
  const q = env.window.fetch('/api/plan', { method: 'POST', body: JSON.stringify({ root: '/s' }) });
  assert.strictEqual(env.sent[1].value.body, '{"root":"/s"}');
  env.reply({ id: env.sent[1].value.id, status: 201, json: '{"runId":"r"}' });
  assert.strictEqual((await q).status, 201);
});

test('two identical queued GETs are sent once', async () => {
  const env = makeEnv();
  env.fire('shiny:sessioninitialized');
  const busy = env.window.fetch('/api/scan', { method: 'POST', body: '{}' });
  const a = env.window.fetch('/api/runs/r1');
  const b = env.window.fetch('/api/runs/r1');
  assert.strictEqual(env.window.BSBridge.state.coalesced, 1);
  env.reply({ id: env.sent[0].value.id, status: 200, json: '{}' });
  await busy;
  assert.strictEqual(env.sent.length, 2);
  env.reply({ id: env.sent[1].value.id, status: 200, json: '{"status":"running"}' });
  const [ra, rb] = await Promise.all([a, b]);
  assert.strictEqual((await ra.json()).status, 'running');
  assert.strictEqual((await rb.json()).status, 'running');      // both callers can read the body
  assert.strictEqual(env.sent.length, 2);
});

test('text replies give .text(); href replies are fetched natively', async () => {
  const env = makeEnv();
  env.fire('shiny:sessioninitialized');
  const p = env.window.fetch('/api/export/script', { method: 'POST', body: '{}' });
  env.reply({ id: env.sent[0].value.id, status: 200, text: '#!/bin/sh\n', contentType: 'text/plain; charset=utf-8' });
  const r = await p;
  assert.strictEqual(await r.text(), '#!/bin/sh\n');
  assert.ok(r.headers.get('Content-Type').indexOf('text/plain') === 0);
  const q = env.window.fetch('/api/log?path=x');
  env.reply({ id: env.sent[1].value.id, status: 200, href: 'session/abc/dataobj/bs_api_1?w=' });
  const big = await q;
  assert.deepStrictEqual(await big.json(), { native: true });
  assert.strictEqual(env.nativeCalls[0][0], 'session/abc/dataobj/bs_api_1?w=');
});

test('a disconnect rejects pending and later calls and shows the banner', async () => {
  const env = makeEnv();
  env.fire('shiny:sessioninitialized');
  const p = env.window.fetch('/api/version');
  const q = env.window.fetch('/api/studies');
  env.fire('shiny:disconnected');
  await assert.rejects(p, /lost its connection/);
  await assert.rejects(q, /lost its connection/);
  await assert.rejects(env.window.fetch('/api/whoami'), /lost its connection/);
  assert.strictEqual(env.byId.banner.hidden, false);
  assert.strictEqual(env.byId.bannerMark.textContent, 'attention');
});

test('the R edition adds a Posit Connect tab; the Python edition would not', () => {
  const env = makeEnv();
  const tab = env.byId.osSeg.querySelector('[data-os="connect"]');
  assert.ok(tab);
  assert.strictEqual(tab.textContent, 'Posit Connect');
  const plain = makeEnv({ edition: '' });
  assert.strictEqual(plain.byId.osSeg.querySelector('[data-os="connect"]'), null);
});

test('access denied reuses the confirm dialog and acknowledges on close', () => {
  const env = makeEnv();
  env.handlers['bs-access-denied']({ title: 'Access denied', message: 'jdoe is not allowed' });
  assert.strictEqual(env.byId.confirmTitle.textContent, 'Access denied');
  assert.strictEqual(env.byId.confirmBody.textContent, 'jdoe is not allowed');
  assert.strictEqual(env.byId.confirmDialog.open, true);
  env.byId.confirmDialog.listeners.close[0]();
  assert.strictEqual(env.sent[env.sent.length - 1].name, 'bs_access_ack');
});

test('Exit is the last R-only menu item and is installed once', () => {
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
    assert.ok(icon.innerHTML.includes('<svg'));
    assert.ok(icon.innerHTML.includes('viewBox="0 0 24 24"'));
    assert.ok(icon.innerHTML.includes('focusable="false"'));
    assert.strictEqual(button.querySelector('.menu-label').textContent, labels[button.getAttribute('data-action')]);
  });
});

test('PDF menu action has a dependency flow icon and replaces CSV', () => {
  const env=makeEnv(), menu=env.byId.mainMenu;
  const button=menu.querySelector('[data-action="export-deps-pdf"]');
  assert.ok(button);
  const icon=button.querySelector('.menu-icon');
  assert.ok(icon);
  assert.ok(icon.innerHTML.includes('<circle'));
  assert.ok(icon.innerHTML.includes('m13 13 3 3 3-3'));
  assert.strictEqual(menu.querySelector('[data-action="export-csv"]'),null);
});

test('reinstalling keeps one icon per known action and ignores unknown actions', () => {
  const env = makeEnv({ unknownAction: true });
  env.window.BSBridge.install();
  // Re-run the installation body to exercise the icon function's own guard.
  env.window.BSBridge.state.installed = false;
  env.window.BSBridge.install();
  env.byId.mainMenu.querySelectorAll('[data-action]').forEach(button => {
    const expected = button.getAttribute('data-action') === 'unknown' ? 0 : 1;
    assert.strictEqual(button.querySelectorAll('.menu-icon').length, expected);
  });
  const plain = makeEnv({ edition: '' });
  assert.strictEqual(plain.byId.mainMenu.querySelectorAll('.menu-icon').length, 0);
});

test('Exit confirms, cancels, and does not retain old dialog listeners', () => {
  const env = makeEnv();
  const exit = env.byId.mainMenu.querySelector('[data-action="exit"]');
  const dlg = env.byId.confirmDialog;
  const close = value => {
    dlg.returnValue = value;
    dlg.open = false;
    (dlg.listeners.close || []).slice().forEach(fn => fn());
  };
  exit.listeners.click[0]();
  assert.strictEqual(dlg.open, true);
  assert.strictEqual(env.byId.confirmTitle.textContent, 'Exit Batch Studio?');
  assert.strictEqual(env.byId.confirmOk.textContent, 'Exit');
  assert.strictEqual(dlg.querySelector('[data-close]').hidden, false);
  assert.strictEqual(env.byId.confirmAlt.hidden, true);
  close('');
  assert.strictEqual(env.sent.length, 0);
  exit.listeners.click[0]();
  close('ok');
  assert.strictEqual(env.sent.length, 1);
  assert.strictEqual(env.sent[0].name, 'bs_exit');
  close('ok');
  assert.strictEqual(env.sent.length, 1);
});

test('Exit renders the stopped screen and suppresses the disconnect banner', () => {
  const env = makeEnv();
  env.handlers['bs-exited']({ stopped: true });
  assert.ok(env.document.body.innerHTML.includes('logout-screen'));
  assert.ok(env.document.body.innerHTML.includes('has stopped'));
  assert.strictEqual(env.window.closeCalled, true);
  env.fire('shiny:disconnected');
  assert.strictEqual(env.byId.bannerText.textContent, '');
  const hosted = makeEnv();
  hosted.handlers['bs-exited']({ stopped: false });
  assert.ok(hosted.document.body.innerHTML.includes('Your session has ended'));
  assert.ok(hosted.document.body.innerHTML.includes('Reload the page to start again.'));
});

(async () => {
  for (const [name, fn] of tests) {
    await fn();
    passed += 1;
    console.log('ok -', name);
  }
  console.log(`${passed} passed`);
})().catch(err => { console.error(err); process.exit(1); });
