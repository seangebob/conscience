// The message explorer: every conversation, searched and read a page at a time.
// Plain DOM, no library. Every piece of text from the data goes in through
// textContent, never as HTML, exactly as in app.js.
//
// The messages are written only with `conscience visual --messages`, as
// messages-NNNN.js beside this file, a chunk each. A chunk is read when a
// conversation or a search first needs it, by adding a <script> for it: a page
// opened from disk may not fetch, and the policy forbids it anyway. At most
// PAGE messages are ever drawn, however many match.
//
// The filters follow conscience/messages.py, which scripts/messages.py uses:
// a person's messages are person_messages' (a direct chat both ways, what they
// wrote in groups), days are whole local days with the last included, text is
// matched by casefold, and a filter never returns a message without text.
"use strict";

window.EXPLORER = (() => {
  const INDEX = window.CONSCIENCE_MESSAGES || null;
  const PAGE = 100;                    // messages drawn at once
  const LIST = 100;                    // conversations listed before "show more"
  const PEOPLE = 12;                   // people listed for a search
  const ID = 0, TS = 1, ME = 2, SENDER = 3, TEXT = 4, WITH = 5, ATTACH = 6;
  const $ = id => document.getElementById(id);

  function el(tag, attrs = {}, text) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  const ui = {
    section: $("explorer"), graph: $("graph-view"), timeline: $("timeline"), legend: $("legend"),
    toGraph: $("to-graph"), toMessages: $("to-messages"),
    find: $("ex-person"), people: $("ex-people"), kind: $("ex-kind"), convos: $("ex-convos"),
    text: $("ex-text"), from: $("ex-from"), to: $("ex-to"), who: $("ex-who"), clear: $("ex-clear"),
    status: $("ex-status"), messages: $("ex-messages"), pages: $("ex-pages"),
  };

  // -- the data ------------------------------------------------------------------

  // casefold, as Python has it: lowercase, then the few characters where the
  // two differ (messages.py's fold_table, written into the index).
  const FOLD = INDEX ? INDEX.fold : {};
  const FOLD_RE = new RegExp("[" + Object.keys(FOLD).map(c => "\\u{" + c.codePointAt(0).toString(16) + "}")
    .join("") + "]", "gu");
  function fold(s) {
    const low = s.toLowerCase();
    return Object.keys(FOLD).length ? low.replace(FOLD_RE, c => FOLD[c]) : low;
  }
  function squash(s) { return fold(s.split(/\s+/).filter(Boolean).join(" ")); }   // as find_person

  const C = INDEX ? INDEX.chunk : 1;
  const chunks = [], folded = [], loading = new Map();
  const people = new Map((INDEX ? INDEX.people : []).map(([id, name, kind, self, keys]) =>
    [id, { id, name, kind, self, keys, find: [squash(name || ""), ...keys.map(fold)] }]));
  const convos = INDEX ? INDEX.conversations : [];

  // Which export this page is. Writing the page again replaces the chunks
  // under an open page, and its index no longer describes them: a chunk of
  // another generation is never read, and the page asks to be reloaded.
  const GENERATION = INDEX ? INDEX.generation : null;
  const STALE = "This page was written again since it was opened, so its messages have changed."
    + " Reload the page to read them.";
  let stale = Boolean(INDEX && window.CONSCIENCE && window.CONSCIENCE.generation !== GENERATION);
  window.CONSCIENCE_CHUNK = (n, generation, rows) => {
    if (generation === GENERATION && !stale) chunks[n] = rows;
    else stale = true;
  };

  function row(off) { return chunks[Math.floor(off / C)][off % C]; }
  function foldedText(off) {
    const n = Math.floor(off / C), i = off % C;
    const cache = folded[n] || (folded[n] = []);
    if (cache[i] === undefined) cache[i] = fold(chunks[n][i][TEXT]);
    return cache[i];
  }

  function load(n) {
    if (stale) return Promise.reject(new Error(STALE));
    if (chunks[n]) return Promise.resolve();
    if (!loading.has(n)) {
      const name = "messages-" + String(n).padStart(4, "0") + ".js";
      loading.set(n, new Promise((resolve, reject) => {
        const script = el("script");
        const fail = error => { loading.delete(n); reject(error); };
        script.addEventListener("load", () => chunks[n] ? resolve()
          : fail(new Error(stale ? STALE : name + " held no messages")));
        // A chunk gone (written again with fewer, or without --messages) is stale too.
        script.addEventListener("error", () => fail(new Error(STALE)));
        script.src = name;
        document.head.append(script);
      }));
    }
    return loading.get(n);
  }

  // Every chunk holding offsets lo to hi (excluded), one after another.
  async function loadSpan(lo, hi, progress) {
    const first = Math.floor(lo / C), last = Math.floor((hi - 1) / C);
    for (let n = first; n <= last && hi > lo; n++) {
      if (progress) progress(n - first, last - first + 1);
      await load(n);
    }
  }

  function convoAt(off) {               // conversations are laid out in order of start
    let lo = 0, hi = convos.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (convos[mid].start <= off) lo = mid; else hi = mid - 1;
    }
    return convos[lo];
  }

  // -- names -----------------------------------------------------------------------

  function personName(id) {
    const p = people.get(id);
    if (!p) return "someone";
    if (p.self) return "You";
    return p.name || (p.keys[0] || "").replace(/^[a-z]+:/, "") || "someone unnamed";
  }

  function sender(r) {
    if (r[ME]) return "You";
    const s = r[SENDER];
    return typeof s === "number" ? personName(s) : s + " (matched to no one)";
  }

  function title(c) {
    if (c.key === "norecipient") return "Sent, with no recipient recorded";
    if (c.key === "nogroup") return "Group messages without a chat";
    if (c.name) return c.name;
    const names = c.people.map(personName).concat(c.handles);
    return names.join(", ") || (c.kind === "group" ? "An unnamed group" : "Someone unknown");
  }

  function pad(n) { return String(n).padStart(2, "0"); }
  function stamp(ts) {                  // local time, as scripts/messages.py prints it
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  function count(n, one, many = one + "s") { return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`; }

  // -- what is asked ---------------------------------------------------------------

  const state = { person: null, convo: null, focus: null, at: null, list: LIST };
  let run = 0;                          // the latest render; an older one stops when it sees it is stale

  function day(value, after) {          // local midnight, as datetime.strptime(...).timestamp()
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
    return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + after).getTime() / 1000 : null;
  }

  function filters() {
    return { grep: ui.text.value ? fold(ui.text.value) : "", lo: day(ui.from.value, 0),
             hi: day(ui.to.value, 1), who: ui.who.value || "both" };
  }
  function filtering(f) { return Boolean(f.grep) || f.lo !== null || f.hi !== null || f.who !== "both"; }

  function keep(off, f, person) {
    const r = row(off);
    if (r[TEXT] === null) return false;
    if (f.lo !== null && r[TS] < f.lo) return false;
    if (f.hi !== null && r[TS] >= f.hi) return false;
    if (f.who === "me" ? !r[ME] : f.who === "them" && r[ME]) return false;
    if (person !== null && r[WITH] !== person) return false;
    return !f.grep || foldedText(off).includes(f.grep);
  }

  function shownConvos() {
    const kind = ui.kind.value || "all";
    return convos.filter(c => (kind === "all" || c.kind === kind)
      && (state.person === null || c.people.includes(state.person)));
  }

  // The messages a view holds: a conversation as it is, or what matches.
  // Returns { size, at(i) → offset } over messages in time order.
  async function gather(token, progress) {
    const f = filters();
    if (state.convo) {
      const c = state.convo;
      if (!filtering(f)) return { size: c.count, at: i => c.start + i };
      await loadSpan(c.start, c.start + c.count, progress);
      if (token !== run) return null;
      const hits = [];
      for (let off = c.start; off < c.start + c.count; off++) if (keep(off, f, null)) hits.push(off);
      return { size: hits.length, at: i => hits[i] };
    }
    if (state.person === null && !filtering(f)) return null;
    const hits = [], within = shownConvos();
    let done = 0;
    const total = within.reduce((n, c) => n + c.count, 0);
    for (const c of within) {
      await loadSpan(c.start, c.start + c.count, () => progress(done, total));
      if (token !== run) return null;
      for (let off = c.start; off < c.start + c.count; off++) if (keep(off, f, state.person)) hits.push(off);
      done += c.count;
    }
    // Time order across conversations, as messages.py's ORDER BY ts_unix, id.
    hits.sort((a, b) => (row(a)[TS] - row(b)[TS]) || (row(a)[ID] - row(b)[ID]));
    return { size: hits.length, at: i => hits[i] };
  }

  // -- drawing ---------------------------------------------------------------------

  function drawPeople() {
    const wanted = ui.find.value.trim() ? fold(ui.find.value.trim()) : "";
    const found = [];
    if (wanted) {
      for (const p of people.values()) {
        if (!p.self && p.find.some(s => s.includes(wanted))) found.push(p);
      }
    }
    const list = found.slice(0, PEOPLE).map(p => {
      const button = el("button", { type: "button", class: "person" }, personName(p.id));
      if (p.keys.length) button.append(el("span", { class: "handle" }, p.keys[0].replace(/^[a-z]+:/, "")));
      button.addEventListener("click", () => openPerson(p.id));
      return wrap(button);
    });
    ui.people.replaceChildren(...list);
    if (state.person !== null) {                  // who the list and the search are narrowed to
      const chosen = el("button", { type: "button", class: "chosen", "aria-label": "Show everyone again" },
                        `Only ${personName(state.person)} ✕`);
      chosen.addEventListener("click", () => {
        Object.assign(state, { person: null, at: null, list: LIST });
        redraw();
      });
      ui.people.prepend(wrap(chosen));
    }
    if (wanted && !found.length) ui.people.append(el("li", { class: "note" }, "No one matches."));
    if (found.length > PEOPLE) {
      ui.people.append(el("li", { class: "note" }, `${found.length - PEOPLE} more: type more of a name, number or email.`));
    }
  }

  function wrap(child) { const li = el("li"); li.append(child); return li; }

  function drawConvos() {
    const shown = shownConvos();
    ui.convos.replaceChildren();
    for (const c of shown.slice(0, state.list)) {
      const button = el("button", { type: "button", class: "convo" + (c === state.convo ? " open" : "") });
      button.append(el("span", { class: "name" }, title(c)),
        el("span", { class: "about" }, [c.kind === "group" ? "group" : "one-on-one", c.via, c.transport, count(c.count, "message"),
          stamp(c.last).slice(0, 10), c.key === "direct" ? "not linked to a chat" : ""].filter(Boolean).join(" · ")));
      button.addEventListener("click", () => openConvo(c));
      ui.convos.append(wrap(button));
    }
    if (shown.length > state.list) {
      const more = el("button", { type: "button", class: "more" }, `Show ${Math.min(LIST, shown.length - state.list)} more of ${shown.length - state.list}`);
      more.addEventListener("click", () => { state.list += LIST; drawConvos(); });
      ui.convos.append(wrap(more));
    }
    if (!shown.length) ui.convos.append(el("li", { class: "note" }, "No conversations."));
  }

  function message(off, inResults) {
    const r = row(off);
    const li = el("li", { class: "msg" + (r[ME] ? " me" : "") + (r[ID] === state.focus ? " focus" : ""), "data-id": r[ID] });
    const meta = el("div", { class: "meta" }, `${sender(r)} · ${stamp(r[TS])}`);
    if (inResults) {
      const c = convoAt(off);
      const open = el("button", { type: "button", class: "goto" }, title(c));
      open.addEventListener("click", () => openMessage(r[ID], off));
      meta.append(document.createTextNode(" · "), open);
    }
    li.append(meta);
    if (r[TEXT] === null) li.append(el("div", { class: "text none" }, r[ATTACH] ? "an attachment, no text" : "no text"));
    else li.append(el("div", { class: "text" }, r[TEXT]));
    return li;
  }

  function nav(view, draw) {
    const buttons = [["Oldest", 0], ["Older", state.at - PAGE], ["Newer", state.at + PAGE],
                     ["Newest", view.size - PAGE]].map(([label, to]) => {
      const button = el("button", { type: "button" }, label);
      const target = Math.max(0, Math.min(to, view.size - PAGE));
      button.disabled = target === state.at;
      button.addEventListener("click", () => { state.at = target; state.focus = null; draw(); });
      return button;
    });
    ui.pages.replaceChildren(...buttons, el("span", { class: "where" },
      `${(state.at + 1).toLocaleString("en-US")}–${Math.min(state.at + PAGE, view.size).toLocaleString("en-US")} of ${count(view.size, "message")}`));
  }

  async function drawMessages() {
    const token = ++run;
    const f = filters();
    ui.messages.replaceChildren();
    ui.pages.replaceChildren();
    if (stale) { ui.status.textContent = STALE; return; }
    if (!state.convo && state.person === null && !filtering(f)) {
      ui.status.textContent = "Pick a conversation, find a person, or search every message above.";
      return;
    }
    ui.status.textContent = "Reading…";
    let view;
    try {
      view = await gather(token, (done, total) => {
        if (token === run) ui.status.textContent = `Searching… ${Math.round(100 * done / Math.max(total, 1))}%`;
      });
    } catch (error) {
      if (token === run) ui.status.textContent = error.message;
      return;
    }
    if (token !== run || !view) return;
    if (state.at === null || state.at > Math.max(0, view.size - PAGE)) state.at = Math.max(0, view.size - PAGE);
    const draw = async () => {
      const mine = ++run;
      const offsets = [];
      for (let i = state.at; i < Math.min(state.at + PAGE, view.size); i++) offsets.push(view.at(i));
      try {
        if (offsets.length) await loadSpan(Math.min(...offsets), Math.max(...offsets) + 1);
      } catch (error) {
        if (mine === run) { ui.messages.replaceChildren(); ui.pages.replaceChildren(); ui.status.textContent = error.message; }
        return;
      }
      if (mine !== run) return;
      ui.messages.replaceChildren(...offsets.map(off => message(off, !state.convo)));
      nav(view, draw);
      const where = state.convo ? title(state.convo) : state.person !== null ? personName(state.person) + "'s messages" : "Every conversation";
      ui.status.textContent = view.size ? `${where}: ${filtering(f) ? count(view.size, "match", "matches") : count(view.size, "message")}`
        + (filtering(f) ? ", messages with text only" : "") : `${where}: nothing matches.`;
      if (state.convo) {                  // back to every conversation, the filters kept
        const close = el("button", { type: "button", class: "close" }, "Search every conversation");
        close.addEventListener("click", () => { Object.assign(state, { convo: null, focus: null, at: null }); redraw(); });
        ui.status.append(document.createTextNode(" "), close);
      }
      const focused = ui.messages.querySelectorAll("li.focus")[0];
      if (focused && focused.scrollIntoView) focused.scrollIntoView({ block: "center" });
      else ui.messages.scrollTop = state.at + PAGE >= view.size ? ui.messages.scrollHeight || 0 : 0;
    };
    await draw();
  }

  function redraw() { drawPeople(); drawConvos(); return drawMessages(); }

  // -- what the page can ask of it -------------------------------------------------

  function show() {
    ui.section.hidden = false; ui.graph.hidden = true; ui.timeline.hidden = true; ui.legend.hidden = true;
    ui.toMessages.setAttribute("aria-pressed", "true"); ui.toGraph.setAttribute("aria-pressed", "false");
    if (stale) {
      ui.status.textContent = STALE;
    } else if (!INDEX) {
      ui.status.textContent = "The messages are not in this page. Write it with `conscience visual --messages`"
        + " to search and read every message here; that puts your whole history in this folder.";
    }
  }

  function showGraph() {
    ui.section.hidden = true; ui.graph.hidden = false; ui.timeline.hidden = false; ui.legend.hidden = false;
    ui.toMessages.setAttribute("aria-pressed", "false"); ui.toGraph.setAttribute("aria-pressed", "true");
    if (window.dispatchEvent && typeof Event === "function") window.dispatchEvent(new Event("resize"));
  }

  function openPerson(id) {
    show();
    if (!INDEX) return Promise.resolve();
    Object.assign(state, { person: id, convo: null, focus: null, at: null, list: LIST });
    ui.find.value = "";
    return redraw();
  }

  function openConvo(c) {
    Object.assign(state, { convo: c, focus: null, at: null });
    return redraw();
  }

  // A message in its conversation, the filters cleared, with what came before
  // and after it on the page. `off` is its place, when the caller knows it.
  function openMessage(id, off) {
    show();
    if (!INDEX || stale) return Promise.resolve(false);
    if (off === undefined) off = INDEX.cited[String(id)];
    if (off === undefined) return Promise.resolve(false);
    const c = convoAt(off);
    ui.text.value = ""; ui.from.value = ""; ui.to.value = ""; ui.who.value = "both";
    Object.assign(state, { convo: c, focus: id, at: Math.max(0, Math.min(off - c.start - PAGE / 2, c.count - PAGE)) });
    return redraw().then(() => true);
  }

  if (ui.section) {
    ui.toGraph.addEventListener("click", showGraph);
    ui.toMessages.addEventListener("click", () => { show(); if (INDEX) redraw(); });
    let typing = null;
    const later = fn => () => { clearTimeout(typing); typing = setTimeout(fn, 250); };
    ui.find.addEventListener("input", later(drawPeople));
    ui.text.addEventListener("input", later(() => { state.at = null; drawMessages(); }));
    for (const input of [ui.from, ui.to, ui.who]) {
      input.addEventListener("change", () => { state.at = null; drawMessages(); });
    }
    ui.kind.addEventListener("change", () => { state.list = LIST; drawConvos(); if (!state.convo) drawMessages(); });
    ui.clear.addEventListener("click", () => {
      ui.text.value = ""; ui.from.value = ""; ui.to.value = ""; ui.who.value = "both"; ui.find.value = "";
      Object.assign(state, { person: null, convo: null, focus: null, at: null, list: LIST });
      redraw();
    });
    if (!INDEX) ui.toMessages.title = "Write the page with `conscience visual --messages` to read every message here";
  }

  return { available: Boolean(INDEX), stale: () => stale, show, showGraph, openPerson, openConvo, openMessage, redraw,
           fold, convos, state, PAGE };
})();
