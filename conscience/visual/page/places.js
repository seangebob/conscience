// M8: every place named in the messages, on the globe or not, and who named it.
// Text from the data goes in only through textContent, never as HTML.
"use strict";

(() => {
  const root = document.getElementById("places");
  if (!root) return;
  const places = DATA.nodes.filter(n => n.kind === "place").sort((a, b) => b.messages - a.messages);
  const people = new Map(DATA.nodes.map(n => [n.id, n]));
  const COMMAND = "uv run python -m conscience ";
  // Why a place isn't on the globe, and what settles it, if anything does.
  const WHY = {
    ambiguous: ["More than one place has this name. To say which, run", COMMAND + "places --ambiguous"],
    set_aside: ["You said it is none of the places it could be."],
    a_building: ["It looks like a building, and the place list has none."],
    too_large: ["It is too large for one point."],
    not_in_list: ["It isn't in the place list."],
    no_list: ["The place list isn't on this Mac yet. To fetch it, run", "uv run python scripts/fetch_places.py"],
  };
  const NOT_LOOKED_UP = ["It hasn't been looked up yet. To do that, run", COMMAND + "places --locate"];

  const placed = node => Boolean(node.where && node.where.status === "placed");
  const count = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

  function country(code) {
    try { return code ? new Intl.DisplayNames(undefined, { type: "region" }).of(code) : ""; } catch { return ""; }
  }

  // Its full name if the data has it, else "city, Canada". A country's name is already the heading.
  function about(where) {
    if (where.described) return where.described;
    return [where.kind, where.kind === "country" ? "" : country(where.country)].filter(Boolean).join(", ");
  }

  function position(node) {
    if (placed(node)) {
      const by = { owner: " · you chose this one", evidence: " · worked out from your messages, so it could be wrong. To change it, run" }[node.where.by];
      const note = el("p", { class: "note" }, about(node.where) + (by || ""));
      // NAME, not the name: it is text from a message, and this line gets pasted into a terminal.
      if (node.where.by === "evidence") note.append(document.createTextNode(" "), el("code", {}, COMMAND + "places --change NAME"));
      return note;
    }
    const [why, command] = node.where ? WHY[node.where.status] || ["It has no position."] : NOT_LOOKED_UP;
    const note = el("p", { class: "note off-globe" }, `Not on the globe. ${why}`);
    if (command) note.append(document.createTextNode(" "), el("code", {}, command));
    return note;
  }

  function who(named) {
    const person = people.get(named.id);
    const item = el("li");
    const open = el("button", { type: "button", class: "who", title: "Show on the timeline" }, person.label);
    open.addEventListener("click", () => {
      window.EXPLORER.showGraph();      // Messages may be open, which hides the graph
      select(person);
      document.getElementById("graph-view").scrollIntoView();
      panel.setAttribute("tabindex", "-1");       // so the keyboard follows
      panel.focus();
    });
    item.append(open, el("span", { class: "why" }, count(named.count, "message", "messages")));
    for (const [chat, where] of [["direct", "one-on-one"], ["group", "in groups"]]) {
      const shape = person.shapes[chat];
      if (shape) item.append(el("span", { class: "shape", title: shape.why }, `${shape.shape} ${where}`));
    }
    return item;
  }

  function details(node) {
    const named = node.named_by;
    const others = node.messages - named.reduce((sum, n) => sum + n.count, 0);
    const list = el("ul", { class: "place-people" });
    for (const n of named) list.append(who(n));
    const out = [el("h3", {}, node.label), position(node),
      el("p", {}, `Named in ${count(node.messages, "message", "messages")}. That doesn't mean anyone lives there.`)];
    if (named.length === 1 && others <= 0) {
      const only = people.get(named[0].id);
      out.push(el("p", { class: "note thin" }, `Only ${only.kind === "self" ? "you" : only.label} named it.`));
    }
    out.push(list);
    if (others > 0) out.push(el("p", { class: "note" }, `${count(others, "message is", "messages are")} from people who aren't on the graph.`));
    return out;
  }

  const buttons = new Map();
  const shown = el("div", { class: "place-panel", "aria-live": "polite" });
  let chosen = null;
  // Puts the panel away without having to find the place in the list again.
  const close = el("button", { type: "button", class: "close" }, "Close");
  close.addEventListener("click", () => {
    const from = buttons.get(chosen);
    choose(chosen);
    from.focus();
  });

  function choose(node) {
    const before = chosen;
    chosen = before === node ? null : node;       // choosing it again puts it away
    if (before) buttons.get(before).setAttribute("aria-pressed", "false");
    if (chosen) buttons.get(chosen).setAttribute("aria-pressed", "true");
    shown.replaceChildren(...(chosen ? [close, ...details(chosen)] : []));
    const globe = window.CONSCIENCE_GLOBE;
    if (!globe) return;
    if (chosen && placed(chosen)) globe.turnTo(chosen.where.lat, chosen.where.lon);
    else globe.clear();
  }

  const list = el("ul", { class: "place-list" });
  for (const node of places) {
    const button = el("button", { type: "button", "aria-pressed": "false" }, node.label);
    if (!placed(node)) {
      button.setAttribute("class", "off-globe");
      button.append(el("span", { class: "why" }, node.unsure ? "not sure where this is" : "not on the globe"));
    }
    button.addEventListener("click", () => choose(node));
    buttons.set(node, button);
    const item = el("li");
    item.append(button);
    list.append(item);
  }
  root.replaceChildren(el("h2", {}, "Named in your messages"),
    ...(places.length ? [list, shown] : [el("p", { class: "note" }, "No places yet.")]));
})();
