// Runs the page's app.js in Node against a small stand-in for the DOM, so the
// tests can hold what it does without a browser. Nothing here is fetched.
//
//   node page_harness.js <app.js> <data.json> <check.js>
//   node page_harness.js --page <folder> <check.js>
//
// The second form runs a page `conscience visual` wrote, its scripts in the
// order index.html names them; a <script> the page adds later (a chunk of
// messages) is read from the same folder, as a browser opening it from disk
// would. check.js is the body of an async function given `page` (below); what
// it returns is printed as JSON. Only the parts of the DOM the page uses are here.
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

class Node_ {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.parent = null; this.attrs = {};
    this.style = {}; this.dataset = {}; this.listeners = {}; this._text = "";
    this.disabled = false; this.value = ""; this.max = ""; this.hidden = false;
    this.scrollTop = 0; this.scrollHeight = 0;
    const classes = new Set();
    this.classList = {
      toggle: (c, on) => { (on === undefined ? !classes.has(c) : on) ? classes.add(c) : classes.delete(c); },
      contains: c => classes.has(c) || (this.attrs.class || "").split(" ").includes(c),
      add: c => classes.add(c),
    };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  append(...kids) {
    for (const kid of kids) { if (kid.parent) kid.remove(); kid.parent = this; this.children.push(kid); }
  }
  prepend(...kids) {
    const rest = this.children; this.children = []; this.append(...kids); this.children.push(...rest);
  }
  replaceChildren(...kids) { for (const kid of this.children) kid.parent = null; this.children = []; this.append(...kids); }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter(k => k !== this);
    this.parent = null;
  }
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this._text + this.children.map(k => k.textContent).join(""); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, extra = {}) {
    for (const fn of this.listeners[type] || []) fn({ type, target: this, ...extra });
  }
  focus() { page.document.activeElement = this; }
  *walk() { for (const kid of this.children) { yield kid; yield* kid.walk(); } }
  querySelectorAll(selector) {
    const [tag, cls] = selector.split(".");
    return [...this.walk()].filter(k => (!tag || k.tagName === tag) && (!cls || k.classList.contains(cls)));
  }
  getBoundingClientRect() { return { width: this.width || 0, height: this.height || 0 }; }
}

const folderMode = process.argv[2] === "--page";
const [appPath, dataPath, checkPath] = folderMode ? [null, null, process.argv[4]] : process.argv.slice(2);
const folder = folderMode ? process.argv[3] : null;
const ids = {};
for (const [id, tag] of [["graph", "svg"], ["week", "input"], ["when", "output"], ["panel", "aside"],
                         ["play", "button"], ["spark", "svg"],
                         // the message explorer (explore.js)
                         ["explorer", "section"], ["graph-view", "main"], ["timeline", "footer"],
                         ["legend", "p"], ["to-graph", "button"], ["to-messages", "button"],
                         ["ex-person", "input"], ["ex-people", "ul"], ["ex-kind", "select"],
                         ["ex-convos", "ul"], ["ex-text", "input"], ["ex-from", "input"],
                         ["ex-to", "input"], ["ex-who", "select"], ["ex-clear", "button"],
                         ["ex-status", "p"], ["ex-messages", "ol"], ["ex-pages", "nav"]]) {
  ids[id] = new Node_(tag); ids[id].id = id;
}
ids.graph.width = 900; ids.graph.height = 600;
const body = new Node_("body");
body.append(...Object.values(ids));

// A <script> added to the head: read from the page's folder once the test
// lets time pass (page.settle), then its load or error event, as in a browser.
const head = new Node_("head");
const added = [];
head.append = (...kids) => { for (const kid of kids) { kid.parent = head; added.push(kid); } };

let clock = 0, nextTimer = 1;
const timers = new Map();
const later = (fn, ms, every) => { const id = nextTimer++; timers.set(id, { fn, at: clock + ms, every }); return id; };
const cancel = id => timers.delete(id);
const windowListeners = {};

const document = {
  body, head, activeElement: body,
  createElement: tag => new Node_(tag),
  createElementNS: (_, tag) => new Node_(tag),
  createTextNode: text => { const t = new Node_("#text"); t._text = String(text); return t; },
  getElementById: id => ids[id] || null,
  querySelectorAll: selector => {
    const [outer, inner] = selector.split(" ");
    return body.querySelectorAll(outer).flatMap(o => o.querySelectorAll(inner));
  },
};

const page = {
  document, ids, errors: [],
  window: {
    addEventListener: (type, fn) => { (windowListeners[type] ||= []).push(fn); },
  },
  // Move the clock on, running every timer that comes due.
  advance(ms) {
    const end = clock + ms;
    for (;;) {
      const due = [...timers.entries()].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      const [id, t] = due;
      clock = t.at;
      if (t.every) t.at += t.every; else timers.delete(id);
      t.fn();
    }
    clock = end;
  },
  resize(width, height) {
    ids.graph.width = width; ids.graph.height = height;
    for (const fn of windowListeners.resize || []) fn({ type: "resize" });
  },
  // Count the layouts run from here on, without changing what they compute.
  countLayouts() {
    const real = context.layout, counter = { calls: 0 };
    context.layout = (...args) => { counter.calls += 1; return real(...args); };
    return counter;
  },
  // Let the page's waiting finish: chunks it asked for are read, timers run
  // (a typing pause, say), and promises resolve, until nothing is left.
  scriptsRead: [],
  async settle() {
    for (let idle = 0; idle < 3;) {
      await new Promise(resolve => setImmediate(resolve));
      if (added.length) {
        const script = added.shift();
        const file = path.join(folder || "", String(script.src));
        if (folder && fs.existsSync(file)) {
          vm.runInContext(fs.readFileSync(file, "utf8"), context, { filename: script.src });
          page.scriptsRead.push(script.src);
          script.dispatch("load");
        } else {
          script.dispatch("error");
        }
        idle = 0;
      } else if (timers.size) {
        page.advance(1000); idle = 0;
      } else {
        idle += 1;
      }
    }
  },
  nodes: () => ids.graph.querySelectorAll("g.node"),
  lines: () => ids.graph.querySelectorAll("line.edge"),
  // Where each drawn node sits, from its transform.
  placed: () => page.nodes().map(g => {
    const m = /translate\(([^,]+),([^)]+)\)/.exec(g.getAttribute("transform"));
    return { x: Number(m[1]), y: Number(m[2]) };
  }),
};

const context = vm.createContext({
  window: Object.assign(page.window, folderMode ? {} : { CONSCIENCE: JSON.parse(fs.readFileSync(dataPath, "utf8")) }),
  document, location: { hash: process.env.PAGE_HASH || "" },
  setTimeout: (fn, ms) => later(fn, ms || 0), clearTimeout: cancel,
  setInterval: (fn, ms) => later(fn, ms, ms), clearInterval: cancel,
  requestAnimationFrame: fn => later(() => fn(clock), 16), cancelAnimationFrame: cancel,
  URLSearchParams, Map, Set, Math, Date, Number, String, Object, Array, JSON, console,
});
page.context = context;

// The page's scripts: in a browser they share one global scope, as they do here.
const scripts = folderMode
  ? [...fs.readFileSync(path.join(folder, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)]
      .map(m => path.join(folder, m[1]))
  : [appPath];
for (const file of scripts) {
  try {
    vm.runInContext(fs.readFileSync(file, "utf8"), context, { filename: path.basename(file) });
  } catch (err) {
    page.errors.push(String(err && err.stack || err));
  }
}
const check = new (Object.getPrototypeOf(async function () {}).constructor)("page", fs.readFileSync(checkPath, "utf8"));
check(page).then(out => process.stdout.write(JSON.stringify(out)),
                 err => { process.stderr.write(String(err && err.stack || err)); process.exit(1); });
