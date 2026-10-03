"""On-demand 3D Allsolve simulation for one operating point — the core of the app.

User input (weather of an hour + heater/blade settings) -> one Allsolve job:
  3D leading-edge segment (shell | 2 heater mats with a gap | cover | ice), exact ambient temperature and heater power,
  variable sweep over the convection coefficient h of every case:
     5 zones along the blade with the rotor spinning (each zone moves through the air at its own speed)
   + 1 case with the rotor stopped (wind only)
-> temperature field on the ice/blade interface every minute for 20 minutes, for every case.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import allsolve
import numpy as np

from .decision import Turbine, h_cylinder
from .fem import CACHE_DIR, ENV_FILE, Design
from .fem3d import EDGE, SEG_L, _build, _read_vtkhdf

RUNS = CACHE_DIR / "runs"
N_STEPS, EVERY = 120, 6  # 120 implicit-Euler steps over the heating window, a field every 6th step (21 frames)


@dataclass
class SimInput:
    t_amb_c: float = -10.0
    wind: float = 8.0  # hub-height wind [m/s]
    q: float = 3000.0  # heater power density [W/m²]
    ice_mm: float = 10.0
    phi: float = 60.0  # heater coverage ± from the nose [deg]
    gap_cm: float = 2.0  # gap between the two heater mats [cm]
    t_max_min: float = 40.0  # longest heating cycle we simulate [min]

    def key(self) -> str:
        s = json.dumps({k: round(v, 2) for k, v in asdict(self).items()}, sort_keys=True)
        return hashlib.sha1(s.encode()).hexdigest()[:12]


def cases_for(inp: SimInput, turbine: Turbine) -> list[dict]:
    d = 2 * (0.05 + 0.0005 + 0.0015 + inp.ice_mm / 1000)  # iced leading-edge diameter [m]
    out = []
    for z, r in enumerate(turbine.zone_radii()):
        v = turbine.relative_speed(inp.wind, True, r)
        out.append(dict(mode="spinning", zone=z, r=float(r), v_rel=v, h=round(h_cylinder(v, d, inp.t_amb_c), 1)))
    v = turbine.relative_speed(inp.wind, False)
    out.append(dict(mode="stopped", zone=None, r=None, v_rel=v, h=round(h_cylinder(v, d, inp.t_amb_c), 1)))
    return out


def run(inp: SimInput, turbine: Turbine | None = None, progress=lambda stage, msg, pct: None) -> dict:
    """Run (or load) the simulation. Returns the result dict saved in cache/runs/<key>.json/.npz."""
    turbine = turbine or Turbine()
    RUNS.mkdir(parents=True, exist_ok=True)
    key = inp.key()
    if (RUNS / f"{key}.json").exists():
        progress("cached", "Same inputs were simulated before — loading that Allsolve run", 100)
        return load(key)

    cases = cases_for(inp, turbine)
    hs = sorted({c["h"] for c in cases})
    t0 = time.perf_counter()
    el = lambda: f"{time.perf_counter() - t0:.0f} s"

    progress("connect", "Connecting to Allsolve", 2)
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(
        name=f"Blade de-icing {inp.t_amb_c:.1f}°C wind {inp.wind:.1f} m/s q{inp.q:.0f}",
        description=json.dumps(asdict(inp)))
    url = client.get_url(project)
    progress("project", f"Project created — {url}", 5)

    design = Design(t_ice=inp.ice_mm / 1000)
    progress("geometry", "Building 3D geometry: GFRP shell, 2 carbon heater mats, cover laminate, ice", 8)
    t_end = inp.t_max_min * 60
    mesh, sim = _build(project, design, inp.phi, inp.gap_cm / 100, hs=hs, q=inp.q, t_amb_k=inp.t_amb_c + 273.15,
                       t_end=t_end, dt=t_end / N_STEPS, frame_every=EVERY)
    progress("setup", f"Regions, materials, heat-transfer physics, convection for {len(hs)} airflow cases — {el()}", 15)

    mesh.start()
    while mesh.is_running(refresh_delay_s=2):
        progress("mesh", f"Meshing the 3D model in the cloud — {el()}", 25)
    if mesh.get_status() != allsolve.Job.SUCCESS:
        raise RuntimeError(f"Mesh failed: {mesh.get_status()}")
    progress("mesh", f"Mesh ready — {el()}", 35)

    sim.start()
    while sim.is_running(refresh_delay_s=3):
        progress("solve", f"Solving {len(hs)} transient 3D heat-transfer cases ({inp.t_max_min:.0f} min of heating each) — {el()}", 55)
    if sim.get_status() != allsolve.Job.SUCCESS:
        raise RuntimeError(f"Simulation failed: {sim.get_status()}")
    progress("solve", f"Solved — {el()}", 75)

    data = sim.get_output_data(refresh=True)
    labels = [l for l in data.get_step_labels() if l != data.NO_STEP]
    sweep_h = [ov["h_out"][0] for ov in data.get_sweep_step_overrides()]
    jobs = [(si, lab) for si in range(len(sweep_h)) for lab in labels]
    progress("download", f"Downloading {len(jobs)} temperature fields", 78)

    tmp = Path(tempfile.mkdtemp())

    def fetch(job):
        si, lab = job
        with client.in_thread():
            out = tmp / f"{si}_{lab}"
            out.mkdir()
            sim.save_output_field(name="T_iface", output_dir=str(out), sweep_index=si, step_index=data.get_step_index(lab))
            return job, _read_vtkhdf(next(out.glob("*.hdf")))

    fields: dict[tuple[int, str], np.ndarray] = {}
    points = None
    with ThreadPoolExecutor(max_workers=8) as pool:
        for n, ((si, lab), (pts, vals)) in enumerate(pool.map(fetch, jobs)):
            points = pts if points is None else points
            fields[(si, lab)] = vals - 273.15
            if n % 10 == 0:
                progress("download", f"Downloading temperature fields {n + 1}/{len(jobs)} — {el()}", 78 + 20 * n / len(jobs))

    # deduplicate vertices (the export repeats them per triangle)
    uniq, first, inv = np.unique(np.round(points, 6), axis=0, return_index=True, return_inverse=True)
    times = np.array([0.0] + [float(l) for l in labels])
    T = np.zeros((len(cases), len(times), len(uniq)), dtype=np.float32)
    for c, case in enumerate(cases):
        si = sweep_h.index(min(sweep_h, key=lambda h: abs(h - case["h"])))
        T[c, 0] = inp.t_amb_c
        for k, lab in enumerate(labels):
            T[c, k + 1] = fields[(si, lab)][first]

    np.savez_compressed(RUNS / f"{key}.npz", points=uniq.astype(np.float32), tri=inv.reshape(-1, 3).astype(np.int32),
                        times=times, T=T)
    meta = dict(key=key, input=asdict(inp), cases=cases, project_url=url, wall_time_s=round(time.perf_counter() - t0),
                n_points=int(len(uniq)), n_triangles=int(len(inv) // 3), created=time.strftime("%Y-%m-%d %H:%M"))
    (RUNS / f"{key}.json").write_text(json.dumps(meta))
    progress("done", f"Done in {el()}", 100)
    return load(key)


def load(key: str) -> dict:
    meta = json.loads((RUNS / f"{key}.json").read_text())
    with np.load(RUNS / f"{key}.npz") as d:
        meta.update(points=d["points"], tri=d["tri"], times=d["times"], T=d["T"])
    return meta


def analyse(res: dict, turbine: Turbine) -> dict:
    """Per-case release times, gap state and heater energy."""
    p, inp = res["points"], res["input"]
    ang = np.degrees(np.arctan2(p[:, 1], -p[:, 0]))
    z = p[:, 2]
    gap = inp["gap_cm"] / 100
    over = np.abs(ang) <= inp["phi"] - 1
    mats = over & (z > EDGE) & (z < SEG_L - EDGE) & (np.abs(z - SEG_L / 2) > gap / 2)
    in_gap = over & (np.abs(z - SEG_L / 2) < gap / 2 - 1e-3)
    times = res["times"]
    out = []
    heated = mats | in_gap  # the ice sheet only comes off when it is free over the mats AND over the gap between them
    for c, case in enumerate(res["cases"]):
        T = res["T"][c]
        rel = (T[:, heated] >= 0).mean(axis=1)
        k = np.argmax(rel >= 0.995)
        t_rel = None
        if rel[k] >= 0.995:  # interpolate within the frame interval
            t_rel = float(times[k]) if k == 0 else float(times[k - 1] + (times[k] - times[k - 1]) * (0.995 - rel[k - 1]) / max(rel[k] - rel[k - 1], 1e-9))
        out.append(dict(case, released=rel.round(4).tolist(), t_release=t_rel,
                        gap_min_end=float(T[-1, in_gap].min()) if in_gap.any() else None,
                        gap_clear_end=float((T[-1, in_gap] >= 0).mean()) if in_gap.any() else 1.0,
                        mean_mats=T[:, mats].mean(axis=1).round(2).tolist(),
                        cold=np.percentile(T[:, heated], 1, axis=1).round(2).tolist()))  # coldest 1 % of the heated area
    spin = [c for c in out if c["mode"] == "spinning"]
    stop = next(c for c in out if c["mode"] == "stopped")
    q, zone_a = inp["q"], turbine.zone_area
    e_spin = None if any(c["t_release"] is None for c in spin) else sum(q * zone_a * c["t_release"] for c in spin) / 3.6e6
    e_stop = None if stop["t_release"] is None else q * turbine.heated_area * stop["t_release"] / 3.6e6
    return dict(cases=out, masks=dict(mats=mats, gap=in_gap, over=over), e_spin=e_spin, e_stop=e_stop,
                t_spin=None if e_spin is None else max(c["t_release"] for c in spin), t_stop=stop["t_release"])
