/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - schedule dialog helpers and the Schedules card.
 * Summary wording matches DoLoup's _build_batch_schedule_summary_text and
 * python/scheduler.py summary_text, so the live preview equals what is saved.
 */
(function (root) {
  'use strict';
  var U = root.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);
  var FULL = { Sun: 'Sunday', Mon: 'Monday', Tue: 'Tuesday', Wed: 'Wednesday', Thu: 'Thursday', Fri: 'Friday', Sat: 'Saturday' };
  var ORDER = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

  function ordinal(n) {
    n = Math.max(1, parseInt(n, 10) || 1);
    var s = (n % 100 >= 10 && n % 100 <= 20) ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th');
    return n + s;
  }

  function timeLabel(value) {
    var m = /^(\d{1,2}):(\d{2})$/.exec(String(value || ''));
    var h = m ? +m[1] : 2, mi = m ? +m[2] : 0;
    return ((h % 12) || 12) + ':' + String(mi).padStart(2, '0') + ' ' + (h < 12 ? 'AM' : 'PM');
  }

  function join(items) {
    if (items.length <= 1) return items.join('');
    if (items.length === 2) return items[0] + ' and ' + items[1];
    return items.slice(0, -1).join(', ') + ', and ' + items[items.length - 1];
  }

  function dateLabel(value, withYear) {
    var p = String(value || '').split('-');
    if (p.length !== 3) return value;
    return MONTHS[+p[1] - 1] + ' ' + (+p[2]) + (withYear ? ', ' + p[0] : '');
  }

  function summaryText(r) {
    var when = timeLabel(r.time || '02:00'), base;
    if (r.type === 'weekly') {
      var days = ORDER.filter(function (d) { return (r.daysOfWeek || []).indexOf(d) >= 0; }).map(function (d) { return FULL[d]; });
      if (!days.length) return '';
      base = 'Runs every ' + join(days) + ' at ' + when;
    } else if (r.type === 'monthly') {
      base = 'Runs on the ' + ordinal(Math.min(28, r.dayOfMonth || 1)) + ' of every month at ' + when;
    } else {
      var interval = Math.max(1, parseInt(r.interval, 10) || 1);
      base = interval > 1 ? 'Runs every ' + interval + ' days at ' + when
        : (r.weekdaysOnly ? 'Runs every weekday at ' + when : 'Runs every day at ' + when);
    }
    if (r.startDate) {
      base += ', from ' + dateLabel(r.startDate, true);
      if (r.endDate) base += ' to ' + dateLabel(r.endDate, true);
      base += '.';
    }
    return base;
  }

  function isoDate(d) {
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function defaults(now) {
    now = now || new Date();
    var start = new Date(now.getTime() + 24 * 3600 * 1000);
    var end = new Date(now.getTime() + 90 * 24 * 3600 * 1000);
    return { type: 'daily', interval: 1, weekdaysOnly: true, daysOfWeek: ['Mon'], dayOfMonth: 1, time: '02:00',
      startDate: isoDate(start), endDate: isoDate(end) };
  }

  function timeOptions() {
    var out = [];
    for (var h = 0; h < 24; h++) {
      for (var m = 0; m < 60; m += 15) {
        var v = String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0');
        out.push({ value: v, label: timeLabel(v) });
      }
    }
    return out;
  }

  // The server's own clock time, as the reply states it. The saved zone name can be a season old
  // ("EST" in July), so the zone shown comes from this run's offset.
  function nextLabel(iso) {
    if (!iso) return 'not scheduled';
    var m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d).*?(Z|[+-]\d\d:\d\d)?$/.exec(iso);
    if (!m) return iso;
    var clock = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]));
    var text = clock.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' }) + ' ' +
      clock.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' });
    if (!m[6]) return text;
    var offset = m[6] === 'Z' ? 0 : (m[6].charAt(0) === '-' ? -1 : 1) * (+m[6].slice(1, 3) * 60 + +m[6].slice(4));
    var at = new Date(iso), zone = '';
    if (-at.getTimezoneOffset() === offset) {
      zone = (at.toLocaleTimeString('en-US', { timeZoneName: 'short' }).match(/[^\d\s]*(?:[+-][\d:]+)?$/) || [''])[0];
    }
    return text + ' · ' + (zone || 'UTC' + (offset ? m[6] : ''));
  }

  function renderList(schedules) {
    if (!schedules || !schedules.length) return '<li class="issue-empty">No schedules.</li>';
    return schedules.map(function (s) {
      var last = (s.history || [])[0];
      var pill = '';
      if (last) {
        var cls = last.result === 'started' ? 'pill-ok' : (last.result === 'missed' || last.result === 'skipped-overlap') ? 'pill-warning' : 'pill-error';
        pill = '<span class="pill ' + cls + '" title="' + U.esc(last.at + (last.detail ? ' · ' + last.detail : '')) + '">' + U.esc(last.result) + '</span>';
      }
      return '<li class="bs-schedule' + (s.enabled ? '' : ' is-paused') + '" data-schedule="' + U.esc(s.id) + '">' +
        '<div class="bs-sch-head"><strong>' + U.esc(s.name) + '</strong>' + pill + '</div>' +
        '<div class="bs-sch-sum">' + U.esc(s.summaryText || '') + '</div>' +
        '<div class="bs-sch-next mono">' + (s.enabled ? 'next: ' + U.esc(nextLabel(s.nextRunAt)) : 'paused') + '</div>' +
        '<div class="bs-sch-actions">' +
        '<button type="button" class="grid-select-link" data-sch="edit">Edit</button>' +
        '<button type="button" class="grid-select-link" data-sch="run">Run now</button>' +
        '<button type="button" class="grid-select-link" data-sch="toggle">' + (s.enabled ? 'Pause' : 'Resume') + '</button>' +
        '</div></li>';
    }).join('');
  }

  var api = { summaryText: summaryText, defaults: defaults, timeOptions: timeOptions, renderList: renderList,
    timeLabel: timeLabel, nextLabel: nextLabel, ORDER: ORDER };
  root.BSSchedule = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
