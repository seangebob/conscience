// M8: the page's two views, "home" (the globe) and "graph" (the graph, timeline and messages).
// Both fill the window over the same stars, and one shows at a time. The switch is at once.
"use strict";

(() => {
  const NAMES = { home: "home", graph: "app" };      // each view's element
  const body = document.body;
  let view = location.hash.length > 1 ? "graph" : "home";    // a link to someone opens on them
  body.dataset.view = view;

  function go(to) {
    if (!(to in NAMES)) throw new Error(`no such view: ${to}`);
    if (to === "graph" && window.EXPLORER) window.EXPLORER.showGraph();   // Messages may be open
    if (to === view) return false;
    const from = view, target = document.getElementById(NAMES[to]);
    view = to;
    body.dataset.view = to;
    if (target) target.focus({ preventScroll: true });      // the keyboard follows
    window.dispatchEvent(new CustomEvent("viewchange", { detail: { view: to, from } }));
    return true;
  }

  window.CONSCIENCE_VIEW = { go, current: () => view };
  const back = document.getElementById("to-home");
  if (back) back.addEventListener("click", () => go("home"));
})();
