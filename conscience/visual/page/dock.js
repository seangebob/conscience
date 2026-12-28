// M8: the globe beside the graph. The page's one globe and its places move into a tall frame, and
// back again when it closes or you go home. Closed, the globe isn't drawn.
"use strict";

(() => {
  const dock = document.getElementById("dock");
  if (!dock) return;
  const moved = ["globe", "places"].map(id => document.getElementById(id));
  // Each one's place on the opening view, kept while it is away.
  const spots = moved.map(node => {
    const spot = document.createComment(node.id);
    node.before(spot);
    return spot;
  });

  const toggle = document.getElementById("to-dock");
  const shut = el("button", { type: "button", class: "dock-close", "aria-label": "Close the globe" }, "×");
  const box = el("div", { class: "dock-frame" });
  box.append(shut);
  dock.append(box);

  const flying = () => document.documentElement.classList.contains("flying");

  function mark(opened) {
    const does = opened ? "Hide the globe" : "Show the globe";
    toggle.setAttribute("aria-expanded", String(opened));
    toggle.setAttribute("aria-label", does);
    toggle.dataset.tip = does;
  }

  function open() {
    if (!dock.hidden || flying() || window.CONSCIENCE_VIEW.current() !== "graph") return;
    box.prepend(...moved);
    dock.hidden = false;
    mark(true);
  }

  function close() {
    if (dock.hidden) return;
    dock.hidden = true;
    moved.forEach((node, i) => spots[i].after(node));
    mark(false);
  }

  toggle.addEventListener("click", () => { if (dock.hidden) open(); else close(); });
  shut.addEventListener("click", () => { close(); toggle.focus(); });
  // Fired before the browser paints, so the opening view never shows without its globe.
  window.addEventListener("viewchange", ({ detail }) => { if (detail.view === "home") close(); });
  // Where all three don't fit (dock.css), the details take the globe's turn: when someone is chosen, which
  // fills the panel afresh, and when the window gets that narrow with someone's details open.
  const panel = document.getElementById("panel"), narrow = window.matchMedia("(max-width: 903px)");
  const giveWay = () => {
    if (dock.hidden || panel.hidden || !narrow.matches) return;
    const inside = dock.contains(document.activeElement);
    close();
    if (inside) panel.querySelector("button")?.focus();     // the keyboard follows to what opened
  };
  new MutationObserver(giveWay).observe(panel, { childList: true });
  narrow.addEventListener("change", giveWay);
  // The flight (flight.js) has the globe until it lands.
  const landed = () => { toggle.disabled = flying(); };
  new MutationObserver(landed).observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  landed();
})();
