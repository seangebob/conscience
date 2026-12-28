// M8: the graph, the timeline and the panel. Plain DOM, no library.
// Text from the data goes in only through textContent, never as HTML.
"use strict";

const DATA = window.CONSCIENCE;
const SVG = "http://www.w3.org/2000/svg";   // a namespace name, not a request
const DAY = 86400 * 1000;

function el(tag, attrs = {}, text) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

function weekDate(week) {
  const d = new Date(Date.parse(DATA.start + "T00:00:00Z") + week * 7 * DAY);
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
}

// -- layout: a small force simulation, run once, the same every time ---------

// Where nodes may go. The margins shrink in a narrow space, so there is always room.
function bounds(width, height) {
  const left = Math.min(50, width * 0.1), top = Math.min(40, height * 0.1);
  return { left, right: width - Math.min(150, width * 0.3), top, bottom: height - top };
}

function layout(nodes, edges, width, height) {
  // Fruchterman–Reingold: pairs push apart, edges pull together. You stay in the middle.
  const n = nodes.length;
  const { left, right, top, bottom } = bounds(width, height);
  const cx = (left + right) / 2, cy = (top + bottom) / 2;
  const pos = nodes.map((node, i) => {
    const angle = (2 * Math.PI * i) / Math.max(n, 1);
    const r = node.kind === "self" ? 0 : Math.min(right - left, bottom - top) * 0.3;
    return { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
  });
  const index = new Map(nodes.map((node, i) => [node.id, i]));
  const maxW = Math.max(1, ...edges.map(e => e.weight));
  const k = Math.sqrt(((right - left) * (bottom - top)) / Math.max(n, 1)) * 0.38;
  const steps = 500;
  for (let step = 0; step < steps; step++) {
    const temp = (Math.min(right - left, bottom - top) / 8) * (1 - step / steps) + 0.5;
    const move = pos.map(() => ({ x: 0, y: 0 }));
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = pos[i].x - pos[j].x, dy = pos[i].y - pos[j].y;
        const d = Math.max(Math.hypot(dx, dy), 0.01);
        const push = (k * k) / d / d;
        move[i].x += dx * push; move[i].y += dy * push;
        move[j].x -= dx * push; move[j].y -= dy * push;
      }
    }
    for (const e of edges) {
      const a = index.get(e.source), b = index.get(e.target);
      if (a === undefined || b === undefined) continue;
      const dx = pos[b].x - pos[a].x, dy = pos[b].y - pos[a].y;
      const d = Math.max(Math.hypot(dx, dy), 0.01);
      const strength = 0.4 + 0.6 * Math.log1p(e.weight) / Math.log1p(maxW);   // heavier pulls closer
      const pull = (d / k) * strength;
      move[a].x += dx * pull / d * d / k; move[a].y += dy * pull / d * d / k;
      move[b].x -= dx * pull / d * d / k; move[b].y -= dy * pull / d * d / k;
    }
    for (let i = 0; i < n; i++) {
      if (nodes[i].kind === "self") { pos[i].x = cx; pos[i].y = cy; continue; }
      move[i].x += (cx - pos[i].x) * 0.06;          // gravity keeps loners on screen
      move[i].y += (cy - pos[i].y) * 0.06;
      const m = Math.max(Math.hypot(move[i].x, move[i].y), 0.01);
      const step_ = Math.min(m, temp);
      pos[i].x = Math.min(right, Math.max(left, pos[i].x + move[i].x / m * step_));
      pos[i].y = Math.min(bottom, Math.max(top, pos[i].y + move[i].y / m * step_));
    }
  }
  // Then pull apart anything still close enough for labels to collide.
  const gap = 90;
  for (let pass = 0; pass < 200; pass++) {
    let moved = false;
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = pos[j].x - pos[i].x, dy = (pos[j].y - pos[i].y) * 2.5;   // labels are wide, not tall
        const d = Math.hypot(dx, dy);
        if (d >= gap) continue;
        const push = (gap - d) / 2 / Math.max(d, 0.01);
        const ux = d ? dx * push : push, uy = d ? dy * push / 2.5 : 0;
        for (const [who, sign] of [[i, -1], [j, 1]]) {
          if (nodes[who].kind === "self") continue;
          pos[who].x = Math.min(right, Math.max(left, pos[who].x + sign * ux));
          pos[who].y = Math.min(bottom, Math.max(top, pos[who].y + sign * uy));
        }
        moved = true;
      }
    }
    if (!moved) break;
  }
  return pos;
}

// -- the graph -----------------------------------------------------------------

const graph = document.getElementById("graph");
const slider = document.getElementById("week");
const when = document.getElementById("when");
const panel = document.getElementById("panel");
const play = document.getElementById("play");
let selected = null;
let drawn = { nodes: [], edges: [] };   // made once; a new layout only moves them
let laid = null;                        // the last full layout, and the size it was for
let shown = null;                       // the size the drawing fits now

function frame() {
  const { width, height } = graph.getBoundingClientRect();
  // Behind Messages it has no size: keep the last one.
  return { width: width || (shown ? shown.width : 900), height: height || (shown ? shown.height : 600) };
}

function build() {
  const index = new Map(DATA.nodes.map((node, i) => [node.id, i]));
  const maxM = Math.max(1, ...DATA.nodes.filter(n => n.kind !== "self").map(n => n.messages));
  const maxW = Math.max(1, ...DATA.edges.map(e => e.weight));
  const edgeLayer = svg("g"), nodeLayer = svg("g");
  graph.replaceChildren(edgeLayer, nodeLayer);
  drawn = { nodes: [], edges: [] };
  for (const e of DATA.edges) {
    const a = index.get(e.source), b = index.get(e.target);
    if (a === undefined || b === undefined) continue;
    const line = svg("line", { class: "edge " + e.kind,
      "stroke-width": 1 + 4 * Math.log1p(e.weight) / Math.log1p(maxW) });
    edgeLayer.append(line);
    drawn.edges.push({ data: e, line, a, b });
  }
  DATA.nodes.forEach((node, i) => {
    const r = node.kind === "self" ? 14 : 6 + 20 * Math.sqrt(node.messages / maxM);
    const g = svg("g", { class: "node " + node.kind, tabindex: 0, role: "button" });
    const title = svg("title"); title.textContent = `${node.label}: ${node.messages} messages`;
    const label = svg("text", { x: r + 4, y: 4 }); label.textContent = node.label;
    g.append(title, svg("circle", { r }), label);
    g.addEventListener("click", () => select(node));
    g.addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") select(node); });
    nodeLayer.append(g);
    drawn.nodes.push({ data: node, g, i, r, label, long: 0 });
  });
  fade();
}

function place(pos) {
  for (const { line, a, b } of drawn.edges) {
    line.setAttribute("x1", pos[a].x); line.setAttribute("y1", pos[a].y);
    line.setAttribute("x2", pos[b].x); line.setAttribute("y2", pos[b].y);
  }
  for (const node of drawn.nodes) {
    const { x, y } = pos[node.i];
    node.g.setAttribute("transform", `translate(${x},${y})`);
    beside(node, x);
  }
}

// A name goes on the right, or on the left where the right has no room for it and the left has more.
function beside(node, x) {
  if (!node.long && node.label.getComputedTextLength) node.long = node.label.getComputedTextLength();
  const flip = x + node.r + 4 + node.long > shown.width && x > shown.width - x;
  node.label.setAttribute("x", flip ? -node.r - 4 : node.r + 4);
  node.label.setAttribute("text-anchor", flip ? "end" : "start");
}

// The full layout: on load, and once a resize has stopped.
function draw() {
  const { width, height } = frame();
  if (!laid || laid.width !== width || laid.height !== height) {
    laid = { pos: layout(DATA.nodes, DATA.edges, width, height), width, height };
  }
  shown = { width, height };
  place(laid.pos);
}

// While resizing: stretch the last layout to fit, keeping focus and an open panel.
function stretch(width, height) {
  const from = bounds(laid.width, laid.height), to = bounds(width, height);
  const sx = (to.right - to.left) / (from.right - from.left);
  const sy = (to.bottom - to.top) / (from.bottom - from.top);
  return laid.pos.map(p => ({ x: to.left + (p.x - from.left) * sx, y: to.top + (p.y - from.top) * sy }));
}

const SETTLE = 200;   // ms without a resize before the full layout runs again
let settling = null;

function resized() {
  const { width, height } = frame();
  if (width === shown.width && height === shown.height) return;
  shown = { width, height };
  place(stretch(width, height));
  clearTimeout(settling);
  settling = setTimeout(draw, SETTLE);
}

function fade() {
  const week = Number(slider.value);
  for (const { data, g } of drawn.nodes) {
    g.style.opacity = data.kind === "self" ? 1 : 0.1 + 0.9 * (data.activity[week] || 0);
    g.classList.toggle("selected", selected === data);
  }
  for (const { data, line } of drawn.edges) {
    line.style.opacity = 0.04 + 0.8 * (data.activity[week] || 0);
  }
  when.textContent = `the ${DATA.window} weeks to ${weekDate(week)}`;
  for (const mark of document.querySelectorAll(".series .now")) {
    mark.setAttribute("x1", week); mark.setAttribute("x2", week);
  }
}

// -- the panel -------------------------------------------------------------------

// The message explorer (explore.js), or null without `--messages`.
function explorer() {
  return window.EXPLORER && window.EXPLORER.available ? window.EXPLORER : null;
}

function series(weekly, changes) {
  const max = Math.max(1, ...weekly);
  const box = svg("svg", { class: "series", viewBox: `0 0 ${weekly.length} 10`, preserveAspectRatio: "none" });
  weekly.forEach((count, week) => {
    if (count) box.append(svg("rect", { x: week, y: 10 - 10 * count / max, width: 0.9, height: 10 * count / max }));
  });
  for (const c of changes) box.append(svg("line", { class: "change", x1: c.week, x2: c.week, y1: 0, y2: 10 }));
  box.append(svg("line", { class: "now", x1: slider.value, x2: slider.value, y1: 0, y2: 10 }));
  return box;
}

function sentence(s) {
  const li = el("li", {}, s.text);
  const previews = el("div");
  for (const c of s.cites) {
    const chip = el("button", { type: "button", class: "cite", "aria-expanded": "false",
      title: `${c.who}, ${c.day}` }, `[${c.n}]`);
    let shown = null;
    chip.addEventListener("click", () => {
      if (shown) { shown.remove(); shown = null; chip.setAttribute("aria-expanded", "false"); return; }
      shown = el("blockquote", { class: "message" });
      shown.append(el("span", { class: "meta" }, `[${c.n}] ${c.who} · ${c.day}`), document.createTextNode(c.text));
      if (explorer() && c.id !== undefined) {        // the message itself, among those around it
        const open = el("button", { type: "button", class: "open-in" }, "Read it in its conversation");
        open.addEventListener("click", () => explorer().openMessage(c.id));
        shown.append(el("br"), open);
      }
      previews.append(shown);
      chip.setAttribute("aria-expanded", "true");
    });
    li.append(chip);
  }
  if (s.flagged) {
    li.append(el("span", { class: "flag",
      title: "The automatic checker said its messages don't show this. The checker is below its bar (see docs/results.md), so treat this as a prompt to look, not a verdict." },
      "checker: not shown"));
  }
  li.append(previews);
  return li;
}

panel.hidden = true;                    // until someone is chosen, the graph has its room
panel.setAttribute("aria-label", "Details");

// Puts the panel away, and the keyboard back on whoever it was about.
function closePanel() {
  const was = drawn.nodes.find(n => n.data === selected);
  selected = null;
  panel.hidden = true;
  fade();
  if (was) was.g.focus();
}

panel.addEventListener("keydown", ev => {
  if (ev.key === "Escape" && selected) { ev.stopPropagation(); closePanel(); }
});

function select(node) {
  selected = node;
  const head = el("div", { class: "panel-head" });
  const close = el("button", { type: "button", class: "close" }, "Close");
  close.addEventListener("click", closePanel);
  head.append(el("h2", {}, node.label), close);
  panel.replaceChildren(head);
  panel.hidden = false;
  panel.scrollTop = 0;
  if (node.kind === "self") {
    panel.append(el("p", { class: "note" }, "Everyone else on the graph is placed by how much you two talked."));
  } else if (node.kind === "place") {
    panel.append(el("p", { class: "note" }, `Mentioned in ${node.messages} message(s). Below: the weeks it came up.`),
                 series(node.direct, []));
  } else {
    panel.append(el("p", { class: "note" }, `${node.messages} messages`));
    if (explorer() && node.person !== undefined) {
      const open = el("button", { type: "button", class: "open-in" }, "Read your messages");
      open.addEventListener("click", () => explorer().openPerson(node.person));
      panel.append(open);
    }
    for (const [chat, weekly] of [["direct", node.direct], ["group", node.group]]) {
      if (!weekly.some(Boolean)) continue;
      const shape = node.shapes[chat];
      panel.append(el("h3", {}, chat === "direct" ? "one-on-one" : "in group chats"));
      if (shape) panel.append(el("span", { class: "shape" }, shape.shape), el("span", { class: "why" }, shape.why));
      panel.append(series(weekly, node.changes.filter(c => c.chat === chat)));
      const told = node.narration[chat];
      if (told && told.length) {
        const list = el("ol", { class: "sentences" });
        for (const s of told) list.append(sentence(s));
        panel.append(list);
      } else {
        panel.append(el("p", { class: "note" }, "Not narrated: run `conscience narrate`."));
      }
    }
  }
  fade();
}

// -- the timeline ------------------------------------------------------------------

function sparkline() {
  const spark = document.getElementById("spark");
  const totals = new Array(DATA.weeks).fill(0);
  for (const node of DATA.nodes) {
    (node.kind === "person" ? node.direct : []).forEach((c, w) => { totals[w] += c; });
  }
  const max = Math.max(1, ...totals);
  spark.setAttribute("viewBox", `0 0 ${DATA.weeks} 10`);
  spark.setAttribute("preserveAspectRatio", "none");
  totals.forEach((count, week) => {
    if (count) spark.append(svg("rect", { x: week, y: 10 - 10 * count / max, width: 0.9, height: 10 * count / max }));
  });
}

// No messages yet: say what to run.
function empty() {
  panel.hidden = false;
  panel.replaceChildren(el("h2", {}, "Nothing to show yet"),
    el("p", { class: "note" }, "There are no messages in memory.db yet. Run `conscience ingest`, "
      + "then `conscience resolve` and `conscience graph`, and write this page again with `conscience visual`."));
  graph.setAttribute("aria-label", "Nothing to show yet: there are no messages");
  when.textContent = "no weeks yet";
  slider.disabled = true;
  play.disabled = true;
}

let timer = null;

function pause() {
  clearInterval(timer);
  timer = null;
  play.textContent = "▶";
}

// Still looking at the graph: not in Messages, on the globe, or on the way back to it (flight.js).
function onGraph() {
  return !document.getElementById("graph-view").hidden && document.body.dataset.view !== "home"
    && document.documentElement.dataset.flight !== "back";
}

play.addEventListener("click", () => {
  if (timer) { pause(); return; }
  if (Number(slider.value) >= DATA.weeks - 1) slider.value = 0;
  play.textContent = "❚❚";
  timer = setInterval(() => {
    // Asked each time, before the week moves, so every way of leaving keeps the place.
    if (!onGraph() || Number(slider.value) >= DATA.weeks - 1) { pause(); return; }
    slider.value = Number(slider.value) + 1;
    fade();
  }, 90);
});

if (DATA.weeks > 0) {
  slider.max = DATA.weeks - 1;
  slider.value = DATA.weeks - 1;
  slider.addEventListener("input", fade);
  sparkline();
  build();
  draw();
  new ResizeObserver(resized).observe(graph);      // a side column opening counts, not only the window

  // A link can open a view: #week=40&node=5 (&cites=open), #messages, #person=3 or #message=812.
  const asked = new URLSearchParams(location.hash.slice(1));
  if (asked.has("week")) { slider.value = Number(asked.get("week")); fade(); }
  const chosen = DATA.nodes.find(n => String(n.id) === asked.get("node"));
  if (chosen) {
    select(chosen);
    if (asked.get("cites") === "open") for (const chip of panel.querySelectorAll("button.cite")) chip.click();
  }
  if (explorer() && asked.has("person")) explorer().openPerson(Number(asked.get("person")));
  else if (explorer() && asked.has("message")) explorer().openMessage(Number(asked.get("message")));
  else if (asked.has("messages") && window.EXPLORER) { window.EXPLORER.show(); if (explorer()) explorer().redraw(); }
} else {
  empty();
}
document.body.dataset.ready = "1";   // for the headless check: the page ran
