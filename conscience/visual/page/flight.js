// M8: the flight between the globe and the graph. Going out, the words fade, the globe spins up and
// sinks, the stars rush past, and the graph fades in over them. Coming back is the same course flown
// backwards. It only poses the globe and switches the view.
"use strict";

(() => {
  const out = document.getElementById("open-graph"), back = document.getElementById("to-home");
  const home = document.getElementById("home"), app = document.getElementById("app");
  const globe = window.CONSCIENCE_GLOBE, view = window.CONSCIENCE_VIEW, root = document.documentElement;
  if (!out || !back || !globe || !view) return;
  const SWITCH = 1900;         // milliseconds until the graph starts to appear: the globe has gone
  const LAND = 2500;           // until it is over; the difference is the graph's fade, in flight.css
  const SETTLE = 400;          // a click sooner than this is the end of a double click, not a skip
  const FASTEST = 150;         // times the globe's usual speed
  const WIND = 1500;           // the same, for a moment, to start a chosen place out of sight
  const ROUND = 190;           // degrees it is wound: past half way, so it comes on round, not back
  const DEEP = 8;              // how far into the stars: here they look as they do at rest (LOOP in globe.js)
  const SINK = 0.5;            // how far the globe drops, in window heights
  const less = window.matchMedia("(prefers-reduced-motion: reduce)");
  let began = null;            // when this flight started; null when there is none
  let to = "graph";            // where it is going
  let switched = false;        // whether it has changed the view
  let switching = false;       // while it is doing so: that change of view is ours
  let held = false;            // coming back to a chosen place, where the globe must finish
  let wound = null;            // the longitude it is being wound from, until it has gone ROUND

  // 0 before `from`, 1 after `to`, and gently between.
  function ease(now, from, to) {
    const part = Math.min(1, Math.max(0, (now - from) / (to - from)));
    return part * part * (3 - 2 * part);
  }

  // The globe turns to a chosen place by itself once its spin is back to 1, so wind it, then let go.
  function spinToPlace() {
    if (wound !== null && (wound - globe.state().lon + 360) % 360 >= ROUND) wound = null;
    return wound === null ? 1 : WIND;
  }

  function pose() {
    const now = performance.now() - began, at = to === "graph" ? now : LAND - now;
    const zoom = DEEP ** ease(at, 100, LAND);
    // Until the view changes, the globe may be in its frame beside the graph: leave it alone.
    if (to === "home" && !switched) { globe.pose({ zoom }); return; }
    globe.pose({ zoom, spin: held ? spinToPlace() : 1 + (FASTEST - 1) * ease(at, 0, 1500),
      drop: SINK * ease(at, 500, SWITCH), fade: ease(at, 900, SWITCH) });
  }

  function arrive() {
    if (switched) return;
    switched = switching = true;
    view.go(to);               // going home puts the globe at rest
    switching = false;
    if (began === null) return;
    if (to === "home") {
      const { lon, moving } = globe.state();
      held = document.querySelector('.place-list button[aria-pressed="true"]:not(.off-globe)') !== null;
      wound = held && !moving ? lon : null;      // still turning to it: let that finish
    }
    pose();
  }

  function frame() {
    if (began === null) return;
    const now = performance.now() - began;
    if (now >= LAND) { land(); return; }
    pose();
    // Not in this frame: the globe may have drawn already, and would show at rest until the next.
    if (!switched && now >= (to === "graph" ? SWITCH : LAND - SWITCH)) setTimeout(() => { if (began !== null) arrive(); });
    window.requestAnimationFrame(frame);
  }

  function fly(where) {
    if (began !== null || view.current() === where) return;
    if (less.matches) { view.go(where); return; }
    began = performance.now();
    to = where;
    switched = held = false;
    home.inert = true;         // nothing on the way can be pressed, by mouse or keyboard
    app.inert = to === "home";
    root.dataset.flight = to === "graph" ? "out" : "back";
    root.classList.add("flying");
    window.requestAnimationFrame(frame);
  }

  // The end, however it was reached: the globe is left at rest for whoever shows it next.
  function land() {
    if (began === null) return;
    began = null;
    arrive();
    globe.pose();
    home.inert = app.inert = false;
    root.classList.remove("flying");
    delete root.dataset.flight;
    // The keyboard follows; it couldn't while the view was inert.
    if (view.current() === "home" && document.activeElement === document.body) home.focus({ preventScroll: true });
  }

  out.addEventListener("click", () => fly("graph"));
  back.addEventListener("click", () => fly("home"));
  // Going out, the click goes on to what it was aimed at, so a person can be chosen while the graph fades in.
  window.addEventListener("click", () => { if (began !== null && performance.now() - began > SETTLE) land(); }, true);
  window.addEventListener("keydown", event => { if (event.key === "Escape") land(); }, true);
  less.addEventListener("change", () => { if (less.matches) land(); });
  // Something else changed the view: stay where it went.
  window.addEventListener("viewchange", () => { if (began !== null && !switching) { switched = true; land(); } });
})();
