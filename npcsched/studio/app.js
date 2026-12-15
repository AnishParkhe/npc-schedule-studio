// NPC Schedule Studio: plays back a repair run (from window.RUN, or /api/run when served).
"use strict";

const DAY = 1440;
// Colours and short names come from the town file (place.color, place.short); these fill any gaps.
const SPARE = ["#d9733b", "#e0b35a", "#4f9cc9", "#9b5fd1", "#cfc6b0", "#2fa39a", "#86b55a", "#e383a3", "#c9884f", "#6fb0a8"];
const HOME_COLOR = "#343c50";
const DOTS = ["#ff6b57", "#f2c14e", "#2ec4a6", "#3ad0e0", "#ff4f79", "#ff4f79", "#8cc265", "#ff7a59",
              "#e8b04b", "#c6d3f5", "#f4a6a0", "#a8f0b8"];

const $ = (id) => document.getElementById(id);
const fmt = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const pct = (m) => `${(m / DAY) * 100}%`;
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};

let RUN = null;
let snaps = [];        // schedules after each step (index 0 = the draft)
let k = 0;             // current step
let t = 540;           // current minute of the day
let timer = null;

function load(run) {
  RUN = run;
  snaps = [run.draft];
  for (const st of run.steps) snaps.push({ ...snaps[snaps.length - 1], ...st.changed });
  k = 0;
  $("seed").value = run.seed ?? $("seed").value;
  const n = run.world.villagers.length;
  $("town").textContent = `${run.world.town} · ${n} ${n === 1 ? "villager" : "villagers"}`;
  buildStatic();
  render();
}

const loc = (id) => RUN.world.locations[id];
const kindOf = (id) => (loc(id) ? loc(id).kind : id);
function placeColor(id) {
  const l = loc(id);
  if (!l || l.kind === "home") return HOME_COLOR;
  if (l.color) return l.color;
  const others = Object.keys(RUN.world.locations).filter((p) => RUN.world.locations[p].kind !== "home");
  return SPARE[others.indexOf(id) % SPARE.length];
}
const colorOf = placeColor;
const shortName = (id) => loc(id)?.short || id;
const problemsAt = (i) => (i === 0 ? RUN.start_problems : RUN.steps[i - 1].problems).map((n) => RUN.problem_table[n]);

function blockLabel(b) {
  if (b.place === "walk") return "walk";
  return `${kindOf(b.place) === "home" ? "home" : shortName(b.place)} · ${b.act}`;
}

function drawBlocks(track, blocks, labels) {
  for (const b of blocks) {
    const d = el("div", "blk" + (b.place === "walk" ? " walk" : kindOf(b.place) === "home" ? " home" : ""));
    d.style.left = pct(b.start);
    d.style.width = pct(b.end - b.start);
    if (b.place !== "walk") d.style.background = colorOf(b.place);
    if (labels) d.textContent = blockLabel(b);
    d.title = `${fmt(b.start)}-${fmt(b.end)} ${b.place === "walk" ? "walking to " + (loc(b.to)?.name || b.to) : loc(b.place).name + " · " + b.act}`;
    track.appendChild(d);
  }
}

function markBad(track, p, fresh) {
  const d = el("div", "bad" + (fresh ? " fresh" : ""));
  const w = Math.max(p.end - p.start, 8);
  d.style.left = pct(Math.min(p.start, DAY - w));
  d.style.width = pct(w);
  d.title = p.message;
  track.appendChild(d);
}

function buildStatic() {
  const hours = $("hours");
  hours.innerHTML = "";
  for (let h = 0; h <= 24; h += 2) {
    const s = el("span", (h === 24 ? "last" : h === 0 ? "first" : "") + (h % 4 ? " minor" : "") + (h % 8 ? " minor8" : ""), fmt(h * 60));
    s.style.left = pct(h * 60);
    hours.appendChild(s);
  }
  drawMapBase();
}

function render() {
  const sched = snaps[k];
  const probs = problemsAt(k);
  const step = k > 0 ? RUN.steps[k - 1] : null;
  const changed = step ? Object.keys(step.changed) : [];

  // timeline rows
  const rows = $("rows");
  rows.innerHTML = "";
  RUN.world.villagers.forEach((v, i) => {
    const row = el("div", "row" + (changed.includes(v.id) ? " hl" : ""));
    const who = el("div", "who");
    const name = el("b");
    const dot = el("span", "dot");
    dot.style.background = DOTS[i % DOTS.length];
    name.append(dot, v.name);
    who.append(name, el("small", "", v.role + (v.quest ? " ★ quest" : "")));
    const track = el("div", "track");
    drawBlocks(track, sched[v.id], true);
    for (const p of probs) if (p.villager === v.id) markBad(track, p, false);
    row.append(who, track);
    rows.appendChild(row);
  });

  // opening hours, with the shop-level problems on them
  const open = $("openrows");
  open.innerHTML = "";
  for (const [id, l] of Object.entries(RUN.world.locations)) {
    if (!l.open || l.kind === "public") continue;
    const row = el("div", "orow");
    row.appendChild(el("div", "who", l.name));
    const track = el("div", "otrack");
    const [a, b] = l.open.split("-").map((s) => +s.slice(0, 2) * 60 + +s.slice(3));
    const bar = el("div", "oblk");
    bar.style.left = pct(a);
    bar.style.width = pct(b - a);
    bar.style.background = placeColor(id);
    track.appendChild(bar);
    for (const p of probs) {
      if (p.place !== id || !["unstaffed", "capacity"].includes(p.kind)) continue;
      const r = el("div", "oblk bad2");
      r.style.left = pct(p.start);
      r.style.width = pct(Math.max(p.end - p.start, 6));
      r.title = p.message;
      track.appendChild(r);
    }
    row.appendChild(track);
    open.appendChild(row);
  }

  // score
  const count = $("count");
  count.textContent = probs.length;
  count.classList.toggle("zero", probs.length === 0);
  const by = {};
  for (const p of probs) by[p.kind] = (by[p.kind] || 0) + 1;
  $("breakdown").textContent = probs.length
    ? RUN.kinds.filter((x) => by[x]).map((x) => `${by[x]} ${x}`).join(" · ")
    : "the day works";
  $("next").disabled = $("all").disabled = k >= RUN.steps.length;
  $("reset").disabled = k === 0;

  // repair log
  const log = $("log");
  log.innerHTML = "";
  if (!step) {
    const n = RUN.start_problems.length;
    log.appendChild(el("p", "muted", n
      ? `The day as written: ${n} problems. Press Fix next to make the first change.`
      : "The day as written has no problems. Press Play day to watch it."));
  } else {
    const head = el("p");
    head.append(el("span", "kind tag", step.problem.kind), el("span", "muted", `step ${k} of ${RUN.steps.length} · fixed by rules`));
    log.append(head, el("p", "", step.problem.message), el("p", "fix", step.fix));
    const vid = changed[0];
    const v = RUN.world.villagers.find((x) => x.id === vid);
    const ba = el("div", "ba");
    ba.appendChild(el("div", "cap", `${v.name}: before / after`));
    for (const s of [snaps[k - 1][vid], snaps[k][vid]]) {
      const tr = el("div", "track");
      drawBlocks(tr, s, false);
      ba.appendChild(tr);
    }
    const last = ba.lastChild;
    const p = step.problem;
    markBad(last, p, true);
    log.appendChild(ba);
  }

  // problem list
  const list = $("problems");
  list.innerHTML = "";
  if (!probs.length) list.appendChild(el("p", "muted", "No problems left. Press Play day to watch it."));
  for (const u of (k === RUN.steps.length ? RUN.unfixable || [] : [])) {
    const r = el("div", "prob");
    r.append(el("span", "kind", "unfixable"), el("span", "", `${u.message} (${u.why})`));
    list.appendChild(r);
  }
  for (const p of probs.slice(0, 60)) {
    const r = el("div", "prob");
    r.append(el("span", "kind", p.kind), el("span", "", p.message));
    list.appendChild(r);
  }
  if (probs.length > 60) list.appendChild(el("p", "muted", `and ${probs.length - 60} more`));

  renderTime();
}

// ---------- map ----------
const streetY = () => RUN.world.street_y ?? 18;
const SX = 1.8;                       // the map is drawn wider than the walking grid so labels fit
function streetPath(a, b) {
  // along the streets: to the main street, along it, then up to the door
  const A = loc(a), B = loc(b);
  return [[A.x, A.y], [A.x, streetY()], [B.x, streetY()], [B.x, B.y]];   // same route as model.street_route
}

function pointOnPath(pts, f) {
  let total = 0;
  const segs = [];
  for (let i = 1; i < pts.length; i++) {
    const d = Math.abs(pts[i][0] - pts[i - 1][0]) + Math.abs(pts[i][1] - pts[i - 1][1]);
    segs.push(d);
    total += d;
  }
  let want = f * total;
  for (let i = 0; i < segs.length; i++) {
    if (want <= segs[i] || i === segs.length - 1) {
      const g = segs[i] ? Math.min(1, want / segs[i]) : 0;
      return [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * g, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * g];
    }
    want -= segs[i];
  }
  return pts[pts.length - 1];
}

function positionAt(blocks, m) {
  const i = blocks.findIndex((b) => b.start <= m && m < b.end);
  const b = blocks[i];
  if (b.place !== "walk") return { place: b.place, xy: [loc(b.place).x, loc(b.place).y] };
  let s = i, e = i;
  while (s > 0 && blocks[s - 1].place === "walk") s--;
  while (e < blocks.length - 1 && blocks[e + 1].place === "walk") e++;
  const from = s > 0 ? blocks[s - 1].place : blocks[e].to;
  const to = e < blocks.length - 1 ? blocks[e + 1].place : blocks[e].to;
  const f = (m - blocks[s].start) / (blocks[e].end - blocks[s].start);
  return { place: "walk", xy: pointOnPath(streetPath(from, to), f) };
}

const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attrs, parent) {
  const e = document.createElementNS(SVG, tag);
  for (const [a, v] of Object.entries(attrs)) e.setAttribute(a, v);
  if (parent) parent.appendChild(e);
  return e;
}

function drawMapBase() {
  const map = $("map");
  map.innerHTML = "";
  const ls = Object.values(RUN.world.locations);
  const xs = ls.map((l) => l.x * SX), ys = ls.map((l) => l.y);
  const pad = 3.5;
  map.setAttribute("viewBox", `${Math.min(...xs) - pad * 2} ${Math.min(...ys) - pad} ` +
    `${Math.max(...xs) - Math.min(...xs) + pad * 4} ${Math.max(...ys) - Math.min(...ys) + pad * 2}`);
  svg("path", { class: "street", d: `M ${Math.min(...xs)} ${streetY()} H ${Math.max(...xs)}` }, map);
  for (const l of ls) svg("path", { class: "street", d: `M ${l.x * SX} ${l.y} V ${streetY()}` }, map);
  for (const [id, l] of Object.entries(RUN.world.locations)) {
    const home = l.kind === "home";
    const s = home ? 1.6 : 2.4;
    svg("rect", { x: l.x * SX - s / 2, y: l.y - s / 2, width: s, height: s, rx: 0.3, fill: placeColor(id) }, map);
    // labels go on the side away from the street, so they don't sit on the walkers or on each other
    const north = l.y < streetY();
    if (!home) svg("text", { x: l.x * SX, y: north ? l.y - s / 2 - 0.7 : l.y + s / 2 + 1.6 }, map).textContent = l.name;
  }
  svg("g", { id: "npcs" }, map);
}

function renderTime() {
  const axis = $("hours").getBoundingClientRect().width;
  $("hours").classList.toggle("narrow", axis < 720);
  $("hours").classList.toggle("tiny", axis < 420);
  $("clock").textContent = fmt(t);
  $("time").value = t;
  const tl = $("timeline");
  const track = tl.querySelector(".track");
  if (track) {
    const box = track.getBoundingClientRect(), outer = tl.getBoundingClientRect();
    $("now").style.left = `${box.left - outer.left + (t / DAY) * box.width}px`;
  }
  const g = $("npcs");
  if (!g) return;
  g.innerHTML = "";
  const sched = snaps[k];
  const seen = {};
  RUN.world.villagers.forEach((v, i) => {
    const pos = positionAt(sched[v.id], t);
    let [x, y] = pos.xy;
    if (pos.place !== "walk") {                       // fan out people standing in the same place
      const n = (seen[pos.place] = (seen[pos.place] || 0) + 1) - 1;
      x += (((n % 4) - 1.5) * 1.5) / SX;
      y += Math.floor(n / 4) * 1.3 - 0.6;
    }
    const c = svg("g", { class: "npc", transform: `translate(${(x * SX).toFixed(2)} ${y.toFixed(2)})` }, g);
    svg("circle", { r: 0.8, fill: DOTS[i % DOTS.length], stroke: "#10131a", "stroke-width": 0.12 }, c);
    svg("text", { y: 0.4 }, c).textContent = v.name.replace("Father ", "")[0];
  });
}

// ---------- controls ----------
function stop() { clearInterval(timer); timer = null; $("play").innerHTML = "&#9654; Play day"; }

$("next").onclick = () => { stop(); if (k < RUN.steps.length) { k++; render(); } };
$("reset").onclick = () => { stop(); k = 0; render(); };
$("all").onclick = () => {
  stop();
  timer = setInterval(() => {
    if (k >= RUN.steps.length) return stop();
    k++;
    render();
  }, 110);
};
$("play").onclick = () => {
  if (timer) return stop();
  if (t >= DAY - 1) t = 0;
  $("play").innerHTML = "&#10074;&#10074; Pause";
  timer = setInterval(() => {
    t = Math.min(DAY - 1, t + 3);
    renderTime();
    if (t >= DAY - 1) stop();
  }, 33);
};
$("time").oninput = (e) => { t = +e.target.value; renderTime(); };
$("map").onclick = () => { document.querySelector(".map").classList.toggle("big"); renderTime(); };
window.addEventListener("resize", renderTime);

$("export").onclick = () => {
  const blob = new Blob([JSON.stringify(snaps[k], null, 1)], { type: "application/json" });
  const a = el("a");
  a.href = URL.createObjectURL(blob);
  a.download = `schedules-${RUN.world.town.toLowerCase()}-step${k}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
};

function showError(text, info = false) {
  // a banner across the top, so it never sits next to the previous day's "the day works"
  $("banner-text").textContent = text;
  $("banner").classList.toggle("info", info);
  $("banner").hidden = false;
}
$("banner-close").onclick = () => { $("banner").hidden = true; };

const NEEDS_SERVER = "This needs the local server: run  python -m npcsched serve  and open http://localhost:8000";

async function request(url, options) {
  if (location.protocol === "file:") return showError(NEEDS_SERVER);
  $("banner").hidden = true;
  try {
    const res = await fetch(url, options);
    const data = await res.json();
    if (!res.ok || data.error) return showError(`${data.error || `The server answered ${res.status}.`} (Still showing the previous day.)`);
    load(data);
    if (data.partial) {
      showError(`Checking ${data.partial.checked} of ${data.partial.of} villagers: the others are left out of the place rules ` +
                "(staffing and capacity count only these).", true);
    }
  } catch (err) {
    showError("Can't reach the local server. Is  python -m npcsched serve  still running?");
  }
}

const fetchRun = () => request(`/api/run?${new URLSearchParams({ seed: $("seed").value, drafter: $("drafter").value })}`);
$("new").onclick = () => { stop(); fetchRun(); };
$("import").onclick = () => { if (location.protocol === "file:") return showError(NEEDS_SERVER); $("file").click(); };
$("file").onchange = async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  stop();
  request("/api/repair", { method: "POST", headers: { "Content-Type": "application/json" }, body: await f.text() });
};

if (window.RUN) load(window.RUN);
else fetchRun();
