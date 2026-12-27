// M8: the right panel's width: dragged, moved with the arrow keys, and remembered where the browser
// allows. It never leaves the graph too narrow to use. The graph refits by itself (app.js).
"use strict";

(() => {
  const view = document.getElementById("graph-view"), side = document.getElementById("panel");
  const dock = document.getElementById("dock");
  if (!window.ResizeObserver) return;           // it keeps its usual width
  const MIN = 280;
  const MAX = 720;
  const USUAL = 400;
  const GRAPH = 320;                  // px always left for the graph
  const STEP = 24;
  const KEY = "conscience.panel.width";

  // A page opened from disk may be refused storage: the width then lasts until it is closed.
  function remembered() {
    try { return Number(window.localStorage.getItem(KEY)) || USUAL; } catch { return USUAL; }
  }
  function remember() {
    try { window.localStorage.setItem(KEY, String(wanted)); } catch { /* not allowed */ }
  }

  const edge = el("div", { id: "panel-edge", role: "separator", tabindex: 0, "aria-orientation": "vertical",
    "aria-controls": "panel", "aria-label": "Width of the details panel", title: "Drag to resize. Double-click to reset." });
  side.before(edge);

  const within = (width, most) => Math.max(MIN, Math.min(most, width));
  let wanted = within(remembered(), MAX);      // what was asked for; `fit` shows as much as there is room for

  function most() {
    // In a narrow window the globe's frame lies over the graph, and takes no room from it.
    const over = dock && ["absolute", "fixed"].includes(getComputedStyle(dock).position);
    const taken = dock && !over ? dock.offsetWidth : 0;
    return Math.max(MIN, Math.min(MAX, view.clientWidth - taken - GRAPH));
  }

  function fit() {
    edge.hidden = side.hidden;
    if (side.hidden || !view.clientWidth) return;
    const limit = most(), width = Math.round(within(wanted, limit));
    side.style.setProperty("--panel-width", `${width}px`);
    edge.setAttribute("aria-valuemin", MIN);
    edge.setAttribute("aria-valuemax", Math.round(limit));
    edge.setAttribute("aria-valuenow", width);
  }

  function ask(width) {
    wanted = within(width, most());
    fit();
  }

  let from = null;                    // the drag: where it began, and how wide the panel was
  edge.addEventListener("pointerdown", ev => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    edge.focus();
    edge.setPointerCapture(ev.pointerId);
    from = { x: ev.clientX, width: side.offsetWidth };
    edge.classList.add("dragging");
  });
  edge.addEventListener("pointermove", ev => { if (from) ask(from.width + from.x - ev.clientX); });
  function drop() {
    if (!from) return;
    from = null;
    edge.classList.remove("dragging");
    remember();
  }
  edge.addEventListener("pointerup", drop);
  edge.addEventListener("lostpointercapture", drop);
  edge.addEventListener("dblclick", () => { wanted = USUAL; fit(); remember(); });
  edge.addEventListener("keydown", ev => {
    const now = side.offsetWidth;
    const to = { ArrowLeft: now + STEP, ArrowRight: now - STEP, Home: MIN, End: most() }[ev.key];
    if (to === undefined) return;
    ev.preventDefault();
    ask(to);
    remember();
  });

  // The window, the globe's frame and the panel opening all change what there is room for.
  const watch = new ResizeObserver(fit);
  watch.observe(view);
  if (dock) watch.observe(dock);
  new MutationObserver(fit).observe(side, { attributes: true, attributeFilter: ["hidden"] });
  fit();
})();
