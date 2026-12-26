/* Copyright (c) 2026 Meta-Xceed, Inc.
 * SPDX-License-Identifier: Apache-2.0 */
/*
 * Batch Studio - dependency graph as SVG: columns are waves, bands are
 * classes. No layout library; positions come straight from the plan's waves.
 */
(function (root) {
  'use strict';
  var U = root.BSUtil || (typeof require !== 'undefined' ? require('./bs-util.js') : null);
  var NODE_W = 280, NODE_H = 38, GAP_X = 72, GAP_Y = 14, PAD = 28, BAND_GAP = 24, LABEL_W = 70, HEAD_H = 26;
  var ACTION_SIZE = 28;

  function roundedPath(points) {
    var path = 'M ' + points[0][0] + ' ' + points[0][1];
    for (var i = 1; i < points.length - 1; i++) {
      var a = points[i - 1], b = points[i], c = points[i + 1];
      var before = Math.abs(b[0] - a[0]) + Math.abs(b[1] - a[1]);
      var after = Math.abs(c[0] - b[0]) + Math.abs(c[1] - b[1]);
      if (!before || !after) continue;
      var r = Math.min(6, before / 2, after / 2);
      path += ' L ' + (b[0] + (a[0] - b[0]) * r / before) + ' ' + (b[1] + (a[1] - b[1]) * r / before) +
        ' Q ' + b[0] + ' ' + b[1] + ' ' + (b[0] + (c[0] - b[0]) * r / after) + ' ' + (b[1] + (c[1] - b[1]) * r / after);
    }
    var last = points[points.length - 1];
    return path + ' L ' + last[0] + ' ' + last[1];
  }

  /* Pure layout: {nodes, edges, bands, width, height}. */
  function layout(plan, byName, names, opts) {
    var include = {};
    (names || plan.order).forEach(function (n) { include[n] = true; });
    var order = plan.order.filter(function (n) { return include[n]; });
    var waveOf = plan.waveOf || {};
    var maxWave = 0;
    order.forEach(function (n) { maxWave = Math.max(maxWave, waveOf[n] || 0); });
    var portW = 0;
    if (opts && opts.datasets) (plan.edges || []).forEach(function (e) {
      if (include[e.producer] && include[e.consumer]) (e.datasets || []).forEach(function (label) { portW = Math.max(portW, Math.min(134, 6.5 * label.length + 30)); });
    });
    var gapX = GAP_X + (opts && opts.datasets ? portW + 8 : 0);
    var bands = [];
    var y = PAD + HEAD_H;
    U.CLASSES.forEach(function (cls) {
      var members = order.filter(function (n) { return (byName[n] || {}).class === cls; });
      if (!members.length) return;
      var perWave = {};
      members.forEach(function (n) { var w = waveOf[n] || 0; (perWave[w] = perWave[w] || []).push(n); });
      var rows = 0;
      Object.keys(perWave).forEach(function (w) { rows = Math.max(rows, perWave[w].length); });
      var height = rows * NODE_H + (rows - 1) * GAP_Y + 2 * GAP_Y;
      bands.push({ cls: cls, y: y, height: height, perWave: perWave });
      y += height + BAND_GAP;
    });
    var nodes = [], at = {};
    bands.forEach(function (band) {
      Object.keys(band.perWave).forEach(function (w) {
        band.perWave[w].forEach(function (n, i) {
          var node = { name: n, cls: band.cls, wave: +w,
            x: PAD + LABEL_W + (+w) * (NODE_W + gapX), y: band.y + GAP_Y + i * (NODE_H + GAP_Y) };
          nodes.push(node);
          at[n] = node;
        });
      });
    });
    var visibleEdges = (plan.edges || []).filter(function (e) { return at[e.producer] && at[e.consumer]; });
    var ports = [], portFor = {};
    if (opts && opts.datasets) nodes.forEach(function (a) {
      var labels = [];
      visibleEdges.filter(function (e) { return e.producer === a.name; }).forEach(function (e) {
        (e.datasets || []).forEach(function (label) { if (labels.indexOf(label) < 0) labels.push(label); });
      });
      var shown = labels.length > 2 ? [labels[0], '+' + (labels.length - 1) + ' more'] : labels;
      portFor[a.name] = {};
      shown.forEach(function (label, i) {
        var port = { producer: a.name, label: label, x: a.x + NODE_W + 6,
          y: a.y + NODE_H / 2 + (shown.length === 2 ? (i ? 9 : -9) : 0), w: portW,
          more: labels.length > 2 && i === 1 ? labels.slice(1) : [] };
        ports.push(port);
        (port.more.length ? port.more : [label]).forEach(function (dataset) { portFor[a.name][dataset] = port; });
      });
    });
    var outgoing = {}, incoming = {}, corridors = [];
    nodes.slice().sort(function (a, b) { return a.y - b.y; }).forEach(function (n) {
      if (visibleEdges.some(function (e) { return e.producer === n.name; })) (outgoing[n.wave] = outgoing[n.wave] || []).push(n.name);
      if (visibleEdges.some(function (e) { return e.consumer === n.name; })) (incoming[n.wave] = incoming[n.wave] || []).push(n.name);
    });
    function corridor(a, b, xa, xb, target) {
      var intervals = nodes.filter(function (n) { return n.wave > a.wave && n.wave < b.wave; })
        .map(function (n) { return [n.y - 3, n.y + NODE_H + 3]; }).sort(function (a, b) { return a[0] - b[0]; });
      var merged = [];
      intervals.forEach(function (interval) {
        var last = merged[merged.length - 1];
        if (last && interval[0] <= last[1]) last[1] = Math.max(last[1], interval[1]);
        else merged.push(interval.slice());
      });
      var free = [], low = 0;
      merged.concat([[Math.max(y - BAND_GAP + PAD, 120), Infinity]]).forEach(function (interval) {
        if (interval[0] - low >= 8) free.push({ low: low, high: interval[0], mid: (low + interval[0]) / 2 });
        low = interval[1];
      });
      free.sort(function (a, b) { return Math.abs(a.mid - target) - Math.abs(b.mid - target) || a.mid - b.mid; });
      for (var i = 0; i < free.length; i++) {
        for (var j = 0; j <= corridors.length * 2 + 1; j++) {
          var yc = free[i].mid + (j % 2 ? 1 : -1) * Math.ceil(j / 2) * 5;
          if (yc <= free[i].low || yc >= free[i].high) continue;
          if (corridors.some(function (c) { return c.y === yc && Math.max(c.xa, xa) < Math.min(c.xb, xb); })) continue;
          corridors.push({ xa: xa, xb: xb, y: yc });
          return yc;
        }
      }
      // Keep a distinct ordinate inside a free corridor if five-pixel lanes are exhausted.
      var fallback = free[free.length - 1];
      var yc = fallback.mid;
      while (corridors.some(function (c) { return c.y === yc && Math.max(c.xa, xa) < Math.min(c.xb, xb); })) yc = (yc + fallback.low) / 2;
      corridors.push({ xa: xa, xb: xb, y: yc });
      return yc;
    }
    var edges = visibleEdges.map(function (e) {
      var a = at[e.producer], b = at[e.consumer];
      var port = portFor[a.name] && portFor[a.name][(e.datasets || [])[0]];
      var x1 = port ? port.x + port.w : a.x + NODE_W, y1 = port ? port.y : a.y + NODE_H / 2, x2 = b.x, y2 = b.y + NODE_H / 2;
      if (x2 <= x1) {   // same column (cycle members): loop round the right side
        x2 = b.x + NODE_W;
        var bulge = 36;
        return { producer: e.producer, consumer: e.consumer, datasets: e.datasets, evidence: e.evidence,
          d: 'M ' + x1 + ' ' + y1 + ' C ' + (x1 + bulge) + ' ' + y1 + ', ' + (x2 + bulge) + ' ' + y2 + ', ' + x2 + ' ' + y2,
          cls: edgeClass(e, byName), mid: { x: x1 + bulge * 0.75, y: (y1 + y2) / 2 } };
      }
      var xa = Math.min(x1 + (port ? 10 : 14) + 6 * outgoing[a.wave].indexOf(a.name), a.x + NODE_W + gapX - 14);
      var points = [[x1, y1], [xa, y1]];
      if (b.wave > a.wave + 1) {
        var xb = Math.max(b.x - 14 - 6 * incoming[b.wave].indexOf(b.name), b.x - gapX + 14);
        var yc = corridor(a, b, xa, xb, (y1 + y2) / 2);
        points.push([xa, yc], [xb, yc], [xb, y2]);
      } else points.push([xa, y2]);
      points.push([b.x - 3, y2]);
      var mid = { x: x1, y: y1 }, longest = -1;
      points.slice(1).forEach(function (p, i) {
        var prev = points[i], length = Math.abs(p[0] - prev[0]);
        if (p[1] === prev[1] && length > longest) { longest = length; mid = { x: (prev[0] + p[0]) / 2, y: p[1] }; }
      });
      return { producer: e.producer, consumer: e.consumer, datasets: e.datasets, evidence: e.evidence,
        points: points, d: roundedPath(points), cls: edgeClass(e, byName), mid: mid };
    });
    var result = { nodes: nodes, edges: edges, bands: bands, waves: maxWave + 1,
      width: PAD * 2 + LABEL_W + (maxWave + 1) * NODE_W + maxWave * gapX, height: Math.max(y - BAND_GAP + PAD, 120) };
    if (opts && opts.datasets) {
      result.ports = ports;
      ports.forEach(function (port) { result.width = Math.max(result.width, port.x + port.w + PAD); });
    }
    return result;
  }

  function edgeClass(e, byName) {
    var producerClass = (byName[e.producer] || {}).class;
    var cls = ['bs-edge', 'from-' + (U.CLASSES.indexOf(producerClass) >= 0 ? producerClass : 'other')];
    if (e.evidence === 'source') cls.push('is-source-only');
    if (e.crossesClass) cls.push('crosses-class');
    return cls.join(' ');
  }

  /* {upstream:{}, downstream:{}} for highlighting. */
  function related(name, edges) {
    function walk(forward) {
      var adj = {};
      (edges || []).forEach(function (e) {
        var a = forward ? e.producer : e.consumer, b = forward ? e.consumer : e.producer;
        (adj[a] = adj[a] || []).push(b);
      });
      var seen = {}, stack = (adj[name] || []).slice();
      while (stack.length) {
        var n = stack.pop();
        if (seen[n] || n === name) continue;
        seen[n] = true;
        (adj[n] || []).forEach(function (m) { stack.push(m); });
      }
      return seen;
    }
    return { upstream: walk(false), downstream: walk(true) };
  }

  function previewSet(name, edges) {
    var nodes = Object.create(null), indexes = [];
    nodes[name] = true;
    (edges || []).forEach(function (e, i) {
      if (e.producer !== name && e.consumer !== name) return;
      nodes[e.producer] = nodes[e.consumer] = true;
      indexes.push(i);
    });
    return { nodes: nodes, edges: indexes };
  }

  function actionItems(name, actions, running, dependents) {
    function item(action, label, icon, disabled, busy) {
      return { action: action, label: U.esc(label + ' — ' + name), icon: icon, disabled: disabled,
        stateClass: busy ? ' is-busy' : disabled ? ' is-disabled' : '' };
    }
    var hasLog = actions.hasLog && actions.hasLog[name] === true;
    var play = '<path d="M4 2l10 6-10 6z" fill="currentColor" stroke="none"></path>';
    var spinner = '<circle class="bs-act-spin" cx="8" cy="8" r="6" stroke-dasharray="26 12"></circle>';
    var log = '<path d="M3 1h6l4 4v10H3z M9 1v4h4 M5.5 8h5 m-5 3h5"></path>';
    var program = '<path d="M5 4 1 8l4 4 M11 4l4 4-4 4 M10 2 6 14"></path>';
    var runLabel = 'Run Program';
    if (running) runLabel = 'Running Program';
    else if (dependents) runLabel += ' + ' + U.plural(dependents, 'dependent');
    return [
      item('run', runLabel, running ? spinner : play, running || !actions.canRun, running),
      item('log', hasLog ? 'View Log' : 'No log available', log, !hasLog),
      item('program', 'View Program', program, false)
    ];
  }

  function renderActionFace(icon) {
    return '<rect class="bs-act-bg" width="' + ACTION_SIZE + '" height="' + ACTION_SIZE + '" rx="6"></rect>' +
      '<svg x="6" y="6" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">' + icon + '</svg>';
  }

  function renderNodeActions(node, name, actions, running, dim, dependents) {
    var buttons = actionItems(node.name, actions, running, dependents).map(function (item, index) {
      return '<g class="bs-act bs-act-' + item.action + item.stateClass +
        '" data-act="' + item.action + '" data-name="' + name + '" role="button" tabindex="' + (item.disabled ? '-1' : '0') +
        '" aria-label="' + item.label + '" data-tip="' + item.label + '"' +
        (item.disabled ? ' aria-disabled="true"' : '') + ' transform="translate(' + (154 + 34 * index) + ' 5)">' +
        renderActionFace(item.icon) + '</g>';
    }).join('');
    return '<g class="bs-acts' + (dim ? ' is-dim' : '') + '" data-name="' + name +
      '" transform="translate(' + node.x + ' ' + node.y + ')">' + buttons + '</g>';
  }

  function renderSvg(lay, opts) {
    opts = opts || {};
    var status = opts.status || {};
    var planEdges = opts.planEdges || lay.edges;
    var rel = opts.focus ? related(opts.focus, planEdges) : null;
    var parts = [];
    parts.push('<svg class="bs-graph" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + lay.width + ' ' + lay.height +
      '" width="' + (opts.fit ? '100%' : lay.width) + '" role="' + (opts.actions ? 'group' : 'img') + '" aria-label="Dependency graph, ' +
      lay.nodes.length + ' programs, ' + lay.edges.length + ' edges">');
    parts.push('<defs>');
    if (opts.actions) parts.push('<clipPath id="bsNodeNameClip"><rect x="20" width="128" height="' + NODE_H + '"></rect></clipPath>');
    ['sdtm', 'adam', 'tlf', 'other', 'amber', 'hot', 'up'].forEach(function (color) {
      parts.push('<marker id="bsArrow-' + color + '" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">' +
        '<path d="M0 0 L8 4 L0 8 z" class="bs-arrow is-' + color + '"></path></marker>');
    });
    parts.push('</defs>');
    for (var w = 0; w < lay.waves; w++) {
      var column = lay.nodes.filter(function (n) { return n.wave === w; })[0];
      var x = column ? column.x : PAD + LABEL_W + w * (NODE_W + GAP_X);
      parts.push('<text class="bs-wave-label" x="' + (x + NODE_W / 2) + '" y="' + (PAD + 12) + '" text-anchor="middle">group ' + w + '</text>');
    }
    lay.bands.forEach(function (band, i) {
      parts.push('<rect class="bs-lane' + (i % 2 ? ' is-alt' : '') + '" x="' + (PAD / 2) + '" y="' + band.y + '" width="' +
        (lay.width - PAD) + '" height="' + band.height + '" rx="10"></rect>');
      parts.push('<text class="bs-band-label" x="' + (PAD) + '" y="' + (band.y + 22) + '">' + U.CLASS_LABEL[band.cls] + '</text>');
    });
    lay.edges.forEach(function (e) {
      var hot = rel && ((e.consumer === opts.focus || rel.downstream[e.consumer]) && (e.producer === opts.focus || rel.downstream[e.producer]));
      var up = rel && ((e.producer === opts.focus || rel.upstream[e.producer]) && (e.consumer === opts.focus || rel.upstream[e.consumer]));
      var dim = rel && !hot && !up;
      var color = hot ? 'hot' : up ? 'up' : e.cls.indexOf('crosses-class') >= 0 ? 'amber' : e.cls.match(/from-(sdtm|adam|tlf|other)/)[1];
      var attributes = ' data-producer="' + U.esc(e.producer) + '" data-consumer="' + U.esc(e.consumer) + '"';
      parts.push('<path class="bs-edge-halo" d="' + e.d + '"' + attributes + '></path>');
      parts.push('<path class="' + e.cls + (hot ? ' is-hot' : '') + (up ? ' is-up' : '') + (dim ? ' is-dim' : '') +
        '" d="' + e.d + '" marker-end="url(#bsArrow-' + color + ')"' + attributes + '><title>' + U.esc(e.producer + ' → ' + e.consumer + ': ' +
        (e.datasets || []).join(', ') + ' (' + e.evidence + ')') + '</title></path>');
    });
    if (opts.datasets) (lay.ports || []).forEach(function (port) {
      var dim = rel && port.producer !== opts.focus && !rel.upstream[port.producer] && !rel.downstream[port.producer];
      var max = Math.max(1, Math.floor((port.w - 26) / 6.5));
      var label = port.label.length > max ? port.label.slice(0, max - 1) + '…' : port.label;
      var kind = U.fileKind(port.more.length ? port.more[0] : port.label);
      parts.push('<g class="bs-ds-pill' + (dim ? ' is-dim' : '') + '" data-producer="' + U.esc(port.producer) + '"><title>' +
        U.esc(port.more.length ? port.more.join(', ') : port.label) + '</title><rect x="' + port.x + '" y="' + (port.y - 8) + '" width="' + port.w +
        '" height="16" rx="8"></rect><g transform="translate(' + (port.x + 6) + ' ' + (port.y - 6) + ')">' + U.fileIconHtml(kind) + '</g>' +
        '<text x="' + (port.x + 14 + (port.w - 14) / 2) + '" y="' + (port.y + 3) + '" text-anchor="middle">' + U.esc(label) + '</text></g>');
    });
    lay.nodes.forEach(function (n) {
      var cls = ['bs-node', 'cls-' + n.cls];
      if (opts.focus === n.name) cls.push('is-selected');
      if (rel && rel.upstream[n.name]) cls.push('is-up');
      if (rel && rel.downstream[n.name]) cls.push('is-down');
      var dim = rel && opts.focus !== n.name && !rel.upstream[n.name] && !rel.downstream[n.name];
      if (dim) cls.push('is-dim');
      var st = status[n.name] || 'none';
      var live = opts.actions && (st === 'running' || st === 'waiting');
      var startedAt = st === 'running' && opts.startedAt && opts.startedAt[n.name];
      var elapsed = startedAt ? ' <tspan class="bs-elapsed" data-run-start="' + U.esc(startedAt) + '"></tspan>' : '';
      var name = U.esc(n.name);
      var characters = Array.from(n.name);
      var label = characters.length > 17 ? characters.slice(0, 16).join('') + '…' : n.name;
      parts.push('<g class="' + cls.join(' ') + '" data-name="' + name + '" tabindex="0" role="button" transform="translate(' + n.x + ' ' + n.y + ')">' +
        '<title>' + U.esc(n.name + ' · ' + U.CLASS_LABEL[n.cls] + ' · group ' + n.wave) + '</title>' +
        '<rect class="box" width="' + NODE_W + '" height="' + NODE_H + '" rx="9"></rect>' +
        '<rect class="bar" width="4" height="' + (NODE_H - 12) + '" x="7" y="6" rx="2"></rect>' +
        '<text class="name" x="20" y="' + (live ? 15 : NODE_H / 2 + 4) + '"' +
        (opts.actions ? ' clip-path="url(#bsNodeNameClip)"' : '') + '>' + U.esc(label) + '</text>' +
        (live ? '<text class="bs-node-state is-' + st + '" x="20" y="30">' +
          (st === 'running' ? 'Running…' + elapsed : 'Waiting') + '</text>' : '') +
        '<circle class="dot st-' + st + '" cx="' + (NODE_W - 14) + '" cy="' + (NODE_H / 2) + '" r="4"></circle></g>');
      if (opts.actions) {
        var dependents = Object.keys(related(n.name, planEdges).downstream).length;
        parts.push(renderNodeActions(n, name, opts.actions, st === 'running', dim, dependents));
      }
    });
    parts.push('</svg>');
    return parts.join('');
  }

  /* HTML list layout: intervals share a lane only when their endpoints do not overlap. */
  function listLayout(order, edges, focus, byName) {
    var positions = new Map();
    var rows = order.map(function (name, index) {
      positions.set(name, index);
      var p=(byName || {})[name] || {};
      function labels(kind) { return Array.from(new Set((p[kind] || []).map(function(e) { return e.label; }).filter(Boolean))); }
      return { name: name, index: index, writes: byName?labels('writes'):[], reads: byName?labels('reads'):[],
        linked: new Set(), related: !focus || name === focus };
    });
    var arcs = (edges || []).filter(function (edge) {
      return positions.has(edge.producer) && positions.has(edge.consumer) && edge.producer !== edge.consumer;
    }).map(function (edge) {
      var from = positions.get(edge.producer), to = positions.get(edge.consumer);
      var datasets = (edge.datasets || []).slice();
      datasets.forEach(function (dataset) {
        rows[from].linked.add(dataset); rows[to].linked.add(dataset);
        if (!byName) {
          if (rows[from].writes.indexOf(dataset) < 0) rows[from].writes.push(dataset);
          if (rows[to].reads.indexOf(dataset) < 0) rows[to].reads.push(dataset);
        }
        // Equivalent keys can have different display labels at either end.
        if (byName) {
          var reads=((byName[edge.consumer] || {}).reads || []).filter(function(e) { return e.label===dataset && e.key; });
          ((byName[edge.producer] || {}).writes || []).forEach(function(e) {
            if(e.key && reads.some(function(r) { return r.key===e.key; })) rows[from].linked.add(e.label);
          });
        }
      });
      if (edge.producer === focus || edge.consumer === focus) rows[from].related = rows[to].related = true;
      return { producer: edge.producer, consumer: edge.consumer, from: from, to: to,
        lane: 0, backward: to < from, datasets: datasets };
    });
    rows.forEach(function(row) {
      ['writes','reads'].forEach(function(kind) {
        row[kind]=row[kind].filter(function(label) { return row.linked.has(label); }).concat(
          row[kind].filter(function(label) { return !row.linked.has(label); }));
      });
    });
    if (focus) arcs = arcs.filter(function (arc) { return arc.producer === focus || arc.consumer === focus; });
    arcs.sort(function (a, b) { return Math.abs(a.to - a.from) - Math.abs(b.to - b.from) || a.from - b.from || a.to - b.to; });
    var lanes = [];
    arcs.forEach(function (arc) {
      var low = Math.min(arc.from, arc.to), high = Math.max(arc.from, arc.to), lane = 0;
      while (lanes[lane] && lanes[lane].some(function (other) { return low <= other.high && high >= other.low; })) lane += 1;
      if (!lanes[lane]) lanes[lane] = [];
      lanes[lane].push({ low: low, high: high });
      arc.lane = lane;
    });
    return { rows: rows, arcs: arcs, lanes: lanes.length };
  }

  function matchOrder(order, byName, query) {
    query = String(query || '').trim().toLowerCase();
    if (!query) return order;
    return order.filter(function (name) {
      var p = (byName || {})[name] || {};
      return [name].concat((p.reads || []).concat(p.writes || []).map(function (e) { return e.label || ''; }))
        .some(function (text) { return String(text).toLowerCase().indexOf(query) >= 0; });
    });
  }

  function highlight(text, query) {
    text = String(text);
    query = String(query || '').trim().toLowerCase();
    if (!query) return U.esc(text);
    var lower = text.toLowerCase(), parts = [], start = 0, index;
    while ((index = lower.indexOf(query, start)) >= 0) {
      parts.push(U.esc(text.slice(start, index)), '<mark class="dep-hit">', U.esc(text.slice(index, index + query.length)), '</mark>');
      start = index + query.length;
    }
    parts.push(U.esc(text.slice(start)));
    return parts.join('');
  }

  function renderListActions(name, escapedName, opts, dim) {
    var status = (opts.status || {})[name];
    var running = status === 'running';
    var startedAt = running && opts.startedAt && opts.startedAt[name];
    var elapsed = startedAt ? ' <span class="bs-elapsed" data-run-start="' + U.esc(startedAt) + '"></span>' : '';
    var state = running || status === 'waiting' ?
      '<span class="dep-state is-' + status + '">' + (running ? 'Running…' + elapsed : 'Waiting') + '</span>' : '';
    var dependents = Object.keys(related(name, opts.planEdges).downstream).length;
    var buttons = actionItems(name, opts.actions, running, dependents).map(function (item) {
      return '<button type="button" class="bs-act bs-act-' + item.action + ' dep-act' + item.stateClass +
        '" data-act="' + item.action + '" data-name="' + escapedName + '" aria-label="' + item.label +
        '" data-tip="' + item.label + '"' + (item.disabled ? ' aria-disabled="true" tabindex="-1"' : '') +
        '><svg width="' + ACTION_SIZE + '" height="' + ACTION_SIZE + '" viewBox="0 0 ' + ACTION_SIZE + ' ' + ACTION_SIZE +
        '" aria-hidden="true">' + renderActionFace(item.icon) + '</svg></button>';
    }).join('');
    return state + '<span class="dep-acts bs-acts' + (dim ? ' is-dim' : '') + '">' + buttons + '</span>';
  }

  function renderList(lay, opts) {
    opts = opts || {};
    if (!lay.rows.length) return '<div class="grid-empty">' + (opts.query ? 'No dependencies match “' + U.esc(opts.query) + '”.' : 'No programs to draw.') + '</div>';
    var actionRelations = opts.actions && opts.focus ? related(opts.focus, opts.planEdges) : null;
    var step = Math.min(12, 120 / Math.max(1, lay.lanes)), gutter = 24 + step * lay.lanes, cardX = gutter - 4;
    var rowTops = [], rowHeights = [], height = 0;
    lay.rows.forEach(function(row, i) {
      var backward = lay.arcs.some(function(arc) { return arc.backward && arc.consumer === row.name; });
      rowTops[i] = height;
      rowHeights[i] = Math.max(40, 16 + 24 * (Math.max(1, row.reads.length + row.writes.length) + (backward ? 1 : 0)));
      height += rowHeights[i] + (i < lay.rows.length - 1 ? 16 : 0);
    });
    var parts = [];
    if (opts.focus) parts.push('<p class="dep-hint">Showing links for <span class="mono">' + U.esc(opts.focus) + '</span> · <button type="button" class="btn btn-xs" data-deps-all>Show all links</button></p>');
    parts.push('<div class="dep-list" style="padding-left:' + gutter + 'px">');
    parts.push('<svg class="dep-gutter" width="' + gutter + '" height="' + height + '" viewBox="0 0 ' + gutter + ' ' + height + '" aria-hidden="true" focusable="false">');
    parts.push('<defs><marker id="depListArrow" viewBox="0 0 8 8" refX="6" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto"><path class="dep-arrow" d="M1 1 L6 4 L1 7"/></marker>' +
      '<marker id="depListBackArrow" viewBox="0 0 8 8" refX="6" refY="4" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto"><path class="dep-arrow is-backward" d="M1 1 L6 4 L1 7"/></marker></defs>');
    lay.arcs.forEach(function (arc) {
      var x = gutter - 16 - arc.lane * step, y = rowTops[arc.from] + rowHeights[arc.from] / 2, y2 = rowTops[arc.to] + rowHeights[arc.to] / 2;
      var direction = arc.backward ? -1 : 1, radius = 6;
      var d = 'M ' + cardX + ' ' + y + ' H ' + (x + radius) + ' Q ' + x + ' ' + y + ' ' + x + ' ' + (y + direction * radius) +
        ' V ' + (y2 - direction * radius) + ' Q ' + x + ' ' + y2 + ' ' + (x + radius) + ' ' + y2 + ' H ' + cardX;
      var cls = arc.backward ? ' is-backward' : '';
      parts.push('<path class="dep-arc' + cls + '" d="' + d + '" marker-end="url(#' + (arc.backward ? 'depListBackArrow' : 'depListArrow') + ')"><title>' +
        U.esc(arc.producer + ' → ' + arc.consumer + ': ' + arc.datasets.join(', ')) + '</title></path>');
      parts.push('<circle class="dep-source' + cls + '" cx="' + cardX + '" cy="' + y + '" r="3"/>');
    });
    parts.push('</svg>');
    function tags(kind, datasets, linked) {
      return datasets.map(function(dataset) {
        return '<span class="dep-tag' + (linked.has(dataset) ? '' : ' is-unlinked') + '" title="' + U.esc(kind + ' ' + dataset) + '">' +
          U.fileIconHtml(U.fileKind(dataset)) + '<span class="dep-tag-text">' + kind + ' ' + highlight(dataset, opts.query) + '</span></span>';
      }).join('');
    }
    lay.rows.forEach(function (row, rowIndex) {
      var program = (opts.byName || {})[row.name] || {};
      var cls = U.CLASSES.indexOf(program.class) >= 0 ? program.class : 'other';
      var group = (opts.waveOf || {})[row.name] || 0;
      var backward = lay.arcs.some(function (arc) { return arc.backward && arc.consumer === row.name; });
      var name = U.esc(row.name);
      var dimActions = actionRelations && opts.focus !== row.name &&
        !actionRelations.upstream[row.name] && !actionRelations.downstream[row.name];
      parts.push('<div class="dep-card cls-' + cls + (opts.focus === row.name ? ' is-selected' : '') + (!row.related ? ' is-dim' : '') +
        '" data-name="' + name + '" style="height:' + rowHeights[rowIndex] + 'px" tabindex="0"' +
        (opts.actions ? ' role="group" aria-label="' + name + '">' : ' role="button">') +
        '<span class="dep-name mono" title="' + name + '">' + highlight(row.name, opts.query) + '</span>' +
        '<span class="dep-group mono">g' + U.esc(group) + '</span>' +
        (opts.actions ? renderListActions(row.name, name, opts, dimActions) : '') +
        '<span class="dep-tags">' + tags('reads', row.reads, row.linked) + tags('writes', row.writes, row.linked) +
        (!row.writes.length && !row.reads.length ? '<span class="dep-tag is-unlinked" title="No literal dataset paths were detected in this program.">no datasets found</span>' : '') +
        (backward ? '<span class="dep-tag is-backward">runs before its input</span>' : '') + '</span></div>');
    });
    parts.push('</div>');
    return parts.join('');
  }

  /* Standalone SVG with inline colours, for Export SVG. */
  function exportSvg(lay, opts) {
    var svg = renderSvg(lay, Object.assign({}, opts || {}, { fit: false, actions: null }));
    var style = '<style>text{font-family:IBM Plex Mono,monospace;font-size:12px;fill:#1c1815}' +
      '.bs-lane{fill:#faf8f4}.bs-lane.is-alt{fill:#f4f1ea}.bs-band-label,.bs-wave-label{fill:#6f655c;font-size:11px}' +
      '.box{fill:#fff;stroke:rgba(28,24,21,.28)}.cls-sdtm .bar{fill:#378add}.cls-adam .bar{fill:#8b5cf6}' +
      '.cls-tlf .bar{fill:#ff7a59}.cls-other .bar{fill:#6f655c}.bs-edge{fill:none;stroke:rgba(28,24,21,.35);stroke-width:1.3}' +
      '.bs-edge-halo{fill:none;stroke:#faf8f4;stroke-width:5;stroke-linecap:round}.is-source-only{stroke-dasharray:4 3}.crosses-class{stroke:#f5a623}.bs-arrow{fill:rgba(28,24,21,.45)}' +
      '.bs-edge.from-sdtm{stroke:#378add}.bs-edge.from-adam{stroke:#8b5cf6}.bs-edge.from-tlf{stroke:#ff7a59}.bs-edge.from-other{stroke:#6f655c}' +
      '.bs-edge[class*="from-"]{opacity:.7}.bs-edge.crosses-class{stroke:#f5a623}.bs-edge.is-hot{stroke:#8b5cf6;stroke-width:2;opacity:1}.bs-edge.is-up{stroke:#378add;stroke-width:2;opacity:1}' +
      '.bs-arrow.is-sdtm,.bs-arrow.is-up{fill:#378add}.bs-arrow.is-adam,.bs-arrow.is-hot{fill:#8b5cf6}.bs-arrow.is-tlf{fill:#ff7a59}.bs-arrow.is-other{fill:#6f655c}.bs-arrow.is-amber{fill:#f5a623}' +
      '.dot{fill:#c9c1b7}.st-ok{fill:#639922}.st-warning{fill:#f5a623}.st-error{fill:#d64545}' +
      '.bs-ds-pill > rect{fill:#f2edfe}.bs-ds-pill text{font-size:10px;fill:#5b3fb0}' +
      '.bs-ficon{fill:none;stroke-width:1.6}.bs-ficon-dataset{color:#378add}.bs-ficon-rds{color:#8b5cf6}.bs-ficon-xlsx{color:#639922}' +
      '.bs-ficon-csv{color:#f5a623}.bs-ficon-rtf{color:#ff7a59}.bs-ficon-file{color:#6f655c}</style>';
    return svg.replace('<defs>', style + '<defs>');
  }

  /* The List view's file icons as PDF strokes; (x, y) is the top-left corner. */
  var PDF_ICON_COLORS = { dataset: '#378ADD', rds: '#8B5CF6', xlsx: '#639922', csv: '#F5A623', rtf: '#FF7A59', file: '#6F655C' };
  function pdfFileIcon(doc, kind, x, y, size) {
    if (!PDF_ICON_COLORS[kind]) kind = 'file';
    var k = 0.5523, ops;
    function lines(points) { return points.map(function (p, i) { return [i ? 'L' : 'M', p[0], p[1]]; }); }
    var page = [['M', 3, 1.5], ['L', 9, 1.5], ['L', 13, 5.5], ['L', 13, 14.5], ['L', 3, 14.5], ['Z']].concat(lines([[9, 1.5], [9, 5.5], [13, 5.5]]));
    if (kind === 'dataset') {
      ops = [['M', 13, 3.5], ['C', 13, 3.5 + 2 * k, 8 + 5 * k, 5.5, 8, 5.5], ['C', 8 - 5 * k, 5.5, 3, 3.5 + 2 * k, 3, 3.5],
        ['C', 3, 3.5 - 2 * k, 8 - 5 * k, 1.5, 8, 1.5], ['C', 8 + 5 * k, 1.5, 13, 3.5 - 2 * k, 13, 3.5], ['Z'],
        ['M', 3, 3.5], ['L', 3, 12.5], ['C', 3, 15.2, 13, 15.2, 13, 12.5], ['L', 13, 3.5],
        ['M', 3, 8], ['C', 3, 10.7, 13, 10.7, 13, 8]];
    } else if (kind === 'rds') {
      ops = lines([[8, 1.5], [14, 5], [14, 11], [8, 14.5], [2, 11], [2, 5]]).concat([['Z']], lines([[2, 5], [8, 8.5], [14, 5]]), lines([[8, 8.5], [8, 14.5]]));
    } else if (kind === 'xlsx') {
      ops = lines([[2, 2], [14, 2], [14, 14], [2, 14]]).concat([['Z']], lines([[2, 6], [14, 6]]), lines([[2, 10], [14, 10]]), lines([[6, 2], [6, 14]]));
    } else if (kind === 'csv') {
      ops = [];
      [4, 8, 12].forEach(function (row) { ops = ops.concat(lines([[5, row], [14, row]]), lines([[2, row], [2.5, row]])); });
    } else if (kind === 'rtf') {
      ops = page.concat(lines([[5, 8], [11, 8]]), lines([[5, 11], [11, 11]]));
    } else {
      ops = page;
    }
    var scale = size / 16;
    doc.path(ops.map(function (op) {
      return [op[0]].concat(op.slice(1).map(function (v, i) { return (i % 2 ? y : x) + v * scale; }));
    }), { color: PDF_ICON_COLORS[kind], width: 1.6 * scale });
    return doc;
  }

  /* Offline report; diagram pages share fixed row positions so crossing arcs
     retain their lane and direction on every intervening page. */
  function buildDepsPdf(Pdf, data) {
    var doc = new Pdf.Doc({size:'letter', title:data.study + ' - Dependencies', author:'Batch Studio', compress:false});
    doc.footer(function(n, total) { this.text('Batch Studio · ' + data.study + ' · page ' + n + ' of ' + total, {size:8}); });
    var info = Object.create(null);
    data.programs.forEach(function(p) { info[p.name] = p; });
    doc.heading('Batch Studio',1).text('Dependencies report',{size:14}).space(14);
    doc.facts([['Study',data.study],['Study folder',data.root],['Generated',data.generated],
      ['Programs',String(data.order.length)],['Dependencies',String(data.edges.length)]]);
    doc.table([{title:'#',width:25},{title:'Program',width:100},{title:'Folder',width:190},
      {title:'Group',width:35},{title:'Modified',width:95},{title:'Size',width:55}],
      data.order.map(function(name,i) { var p=info[name] || {}; return [i+1,name,p.folder || data.root,
        p.wave == null ? '—' : 'g'+p.wave,p.modified || '—',U.formatBytes(p.size)]; }));
    doc.pageBreak();
    var lay = listLayout(data.order,data.edges,null,data.byName), top=132;
    var firstPage=doc.pages.length, gutter=Math.min(200,Math.max(40,lay.lanes*12+16)), cardX=40+gutter;
    var colors={sdtm:'#378ADD',adam:'#8B5CF6',tlf:'#FF7A59',other:'#6F655C'};
    var cardWidth=doc.width-40-cardX, mid=cardX+9+(cardWidth-18)/2;
    function clipped(text,width,size) {
      var max=Math.max(1,Math.floor(width/(size*0.95)));
      return text.length>max?text.slice(0,max-1)+'…':text;
    }
    function wrapped(text,width,size) {
      var lines=[],line='';
      Array.from(text).forEach(function(ch) {
        if(line && doc.measure(line+ch,size)>width) {lines.push(line);line='';}
        line+=ch;
      });
      if(line)lines.push(line);
      return lines;
    }
    // Split unusually large cards across pages without omitting any evidence.
    var pages=[[]], cursor=top, maxLines=Math.max(1,Math.floor((doc.bottom-top-24)/10));
    lay.rows.forEach(function(row,index) {
      var tags=row.reads.map(function(label){return {text:'reads '+label,file:label};}).concat(
        row.writes.map(function(label){return {text:'writes '+label,file:label};}));
      if(!tags.length)tags=[{text:'no datasets found'}];
      var lines=[];
      tags.forEach(function(tag){
        var indent=tag.file==null?0:9;
        lines=lines.concat(wrapped(tag.text,cardX+cardWidth-9-mid-indent,6).map(function(text,i){
          return {text:text,indent:indent,kind:i===0 && indent?U.fileKind(tag.file):null};
        }));
      });
      for(var offset=0;offset<lines.length;) {
        var remaining=Math.floor((doc.bottom-cursor-24)/10);
        if(remaining<1) {pages.push([]);cursor=top;remaining=maxLines;}
        // Keep ordinary cards together when they fit on a fresh page.
        if(offset===0 && lines.length<=maxLines && lines.length>remaining) {
          pages.push([]);cursor=top;remaining=maxLines;
        }
        var chunk=lines.slice(offset,offset+Math.min(maxLines,remaining)), h=24+10*chunk.length;
        pages[pages.length-1].push({index:index,row:row,y:cursor,height:h,lines:chunk,continued:offset>0});
        cursor+=h+4;offset+=chunk.length;
      }
    });
    pages.forEach(function(segments,page) {
      if(page)doc.pageBreak();
      doc.heading('Dependency diagram',2);
      doc.text(data.study + (pages.length>1?' · '+(page+1)+' of '+pages.length:''),{size:9});
      var start=segments.length?segments[0].index:0,end=segments.length?segments[segments.length-1].index+1:0;
      var bottom=doc.bottom, before=false, after=false;
      function anchor(index) {
        var segment=segments.find(function(s){return s.index===index;});
        return segment?segment.y+12:(index<start?top-8:bottom);
      }
      lay.arcs.forEach(function(a) {
        var lo=Math.min(a.from,a.to),hi=Math.max(a.from,a.to);
        if(hi<start || lo>=end)return;
        var x=cardX-12-(a.lane+1)*(gutter-20)/Math.max(1,lay.lanes);
        var color=a.backward?'#F5A623':'#7F77DD';
        var fromHere=a.from>=start && a.from<end,toHere=a.to>=start && a.to<end;
        var fromY=anchor(a.from),toY=anchor(a.to),pts=[];
        if(fromHere)pts.push([cardX-2,fromY]);
        pts.push([x,fromY],[x,toY]);
        if(toHere)pts.push([cardX-2,toY]);
        doc.polyline(pts,{color:color,width:0.8});
        if(fromHere)doc.dot(cardX-2,fromY,1.7,color);
        if(toHere)doc.arrowHead(cardX-2,toY,'right',color);
        before=before || lo<start;after=after || hi>=end;
      });
      if(before)doc.drawText('continues from page '+(firstPage+page-1),40,top-14,7,false,'#6F655C');
      if(after)doc.drawText('continues on page '+(firstPage+page+1),40,bottom+12,7,false,'#6F655C');
      segments.forEach(function(segment) {
        var row=segment.row,y=segment.y,p=info[row.name] || {};
        doc.rect(cardX,y,cardWidth,segment.height,{fill:'#FAF9F7',stroke:'#DDD8D2',width:0.5});
        doc.rect(cardX,y,3,segment.height,{fill:colors[(data.classOf || {})[row.name]] || colors.other});
        doc.drawText(clipped(row.name,cardWidth-60,9),cardX+9,y+10,9,true);
        doc.drawText(p.wave==null?'':'g'+p.wave,doc.width-66,y+10,8,false,'#6F655C');
        if(segment.continued)doc.drawText('continued',cardX+9,y+22,6,false,'#6F655C');
        segment.lines.forEach(function(line,i) {
          if(line.kind)pdfFileIcon(doc,line.kind,mid,y+18.5+i*10,7);
          doc.drawText(line.text,mid+line.indent,y+24+i*10,6,false,'#6F655C');
        });
      });
      if(!lay.rows.length)doc.text('No programs in this study.');
    });
    return doc.toBytes();
  }

  var api = { matchOrder: matchOrder, highlight: highlight, previewSet: previewSet, pdfFileIcon: pdfFileIcon, buildDepsPdf: buildDepsPdf, listLayout: listLayout, renderList: renderList, layout: layout, related: related, renderSvg: renderSvg, exportSvg: exportSvg, NODE_W: NODE_W, NODE_H: NODE_H };
  root.BSGraph = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
