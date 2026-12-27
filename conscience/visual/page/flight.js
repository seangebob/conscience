// M8: the flight from the globe to the graph. The words fade, the globe spins up and sinks, the stars
// rush past, and the graph fades in over them. It only poses the globe and switches the view.
"use strict";

(() => {
  const button = document.getElementById("open-graph"), home = document.getElementById("home");
  const globe = window.CONSCIENCE_GLOBE, view = window.CONSCIENCE_VIEW, root = document.documentElement;
  if (!button || !globe || !view) return;
  const SWITCH = 1900;         // milliseconds until the graph starts to appear: the globe has gone
  const LAND = 2500;           // until it is over; the difference is the graph's fade, in flight.css
  const SETTLE = 400;          // a click sooner than this is the end of a double click, not a skip
  const FASTEST = 150;         // times the globe's usual speed
  const DEEP = 8;              // how far into the stars: here they look as they do at rest (LOOP in globe.js)
  const SINK = 0.5;            // how far the globe drops, in window heights
  const less = window.matchMedia("(prefers-reduced-motion: reduce)");
  let began = null;            // when this flight started; null when there is none
  let switched = false;        // whether this flight has reached the graph

  // 0 before `from`, 1 after `to`, and gently between.
  function ease(now, from, to) {
    const part = Math.min(1, Math.max(0, (now - from) / (to - from)));
    return part * part * (3 - 2 * part);
  }

  function arrive() {
    switched = true;           // first: the switch is announced at once, and this one is ours
    view.go("graph");
  }

  function frame() {
    if (began === null) return;
    const now = performance.now() - began;
    if (now >= LAND) { land(); return; }
    globe.pose({ spin: 1 + (FASTEST - 1) * ease(now, 0, 1500), zoom: DEEP ** ease(now, 100, LAND),
      drop: SINK * ease(now, 500, SWITCH), fade: ease(now, 900, SWITCH) });
    if (now >= SWITCH && !switched) arrive();
    window.requestAnimationFrame(frame);
  }

  function fly() {
    if (began !== null) return;
    if (less.matches) { view.go("graph"); return; }
    began = performance.now();
    switched = false;
    home.inert = true;         // nothing on the way out can be pressed, by mouse or keyboard
    root.classList.add("flying");
    window.requestAnimationFrame(frame);
  }

  // The end, however it was reached: the globe is left at rest for whoever shows it next.
  function land() {
    if (began === null) return;
    began = null;
    if (!switched) arrive();
    globe.pose();
    home.inert = false;
    root.classList.remove("flying");
  }

  button.addEventListener("click", fly);
  // The click goes on to what it was aimed at, so a person can be chosen while the graph fades in.
  window.addEventListener("click", () => { if (began !== null && performance.now() - began > SETTLE) land(); }, true);
  window.addEventListener("keydown", event => { if (event.key === "Escape") land(); }, true);
  less.addEventListener("change", () => { if (less.matches) land(); });
  // Something else changed the view: stay where it went.
  window.addEventListener("viewchange", () => { if (began !== null && !switched) { switched = true; land(); } });
})();
