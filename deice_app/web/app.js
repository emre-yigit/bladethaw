import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const $ = (id) => document.getElementById(id);
const state = { place: null, hours: [], sel: null, run: null, viewMode: "spinning", zone: 4, t: 0, playing: false, tMaxSel: 40 };
const tMax = () => state.run?.meta.input.t_max_min ?? 20;

// ---------------------------------------------------------------- colour scale (°C), shared by both 3D views
// sharp edge at 0 °C: anything below is blue (ice bonded), anything above is warm (ice can go)
const STOPS = [[-10, [30, 58, 138]], [-5, [37, 99, 235]], [-0.01, [147, 197, 253]], [0.01, [253, 224, 71]], [5, [249, 115, 22]], [10, [185, 28, 28]]];
function tempColor(t, out, o = 0) {
  if (t <= STOPS[0][0]) t = STOPS[0][0];
  if (t >= STOPS[STOPS.length - 1][0]) t = STOPS[STOPS.length - 1][0];
  let k = 0;
  while (k < STOPS.length - 2 && t > STOPS[k + 1][0]) k++;
  const [t0, c0] = STOPS[k], [t1, c1] = STOPS[k + 1];
  const w = (t - t0) / (t1 - t0);
  out[o] = (c0[0] + (c1[0] - c0[0]) * w) / 255;
  out[o + 1] = (c0[1] + (c1[1] - c0[1]) * w) / 255;
  out[o + 2] = (c0[2] + (c1[2] - c0[2]) * w) / 255;
  return out;
}

// ---------------------------------------------------------------- inputs
const fmt = {
  q: (v) => `${v} W/m²`, ice: (v) => { const m = document.getElementById("m-ice"); if (m) m.textContent = v; return `${v} mm`; }, phi: (v) => `±${v}°`, gap: (v) => `${(+v).toFixed(1)} cm`,
  loss: (v) => `${v} %`, price: (v) => `${v} €/MWh`,
};
for (const id of Object.keys(fmt)) {
  const el = $(id), o = $(`${id}-o`);
  const upd = () => (o.textContent = fmt[id](el.value));
  el.addEventListener("input", upd);
  upd();
}
$("price").addEventListener("change", () => loadWeather());
$("loss").addEventListener("change", () => state.run && loadRun(state.run.key));

function toggle(groupId, onChange) {
  const g = $(groupId);
  g.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    [...g.children].forEach((x) => x.classList.toggle("on", x === b));
    onChange(b.dataset.v);
  });
}
toggle("tmax", (v) => { state.tMaxSel = +v; });
toggle("view-mode", (v) => { state.viewMode = v; renderZones(); refreshViews(); });

function setPlace(p, day) {
  state.place = p;
  $("place").value = `${p.name}${p.region ? ", " + p.region : ""}, ${p.country}`;
  if (day) $("day").value = day;
  $("place-list").classList.add("hidden");
  loadWeather();
}

let geoTimer;
$("place").addEventListener("input", () => {
  clearTimeout(geoTimer);
  const q = $("place").value.trim();
  if (q.length < 2) return $("place-list").classList.add("hidden");
  geoTimer = setTimeout(async () => {
    const res = await (await fetch(`/api/geocode?q=${encodeURIComponent(q)}`)).json();
    const ul = $("place-list");
    ul.innerHTML = res.map((p, i) => `<li data-i="${i}">${p.name}<span class="muted"> · ${p.region} · ${p.country}</span></li>`).join("") || `<li class="muted">no match</li>`;
    ul.classList.remove("hidden");
    ul.querySelectorAll("li[data-i]").forEach((li) => li.addEventListener("click", () => setPlace(res[+li.dataset.i])));
  }, 300);
});

async function init() {
  const ex = await (await fetch("/api/examples")).json();
  $("examples").innerHTML = '<span class="muted">Real icing events:</span>' + ex.map((e, i) =>
    `<button data-i="${i}">${e.name} · ${new Date(e.day).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })} — ${e.why}</button>`).join("");
  $("examples").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => setPlace(ex[+b.dataset.i], ex[+b.dataset.i].day)));
  $("day").addEventListener("change", () => state.place && loadWeather());
  $("run").addEventListener("click", simulate);
  setPlace(ex[0], ex[0].day);
  loadRecent();
}

// ---------------------------------------------------------------- forecast
let fChart;
async function loadWeather() {
  const p = state.place;
  const q = new URLSearchParams({ lat: p.lat, lon: p.lon, cc: p.cc, day: $("day").value, price: $("price").value });
  $("src").textContent = "loading weather and prices…";
  const w = await (await fetch(`/api/weather?${q}`)).json();
  state.hours = w.hours;
  state.sel = w.suggested ?? state.hours.findIndex((h) => h.icing) ?? 0;
  if (state.sel < 0) state.sel = 0;
  $("src").textContent = `${w.weather_source} · ${w.n_icing} icing hours`;
  state.priceSource = w.price_source;
  const flat = w.price_source.includes("flat price used");
  $("price-auto").classList.toggle("flat", flat);
  $("price-fallback").open = flat;
  drawForecast();
  showHour(w.suggested !== null);
}

function drawForecast() {
  const H = state.hours;
  const data = {
    labels: H.map((h) => h.label),
    datasets: [
      { type: "line", label: "Temperature at hub [°C]", data: H.map((h) => h.t_hub), borderColor: "#dc2626", backgroundColor: "#dc2626",
        yAxisID: "y", tension: 0.3, pointRadius: H.map((_, i) => (i === state.sel ? 6 : 0)), pointBackgroundColor: "#4f46e5", order: 1 },
      { type: "line", label: "Wind at hub [m/s]", data: H.map((h) => h.wind), borderColor: "#94a3b8", borderDash: [4, 4],
        yAxisID: "y1", pointRadius: 0, tension: 0.3, order: 2 },
      { type: "bar", label: "Icing conditions", data: H.map((h) => (h.icing ? 1 : 0)), backgroundColor: "rgba(96,165,250,.35)",
        yAxisID: "yb", barPercentage: 1, categoryPercentage: 1, order: 4 },
      { type: "bar", label: "Selected hour", data: H.map((_, i) => (i === state.sel ? 1 : 0)), backgroundColor: "rgba(79,70,229,.35)",
        yAxisID: "yb", barPercentage: 1, categoryPercentage: 1, order: 3 },
    ],
  };
  const options = {
    responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
    onClick: (_, els) => { if (els.length) { state.sel = els[0].index; drawForecast(); showHour(false); } },
    plugins: { legend: { labels: { boxWidth: 12, font: { size: 11 } } } },
    scales: { y: { title: { display: true, text: "°C" } }, y1: { position: "right", grid: { display: false }, title: { display: true, text: "m/s" } },
              yb: { display: false, min: 0, max: 1 }, x: { ticks: { maxTicksLimit: 16, font: { size: 10 } } } },
  };
  if (fChart) fChart.destroy();
  fChart = new Chart($("forecast"), { data, options });
}

function cleanHours(i) {
  let n = 0;
  for (let j = i; j < state.hours.length && !state.hours[j].icing; j++) n++;
  return n;
}

function showHour(suggested) {
  const h = state.hours[state.sel];
  const flat = (state.priceSource || "").includes("flat price used");
  $("price-auto").innerHTML = flat
    ? `Electricity price: <b>${h.price} €/MWh</b> — ${state.priceSource}`
    : `Electricity price at ${h.label}: <b>${h.price} €/MWh</b><br><span class="muted">fetched automatically — ${state.priceSource}</span>`;
  const ch = cleanHours(state.sel);
  $("hour-info").innerHTML = h.icing
    ? `<b>${h.day} ${h.label}</b> · ${h.t_hub} °C · wind ${h.wind} m/s · <b>icing right now</b> — new ice would form again; pick an hour after the blue band.`
    : `<b>${h.day} ${h.label}</b> · ${h.t_hub} °C · wind ${h.wind} m/s · ${h.price} €/MWh · turbine could make ${h.p_clean} MW with clean blades ·
       ${ch} dry hours until the next icing ${suggested ? "· <b>suggested: first hour after icing ended</b>" : ""}`;
}

// ---------------------------------------------------------------- run
const STAGES = [["connect", "Connect to Allsolve"], ["project", "Create project"], ["geometry", "Build 3D geometry"],
  ["setup", "Regions · materials · physics · outputs"], ["mesh", "Mesh in the cloud"], ["solve", "Solve the transient cases"],
  ["download", "Download temperature fields"], ["done", "Done"]];

async function simulate() {
  const h = state.hours[state.sel];
  const body = { t_amb_c: h.t_hub, wind: h.wind, q: +$("q").value, ice_mm: +$("ice").value, phi: +$("phi").value, gap_cm: +$("gap").value,
    t_max_min: state.tMaxSel };
  $("run").disabled = true;
  $("progress-card").classList.remove("hidden");
  $("proj-link").textContent = "";
  const { job, key } = await (await fetch("/api/simulate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
  const t0 = Date.now();
  while (true) {
    const j = await (await fetch(`/api/jobs/${job}`)).json();
    $("bar").style.width = `${j.pct}%`;
    const seen = new Map(j.log.map((l) => [l.stage, l.msg]));
    const cur = j.status;
    let passed = true;
    if (seen.has("cached")) {
      $("bar").style.width = "100%";
      $("steps").innerHTML = `<li class="done">These exact inputs were already simulated in Allsolve — showing that run (no new cloud job needed).</li>`;
      if (j.status === "done") { await loadRun(j.key || key); break; }
      await new Promise((r) => setTimeout(r, 500));
      continue;
    }
    $("steps").innerHTML = STAGES.map(([k, label]) => {
      if (cur === "cached") return "";
      const isCur = k === cur;
      if (isCur) passed = false;
      const cls = isCur && cur !== "done" ? "active" : seen.has(k) && (passed || cur === "done") ? "done" : "";
      const msg = seen.get(k);
      if (k === "project" && msg) { const url = msg.split("— ")[1]; $("proj-link").href = url; $("proj-link").textContent = "open project in Allsolve ↗ (results: Simulations → 3D de-icing → T_iface)"; }
      return `<li class="${cls}">${label}${msg && k !== "project" ? ` <span class="muted">— ${msg}</span>` : ""}</li>`;
    }).join("") || `<li class="done">${j.log.at(-1)?.msg ?? ""}</li>`;
    if (j.status === "done") { await loadRun(j.key || key); break; }
    if (j.status === "error") { $("steps").innerHTML += `<li style="color:#b91c1c">Error: ${j.error}</li>`; break; }
    if (Date.now() - t0 > 15 * 60e3) break;
    await new Promise((r) => setTimeout(r, 1000));
  }
  $("run").disabled = false;
  loadRecent();
}

async function loadRecent() {
  const runs = await (await fetch("/api/runs")).json();
  $("recent-wrap").classList.toggle("hidden", !runs.length);
  $("recent").innerHTML = runs.slice(0, 6).map((r) => {
    const i = r.input;
    return `<li data-k="${r.key}">${i.t_amb_c} °C · ${i.wind} m/s · ${i.q} W/m² · ice ${i.ice_mm} mm · gap ${i.gap_cm} cm · ${i.t_max_min ?? 20} min</li>`;
  }).join("");
  $("recent").querySelectorAll("li").forEach((li) => li.addEventListener("click", () => loadRun(li.dataset.k)));
}

// ---------------------------------------------------------------- results
async function loadRun(key) {
  const h = state.hours[state.sel] || {};
  const dry = state.hours.slice(state.sel, state.sel + cleanHours(state.sel));
  const q = new URLSearchParams({ p_series: dry.map((x) => x.p_clean).join(","),
    price_series: dry.map((x) => x.price).join(","), loss: $("loss").value / 100 });
  const meta = await (await fetch(`/api/runs/${key}?${q}`)).json();
  const [pts, tri, T, masks] = await Promise.all(["points", "tri", "T", "masks"].map((n) => fetch(`/api/runs/${key}/${n}.bin`).then((r) => r.arrayBuffer())));
  state.run = { key, meta, pts: new Float32Array(pts), tri: new Uint32Array(tri), T: new Int16Array(T), masks: new Uint8Array(masks) };
  state.zone = 4;
  $("result-card").classList.remove("hidden");
  renderDecision();
  renderZones();
  buildSegment();
  buildRotor();
  drawReleased();
  renderDetails();
  // open at the moment the ice is gone in the selected view (or the end)
  $("time").max = tMax();
  setTime(firstRelease() ?? tMax());
  $("result-card").scrollIntoView({ behavior: "smooth", block: "start" });
}

const minutes = (s) => (s == null ? `not within ${tMax()} min` : `${(s / 60).toFixed(1)} min`);
function caseIndex() {
  const C = state.run.meta.cases;
  return state.viewMode === "stopped" ? C.findIndex((c) => c.mode === "stopped") : C.findIndex((c) => c.mode === "spinning" && c.zone === state.zone);
}
function firstRelease() {
  const C = state.run.meta.cases;
  const sel = state.viewMode === "stopped" ? C.filter((c) => c.mode === "stopped") : C.filter((c) => c.mode === "spinning");
  if (sel.some((c) => c.t_release == null)) return null;
  return Math.max(...sel.map((c) => c.t_release)) / 60;
}

function renderDecision() {
  const { meta } = state.run;
  const d = meta.decision, C = meta.cases;
  const spin = C.filter((c) => c.mode === "spinning"), stop = C.find((c) => c.mode === "stopped");
  const gapSpin = Math.min(...spin.map((c) => c.gap_clear_end));  // the slowest zone decides
  const o = Object.fromEntries(d.options.map((x) => [x.mode, x]));
  const el = $("decision");
  if (d.best) {
    const b = o[d.best];
    el.className = "go";
    el.innerHTML = `<h2>${d.best === "stopped" ? "Stop the rotor and heat" : "Heat while the rotor keeps turning"} for ${b.minutes} min</h2>
      <div>Uses ${b.heater_kwh} kWh of heater energy and wins back about <b>${b.gain_mwh} MWh</b> before the next icing
      (${d.clean_hours} h, ${d.price} €/MWh) — net <b>${b.net_eur >= 0 ? "+" : ""}${b.net_eur} €</b>.
      ${d.best === "stopped" && o.spinning.feasible ? `Spinning would also work but takes ${o.spinning.minutes} min and ${o.spinning.heater_kwh} kWh.` : ""}
      ${d.best === "stopped" && !o.spinning.feasible ? "While spinning, the blade moves too fast through the cold air — the gap between the heater mats stays frozen and keeps the ice sheet attached." : ""}</div>`;
  } else {
    el.className = "no";
    const why = !o.spinning.feasible && !o.stopped.feasible ? `The heater cannot free the ice within ${tMax()} minutes in these conditions — more heater power, a longer cycle or milder weather is needed.`
      : d.clean_hours === 0 ? "Icing is still going on — the blade would ice up again right away." : "Heating costs more than the production it would win back before the next icing.";
    el.innerHTML = `<h2>Do not heat now</h2><div>${why}</div>`;
  }
  const tile = (mode, title, c) => {
    const x = o[mode];
    const gap = mode === "stopped" ? stop.gap_clear_end : gapSpin;
    return `<div class="tile ${d.best === mode ? "best" : ""}"><h4>${title}</h4>
      <div class="big">${x.feasible ? `${x.minutes} min` : `ice still on after ${tMax()} min`}</div>
      <div class="row"><span>Heater energy</span><b>${x.feasible ? `${x.heater_kwh} kWh` : "—"}</b></div>
      <div class="row"><span>Production lost while heating</span><b>${x.feasible ? (mode === "spinning" ? "none (keeps running)" : `${x.stop_loss_mwh} MWh`) : "—"}</b></div>
      <div class="row"><span>Strip between the two heater mats after ${tMax()} min</span><b style="color:${gap < 0.95 ? "#b91c1c" : "#15803d"}">${gap < 0.95 ? `still frozen — only ${Math.round(gap * 100)} % thawed` : "thawed"}</b></div>
      <div class="row"><span>Airspeed over the blade</span><b>${c}</b></div></div>`;
  };
  $("tiles").innerHTML = tile("spinning", "Rotor spinning", `${Math.round(spin[0].v_rel)}–${Math.round(spin.at(-1).v_rel)} m/s root→tip`)
    + tile("stopped", "Rotor stopped", `${Math.round(stop.v_rel)} m/s (wind only)`);
}

function renderZones() {
  if (!state.run) return;
  const spin = state.run.meta.cases.filter((c) => c.mode === "spinning");
  $("zones").innerHTML = spin.map((c) => `<button data-z="${c.zone}" class="${c.zone === state.zone ? "on" : ""}" ${state.viewMode === "stopped" ? "disabled" : ""}>
    ${c.zone === 0 ? "Root" : c.zone === spin.length - 1 ? "Tip" : "Zone " + (c.zone + 1)} · ${Math.round(c.v_rel)} m/s · ${minutes(c.t_release)}</button>`).join("");
  $("zones").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { state.zone = +b.dataset.z; renderZones(); refreshViews(); }));
  const c = state.run.meta.cases[caseIndex()];
  $("seg-title").textContent = state.viewMode === "stopped"
    ? `Leading-edge segment, rotor stopped (${c.v_rel.toFixed(0)} m/s wind) — Allsolve 3D field`
    : `Leading-edge segment at r/R = ${c.r.toFixed(2)} (${c.v_rel.toFixed(0)} m/s) — Allsolve 3D field`;
}

// ---------------------------------------------------------------- 3D: segment
let seg = null;
function makeView(container, cam) {
  container.innerHTML = "";
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(window.devicePixelRatio);
  renderer.setSize(container.clientWidth, container.clientHeight);
  container.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, container.clientWidth / container.clientHeight, 0.1, 500);
  camera.position.set(...cam.pos);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(...cam.target);
  controls.update();
  scene.add(new THREE.AmbientLight(0xffffff, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 1.4);
  sun.position.set(-3, 6, 5);
  scene.add(sun);
  return { renderer, scene, camera, controls };
}

function buildSegment() {
  const { pts, tri, meta } = state.run;
  const n = pts.length / 3, S = 10, L = meta.seg.L, R = meta.seg.R, grow = (R + meta.seg.ice_mm / 1000) / R;
  const pos = new Float32Array(n * 3), posIce = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) {
    const x = pts[3 * i], y = pts[3 * i + 1], z = pts[3 * i + 2];
    pos.set([(z - L / 2) * S, -x * S, y * S], 3 * i);
    posIce.set([(z - L / 2) * S, -x * grow * S, y * grow * S], 3 * i);
  }
  const v = makeView($("seg3d"), { pos: [-3.2, 3.0, 4.6], target: [0, 0.2, 0] });
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  g.setIndex(new THREE.BufferAttribute(tri, 1));
  g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(n * 3), 3));
  g.computeVertexNormals();
  const surf = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
  const gi = new THREE.BufferGeometry();
  gi.setAttribute("position", new THREE.BufferAttribute(posIce, 3));
  gi.setIndex(new THREE.BufferAttribute(tri, 1));
  gi.setAttribute("color", new THREE.BufferAttribute(new Float32Array(n * 4), 4));
  gi.computeVertexNormals();
  const ice = new THREE.Mesh(gi, new THREE.MeshLambertMaterial({ vertexColors: true, transparent: true, depthWrite: false, side: THREE.DoubleSide }));
  v.scene.add(surf, ice);
  seg = { ...v, surf, ice, n };
}

// ---------------------------------------------------------------- 3D: rotor
let rotor = null;
function buildRotor() {
  const v = makeView($("rotor3d"), { pos: [0, 10.5, 25], target: [0, 10, 0] });
  const mat = (c, o = {}) => new THREE.MeshLambertMaterial({ color: c, ...o });
  const tower = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.4, 12, 24), mat(0xcbd5e1));
  tower.position.y = 6;
  const nacelle = new THREE.Mesh(new THREE.BoxGeometry(1.0, 0.8, 1.8), mat(0xe2e8f0));
  nacelle.position.set(0, 12, -0.5);
  const ground = new THREE.Mesh(new THREE.CircleGeometry(14, 48), mat(0xe5e7eb));
  ground.rotation.x = -Math.PI / 2;
  v.scene.add(tower, nacelle, ground);
  const hub = new THREE.Group();
  hub.position.set(0, 12, 0.6);
  hub.add(new THREE.Mesh(new THREE.SphereGeometry(0.45, 24, 16), mat(0xf1f5f9)));
  const Lb = 7.5, nz = 5, r0 = 1 - 25 / 75, zones = [];
  const chord = (r) => 0.95 - 0.6 * r;  // r = fraction of blade length
  for (let b = 0; b < 3; b++) {
    const arm = new THREE.Group();
    arm.rotation.z = (b * 2 * Math.PI) / 3;
    const inner = new THREE.Mesh(new THREE.BoxGeometry(chord(0.3), (r0 - 0.05) * Lb, 0.1), mat(0xd1d5db));
    inner.position.y = ((r0 + 0.05) / 2) * Lb;
    arm.add(inner);
    for (let z = 0; z < nz; z++) {
      const a = r0 + (z * (1 - r0)) / nz, e = r0 + ((z + 1) * (1 - r0)) / nz, len = (e - a) * Lb;
      const m = new THREE.Mesh(new THREE.BoxGeometry(chord((a + e) / 2), len * 0.97, 0.12), mat(0x93c5fd));
      m.position.y = ((a + e) / 2) * Lb;
      m.userData.zone = z;
      const iceM = new THREE.Mesh(new THREE.BoxGeometry(chord((a + e) / 2) + 0.12, len * 0.97, 0.2), mat(0xffffff, { transparent: true, opacity: 0.5, depthWrite: false }));
      iceM.position.copy(m.position);
      arm.add(m, iceM);
      zones.push({ mesh: m, ice: iceM, zone: z });
    }
    hub.add(arm);
  }
  v.scene.add(hub);
  const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
  v.renderer.domElement.addEventListener("click", (ev) => {
    if (state.viewMode !== "spinning") return;
    const r = v.renderer.domElement.getBoundingClientRect();
    mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(mouse, v.camera);
    const hit = ray.intersectObjects(zones.map((z) => z.mesh))[0];
    if (hit) { state.zone = hit.object.userData.zone; renderZones(); refreshViews(); }
  });
  rotor = { ...v, hub, zones };
}

// ---------------------------------------------------------------- time + colouring
function interp(arr, k, w) { return arr[k] + (arr[Math.min(k + 1, arr.length - 1)] - arr[k]) * w; }
function frameOf(tmin) {
  const ts = state.run.meta.times, t = tmin * 60;
  let k = 0;
  while (k < ts.length - 2 && ts[k + 1] <= t) k++;
  const w = Math.min(1, Math.max(0, (t - ts[k]) / (ts[k + 1] - ts[k])));
  return [k, w];
}

function refreshViews() {
  if (!state.run || !seg) return;
  const { T, meta, masks } = state.run, n = seg.n, F = meta.times.length;
  const [k, w] = frameOf(state.t);
  const c = caseIndex();
  const base0 = (c * F + k) * n, base1 = (c * F + Math.min(k + 1, F - 1)) * n;
  const col = seg.surf.geometry.attributes.color.array, iceCol = seg.ice.geometry.attributes.color.array;
  for (let i = 0; i < n; i++) {
    const t = (T[base0 + i] + (T[base1 + i] - T[base0 + i]) * w) / 10;
    tempColor(t, col, 3 * i);
    iceCol[4 * i] = iceCol[4 * i + 1] = iceCol[4 * i + 2] = 0.95;
    iceCol[4 * i + 3] = t < 0 ? 0.55 : 0.0;
  }
  seg.surf.geometry.attributes.color.needsUpdate = true;
  seg.ice.geometry.attributes.color.needsUpdate = true;
  // rotor: every zone coloured with the coldest 1 % of its heated area (so a frozen gap shows), ice opacity = share still attached
  const C = meta.cases, tmp = [0, 0, 0];
  for (const z of rotor.zones) {
    const cc = state.viewMode === "stopped" ? C.find((x) => x.mode === "stopped") : C.find((x) => x.mode === "spinning" && x.zone === z.zone);
    tempColor(interp(cc.cold, k, w), tmp);
    z.mesh.material.color.setRGB(tmp[0], tmp[1], tmp[2]);
    z.ice.material.opacity = 0.75 * (1 - interp(cc.released, k, w));
    z.mesh.material.emissive?.setHex(state.viewMode === "spinning" && z.zone === state.zone ? 0x222244 : 0x000000);
  }
  $("time-o").textContent = `${state.t.toFixed(1)} min heating`;
}

function setTime(m) { state.t = Math.min(tMax(), Math.max(0, m)); $("time").value = state.t; refreshViews(); }
$("time").addEventListener("input", (e) => { state.playing = false; $("play").textContent = "▶"; setTime(+e.target.value); });
$("play").addEventListener("click", () => {
  state.playing = !state.playing;
  $("play").textContent = state.playing ? "❚❚" : "▶";
  if (state.playing && state.t >= tMax() - 0.1) setTime(0);
});

let last = performance.now();
function loop(now) {
  const dt = (now - last) / 1000;
  last = now;
  if (state.playing) { setTime(state.t + dt * tMax() / 12); if (state.t >= tMax()) { state.playing = false; $("play").textContent = "▶"; } }
  if (rotor && state.viewMode === "spinning") rotor.hub.rotation.z -= dt * 0.6;
  for (const v of [seg, rotor]) if (v) { v.controls.update(); v.renderer.render(v.scene, v.camera); }
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);
window.addEventListener("resize", () => {
  for (const [v, id] of [[seg, "seg3d"], [rotor, "rotor3d"]]) if (v) {
    const el = $(id);
    v.renderer.setSize(el.clientWidth, el.clientHeight);
    v.camera.aspect = el.clientWidth / el.clientHeight;
    v.camera.updateProjectionMatrix();
  }
});

// ---------------------------------------------------------------- released chart + details
let rChart;
function drawReleased() {
  const { meta } = state.run, times = meta.times.map((t) => t / 60);
  const pal = ["#1d4ed8", "#2563eb", "#7c3aed", "#db2777", "#dc2626"];
  const ds = meta.cases.map((c) => ({
    label: c.mode === "stopped" ? "Rotor stopped" : `Spinning, r/R ${c.r.toFixed(2)} (${Math.round(c.v_rel)} m/s)`,
    data: c.released.map((v, i) => ({ x: times[i], y: v * 100 })),
    borderColor: c.mode === "stopped" ? "#15803d" : pal[c.zone], borderWidth: c.mode === "stopped" ? 3 : 2,
    borderDash: c.mode === "stopped" ? [6, 4] : [], pointRadius: 0, tension: 0.2,
  }));
  if (rChart) rChart.destroy();
  rChart = new Chart($("released"), {
    type: "line", data: { datasets: ds },
    options: { responsive: true, maintainAspectRatio: false, plugins: { title: { display: true, text: "Share of the heated area (both mats + the gap between them) where the ice has let go" },
      legend: { labels: { boxWidth: 12, font: { size: 11 } } } },
      scales: { x: { type: "linear", title: { display: true, text: "minutes of heating" }, max: tMax() }, y: { min: 0, max: 100, title: { display: true, text: "%" } } } },
  });
}

function renderDetails() {
  const m = state.run.meta, i = m.input;
  $("details-body").innerHTML = `
    <p>One Allsolve job, created from your inputs (<a href="${m.project_url}" target="_blank">open the project in Allsolve ↗</a> — the link opens the
    geometry; the temperature fields are under <i>Simulations → 3D de-icing → Results → T_iface</i>, one sweep step per case),
    ${m.created}, ${m.wall_time_s} s in the cloud including meshing and downloading ${m.cases.length} × ${m.times.length - 1} temperature fields.</p>
    <p><b>Model:</b> 3D, 40 cm of blade leading edge (radius 5 cm): GFRP shell 6 mm · two carbon heater mats 0.5 mm covering ±${i.phi}° of the nose
    with a ${i.gap_cm} cm gap · cover laminate 1.5 mm · ${i.ice_mm} mm of ice. Transient heat conduction for ${i.t_max_min ?? 20} minutes, heater at ${i.q} W/m²,
    outdoor air ${i.t_amb_c} °C. Interface mesh: ${m.n_tri.toLocaleString()} triangles.</p>
    <p><b>Airflow:</b> the leading edge is cooled by convection; the coefficient h comes from the air speed the blade actually sees
    (cylinder in cross-flow correlation). Each zone along a spinning blade moves at a different speed, so each is its own case:</p>
    <table><tr><th>case</th><th>air speed</th><th>h [W/m²K]</th><th>ice free after</th><th>gap ice-free / coldest point at the end</th></tr>
    ${m.cases.map((c) => `<tr><td>${c.mode === "stopped" ? "rotor stopped" : `spinning, r/R ${c.r.toFixed(2)}`}</td><td>${c.v_rel.toFixed(0)} m/s</td>
      <td>${c.h}</td><td>${minutes(c.t_release)}</td><td>${Math.round(c.gap_clear_end * 100)} % / ${c.gap_min_end.toFixed(1)} °C</td></tr>`).join("")}</table>
    <p class="muted">The ice sheet counts as released when the ice/blade interface is above 0 °C over the heater mats <b>and</b> the gap between them (99.5 % of that area). Not modelled: melting inside the ice, ice-throw
    mechanics, the real airfoil shape. The rotor picture is schematic; its colours are the mean of each zone's simulated field.</p>`;
}

init();
