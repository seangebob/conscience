// M8: the stars behind both views, and the globe: the Earth turning, with a light on each place that
// has a position. It draws to fit the box it is in (#globe), wherever that is on the page. Drawn on
// canvases with no library; it holds still if the system asks for less motion.
"use strict";

(() => {
  const box = document.getElementById("globe");
  if (!box) return;
  const [sky, earth, lights] = ["sky", "earth", "lights"].map(id => document.getElementById(id));
  const RAD = Math.PI / 180;
  const ACROSS = 440;          // pixels in the drawn sphere; it is shown larger and blurred
  const REST_TILT = 10;        // degrees the north leans toward you
  const SPIN = 1.08;           // degrees a second, west to east
  const TURN = 1.4;            // seconds to reach a chosen place
  const METEOR_EVERY = 10;     // seconds between shooting stars
  const STARS = 520;
  const PASSING = 900;         // stars seen only while zooming; about a third are in view at once
  const OPEN = 0.7;            // how far down its box a chosen place comes to rest
  const OPEN_NARROW = 0.6;     // higher in a narrow box, where the list takes more lines
  const NARROW = 1000;         // pixels, as in globe.css
  const THIN = 0.7;            // a box narrower than this, for its height, shows the whole width
  const LOOP = 8;              // zooming this far into the stars looks the same as not zooming
  const NEAR = 0.05;           // nearer the edge than this, a place counts as out of sight
  const less = window.matchMedia("(prefers-reduced-motion: reduce)");

  const pins = window.CONSCIENCE.nodes.filter(n => n.kind === "place" && n.where && n.where.status === "placed")
    .map(n => ({ label: n.label, lat: n.where.lat, lon: n.where.lon, wide: n.where.kind !== "city" }));

  let lon = -100, tilt = REST_TILT;      // what faces you
  let turn = null;                       // the move under way: {from, to, began}
  let chosen = null;                     // {lat, lon} while a place is chosen; the globe waits there
  let clock = 0, last = null, asked = null, texture = null;
  let meteor = null, nextMeteor = 2;
  const REST = { spin: 1, zoom: 1, drop: 0, fade: 0 };
  let pose = { ...REST };

  const wrap = degrees => degrees - 360 * Math.floor((degrees + 180) / 360);   // to -180..180

  // -- where things are ------------------------------------------------------

  // The sphere's circle: only its top shows, rising from the bottom edge. In a tall, thin box (a
  // phone's shape) the width limits it, so its sides aren't cut off.
  function circle(width, height) {
    const r = width < height * THIN ? width * 0.46 : Math.max(width * 0.36, height * 0.56);
    return { r, x: width / 2, y: height * 0.53 + r };
  }

  // The same, sunk as far as the pose says.
  function sunk(width, height) {
    const { r, x, y } = circle(width, height);
    return { r, x, y: y + pose.drop * height };
  }

  // A place on the sphere: right, up and toward you, each -1 to 1.
  function onSphere(place) {
    const p = place.lat * RAD, l = (place.lon - lon) * RAD, t = tilt * RAD;
    return {
      right: Math.cos(p) * Math.sin(l),
      up: Math.cos(t) * Math.sin(p) - Math.sin(t) * Math.cos(p) * Math.cos(l),
      near: Math.sin(t) * Math.sin(p) + Math.cos(t) * Math.cos(p) * Math.cos(l),
    };
  }

  // The tilt that brings a latitude into the open space between the headline and the places.
  function tiltFor(lat) {
    const width = box.clientWidth, height = box.clientHeight, { r, y } = circle(width, height);
    const up = Math.min(0.9, Math.max(0.2, (y - height * (width <= NARROW ? OPEN_NARROW : OPEN)) / r));
    return lat - Math.asin(up) / RAD;
  }

  // -- the sphere's pixels ---------------------------------------------------

  const ball = document.createElement("canvas");
  ball.width = ball.height = ACROSS;
  const brush = ball.getContext("2d");
  const picture = brush.createImageData(ACROSS, ACROSS);
  const dots = [];             // each pixel inside the circle: its place, light and air
  for (let row = 0; row < ACROSS; row++) {
    for (let col = 0; col < ACROSS; col++) {
      const x = (col + 0.5) / ACROSS * 2 - 1, y = 1 - (row + 0.5) / ACROSS * 2, rr = x * x + y * y;
      if (rr >= 1) continue;
      const z = Math.sqrt(1 - rr), sun = (x * -0.35 + y * 0.45 + z * 0.82) / 0.999;
      dots.push([(row * ACROSS + col) * 4, x, y, z, 0.28 + 0.92 * Math.max(0, sun),
        Math.min(0.85, Math.pow(1 - z, 2.2) * 0.95 + 0.06),
        255 * Math.min(1, (1 - Math.sqrt(rr)) * ACROSS * 0.5)]);
    }
  }
  const column = i => Float32Array.from(dots, d => d[i]);
  const at = Int32Array.from(dots, d => d[0]);
  const [X, Y, Z, LIGHT, AIR, EDGE] = [1, 2, 3, 4, 5, 6].map(column);
  const rows = new Int32Array(at.length), turns = new Float32Array(at.length);
  let tilted = null;

  // Which texture row and longitude each pixel shows. Only a change of tilt moves them.
  function lean() {
    if (tilted === tilt) return;
    tilted = tilt;
    const s = Math.sin(tilt * RAD), c = Math.cos(tilt * RAD), { width, height } = texture;
    for (let i = 0; i < at.length; i++) {
      const lat = Math.asin(Math.max(-1, Math.min(1, Z[i] * s + Y[i] * c)));
      rows[i] = Math.min(height - 1, Math.floor((0.5 - lat / Math.PI) * height)) * width;
      turns[i] = Math.atan2(X[i], Z[i] * c - Y[i] * s) / RAD;
    }
  }

  function paint() {
    const out = picture.data;
    if (texture) lean();
    for (let i = 0; i < at.length; i++) {
      let r = 18, g = 48, b = 112;           // plain sea, until the picture is ready
      if (texture) {
        const across = (turns[i] + lon + 180) / 360;
        const from = (rows[i] + Math.floor((across - Math.floor(across)) * texture.width)) * 4;
        r = texture.data[from]; g = texture.data[from + 1]; b = texture.data[from + 2];
      }
      const air = AIR[i], lit = LIGHT[i] * (1 - air), p = at[i];
      out[p] = r * lit + 120 * air; out[p + 1] = g * lit + 165 * air; out[p + 2] = b * lit + 235 * air;
      out[p + 3] = EDGE[i];
    }
    brush.putImageData(picture, 0, 0);
  }

  // -- drawing ---------------------------------------------------------------

  function fit(canvas) {
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    const width = canvas.clientWidth, height = canvas.clientHeight;
    const w = Math.round(width * ratio), h = Math.round(height * ratio);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const c = canvas.getContext("2d");
    c.setTransform(ratio, 0, 0, ratio, 0, 0);
    c.clearRect(0, 0, width, height);
    return { c, width, height };
  }

  function glow(c, x, y, inner, outer, stops) {
    const g = c.createRadialGradient(x, y, inner, x, y, outer);
    for (const [where, colour] of stops) g.addColorStop(where, colour);
    c.fillStyle = g;
    c.beginPath(); c.arc(x, y, outer, 0, 2 * Math.PI); c.fill();
  }

  // The same sky every time.
  let seed = 7;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const stars = Array.from({ length: STARS }, () => {
    const big = random() < 0.05;
    return { x: random(), y: random(), r: big ? 1.2 + random() * 0.9 : 0.35 + random() * 0.75,
      bright: big ? 0.75 + random() * 0.25 : 0.2 + random() * 0.55, pace: 0.4 + random() * 1.6,
      phase: random() * 6.28, big, warm: random() < 0.18 };
  });
  // Seen only while zooming: each has a fixed line of sight, and a distance that runs down and starts
  // again far off. At any distance they are spread over the whole window, so the sky never empties.
  const passing = Array.from({ length: PASSING }, () => ({ x: random(), y: random(), far: random(),
    r: 0.4 + random() * 0.9, bright: 0.35 + random() * 0.55, warm: random() < 0.18 }));

  function drawStar(c, s, x, y, r, a) {
    if (a <= 0 || x < -9 || x > c.canvas.clientWidth + 9 || y < -9 || y > c.canvas.clientHeight + 9) return;
    if (s.big) glow(c, x, y, 0, r * 5, [[0, `rgba(220,230,255,${(a * 0.45).toFixed(3)})`], [1, "rgba(220,230,255,0)"]]);
    c.fillStyle = `rgba(${s.warm ? "255,226,196" : "225,233,255"},${a.toFixed(3)})`;
    c.beginPath(); c.arc(x, y, r, 0, 2 * Math.PI); c.fill();
  }

  // Zooming in, the sky at rest flies outward and the passing stars fill in behind it. Over the last
  // fifth of a loop the sky at rest comes back, repeated on every side so that it shows no edge. At
  // each whole loop it is as it was.
  function drawSky() {
    const { c, width, height } = fit(sky);
    const loops = Math.log(pose.zoom) / Math.log(LOOP), part = loops - Math.floor(loops);
    const back = Math.max(0, part * 5 - 4), between = Math.min(1, part * 10, (1 - part) * 10);
    const put = (s, x, y, out, r, a) => drawStar(c, s, (0.5 + (x - 0.5) * out) * width, (0.5 + (y - 0.5) * out) * height, r, a);
    for (const s of stars) {
      const a = s.bright * (less.matches ? 0.85 : 0.6 + 0.4 * Math.sin(clock * s.pace + s.phase));
      put(s, s.x, s.y, LOOP ** part, s.r, a * (1 - back));
      if (!back) continue;
      for (const dx of [-1, 0, 1]) for (const dy of [-1, 0, 1]) put(s, s.x + dx, s.y + dy, LOOP ** (part - 1), s.r, a * back);
    }
    if (between) for (const s of passing) {
      const away = 1 - (s.far + loops - Math.floor(s.far + loops));       // 1 far off, to 0 beside you
      put(s, s.x, s.y, 1 / away, s.r * (1.5 - away / 2), s.bright * between * Math.min(1, (1 - away) * 5));
    }
    if (!less.matches) drawMeteor(c, width, height);
  }

  function drawMeteor(c, width, height) {
    if (clock >= nextMeteor) {
      const angle = (18 + Math.random() * 22) * RAD, way = Math.random() < 0.5 ? -1 : 1;
      meteor = { x: width * (0.15 + Math.random() * 0.7), y: height * (0.04 + Math.random() * 0.28),
        dx: Math.cos(angle) * way, dy: Math.sin(angle), length: 150 + Math.random() * 130,
        speed: 650 + Math.random() * 350, born: clock, life: 0.9 + Math.random() * 0.5 };
      nextMeteor = clock + METEOR_EVERY;
    }
    if (!meteor) return;
    const age = clock - meteor.born;
    if (age > meteor.life) { meteor = null; return; }
    const { dx, dy } = meteor, bright = Math.sin(Math.PI * age / meteor.life);
    const x = meteor.x + dx * meteor.speed * age, y = meteor.y + dy * meteor.speed * age;
    const tail = meteor.length * (0.4 + 0.6 * bright), tx = x - dx * tail, ty = y - dy * tail;
    const line = c.createLinearGradient(tx, ty, x, y);
    line.addColorStop(0, "rgba(200,220,255,0)");
    line.addColorStop(1, `rgba(240,246,255,${(0.9 * bright).toFixed(3)})`);
    c.strokeStyle = line; c.lineWidth = 1.6; c.lineCap = "round";
    c.beginPath(); c.moveTo(tx, ty); c.lineTo(x, y); c.stroke();
    glow(c, x, y, 0, 7, [[0, `rgba(255,255,255,${(0.85 * bright).toFixed(3)})`], [1, "rgba(255,255,255,0)"]]);
  }

  function drawEarth() {
    const { c, width, height } = fit(earth), { r, x, y } = sunk(width, height);
    glow(c, x, y, r * 0.97, r * 1.4, [[0, "rgba(90,140,235,0.38)"], [0.18, "rgba(70,110,210,0.16)"], [1, "rgba(40,60,140,0)"]]);
    paint();
    c.imageSmoothingQuality = "high";
    c.drawImage(ball, x - r, y - r, r * 2, r * 2);
    glow(c, x, y, r * 0.955, r * 1.05, [[0, "rgba(0,0,0,0)"], [0.38, "rgba(150,205,255,0.30)"],
      [0.55, "rgba(255,205,160,0.26)"], [0.72, "rgba(255,150,185,0.12)"], [1, "rgba(255,150,185,0)"]]);
  }

  // A place in the box, as the globe is turned now.
  function where(place, width, height) {
    const { r, x, y } = sunk(width, height), p = onSphere(place);
    return { x: x + r * p.right, y: y - r * p.up, near: p.near };
  }

  // Every light on the near side: where it is in the box, and how squarely it faces you.
  function visible(width, height) {
    return pins.map(pin => ({ pin, ...where(pin, width, height) })).filter(p => p.near > NEAR);
  }

  const isChosen = pin => chosen !== null && pin.lat === chosen.lat && pin.lon === chosen.lon;

  function drawLights() {
    const { c, width, height } = fit(lights);
    visible(width, height).forEach(({ pin, near, x, y }, i) => {
      const facing = isChosen(pin) ? 1 : near;      // the chosen one never dims toward the edge
      const beat = less.matches ? 0.8 : 0.55 + 0.45 * Math.sin(clock * 1.6 + i * 2);
      const size = (pin.wide ? 34 : 22) * (0.6 + 0.4 * facing) * (isChosen(pin) ? 1.4 : 1);
      c.globalAlpha = 0.6 * beat * facing;
      glow(c, x, y, 0, size, [[0, "#E8A15A"], [1, "rgba(232,161,90,0)"]]);
      c.globalAlpha = 0.9 * facing;
      c.fillStyle = "#FFF2E0";
      c.beginPath(); c.arc(x, y, isChosen(pin) ? 3.4 : 2.4, 0, 2 * Math.PI); c.fill();
      if (isChosen(pin)) {
        c.globalAlpha = 1;
        c.strokeStyle = "#FFF2E0"; c.lineWidth = 1.2;
        c.beginPath(); c.arc(x, y, 9, 0, 2 * Math.PI); c.stroke();
      }
    });
    c.globalAlpha = 1;
  }

  // Whether the globe can be seen: not in a hidden view or a closed column, nor faded right out.
  function showing() {
    return box.clientWidth > 0 && box.clientHeight > 0 && pose.fade < 1 && getComputedStyle(box).visibility !== "hidden";
  }

  function draw() {
    if (sky.clientWidth && sky.clientHeight) drawSky();
    if (showing()) { drawEarth(); drawLights(); }
  }

  // -- movement --------------------------------------------------------------

  function step(seconds) {
    clock += seconds;
    if (turn) {
      const done = Math.min(1, (clock - turn.began) / TURN), eased = done * done * (3 - 2 * done);
      lon = wrap(turn.from.lon + turn.by * eased);
      tilt = turn.from.tilt + (turn.tilt - turn.from.tilt) * eased;
      if (done === 1) turn = null;
    } else if ((!chosen || pose.spin !== 1) && showing()) lon = wrap(lon - SPIN * pose.spin * seconds);
  }

  function frame(now) {
    asked = null;
    // A long gap is a hidden tab or a slow Mac, not time to catch up on.
    step(Math.min(0.1, last === null ? 0 : (now - last) / 1000));
    last = now;
    draw();
    run();
  }

  // Asks for the next frame while someone could see the stars move.
  function run() {
    if (asked === null && !document.hidden && !less.matches) asked = window.requestAnimationFrame(frame);
    if (asked === null) last = null;
  }

  function move(toLon, toTilt) {
    if (less.matches) { lon = wrap(toLon); tilt = toTilt; turn = null; draw(); return; }
    turn = { from: { lon, tilt }, by: wrap(toLon - lon), tilt: toTilt, began: clock };
    run();
  }

  window.CONSCIENCE_GLOBE = {
    turnTo(lat, lon_) { chosen = { lat, lon: lon_ }; move(lon_, tiltFor(lat)); },
    clear() { if (chosen) { chosen = null; move(lon, REST_TILT); } },
    // How the globe and stars look, until told otherwise: call it every frame to animate. Anything
    // left out keeps its value; pose() puts it all at rest, and so does going back to the globe. `spin` is times the usual speed, `zoom` how far
    // into the stars, `drop` how far the globe sinks (in heights of its box), `fade` 0 to 1 (gone).
    pose(next = REST) {
      const spun = pose.spin !== 1;
      pose = { ...pose, ...next };
      box.style.opacity = 1 - pose.fade;
      if (spun && pose.spin === 1 && chosen) move(chosen.lon, tiltFor(chosen.lat));   // back to its place
      if (less.matches) draw();
    },
    // For the tests: where a position is drawn, and what the globe is doing.
    where(lat, lon_) {
      const p = where({ lat, lon: lon_ }, box.clientWidth, box.clientHeight);
      return { x: p.x, y: p.y, visible: p.near > NEAR };
    },
    state: () => ({ lon, tilt, clock, ready: texture !== null, moving: turn !== null, running: asked !== null,
      showing: showing(), pose: { ...pose }, lights: visible(box.clientWidth, box.clientHeight).map(v => v.pin.label) }),
  };

  // From bytes, not an address: the page's policy lets it load no picture.
  async function unpack() {
    const bytes = Uint8Array.from(atob(window.CONSCIENCE_EARTH), c => c.charCodeAt(0));
    const image = await createImageBitmap(new Blob([bytes], { type: "image/jpeg" }));
    const flat = document.createElement("canvas");
    flat.width = image.width; flat.height = image.height;
    const c = flat.getContext("2d");
    c.drawImage(image, 0, 0);
    texture = c.getImageData(0, 0, flat.width, flat.height);
    draw();
  }

  document.addEventListener("visibilitychange", run);
  less.addEventListener("change", () => {
    if (less.matches && turn) { lon = wrap(turn.from.lon + turn.by); tilt = turn.tilt; turn = null; }
    draw();
    run();
  });
  // A new size for the window, or for the box: it may have moved to another part of the page.
  const sized = new ResizeObserver(() => {
    if (chosen && box.clientWidth && box.clientHeight) {
      if (turn) turn.tilt = tiltFor(chosen.lat); else tilt = tiltFor(chosen.lat);
    }
    draw();
  });
  sized.observe(sky);
  sized.observe(box);
  window.addEventListener("viewchange", ({ detail }) => {
    if (detail.view === "home") window.CONSCIENCE_GLOBE.pose();
    draw();
  });
  document.getElementById("open-graph").addEventListener("click", () => window.CONSCIENCE_VIEW.go("graph"));
  draw();
  run();
  unpack().catch(() => {});       // no picture: the plain sea stays
})();
