"""Anti-icing model: steady-state 2D leading edge WITHOUT ice, heater on, surface exposed to the airflow.

Question answered: what heater power keeps the whole surface over the heater at >= 0 °C ("running wet")
for a given ambient temperature and effective h? The problem is linear, so one static sweep over
(phi, h) at q_ref gives  q_needed = q_ref * (T_target - T_amb) / min(dT_surface over heated arc).

The surface temperature is exported as a field (no geometric sectors needed) and the minimum over the
heated arc is taken in Python.
"""

from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path

import allsolve
import h5py
import numpy as np

from .fem import CACHE_DIR, ENV_FILE, Q_REF, T_REF_K, Design, SweepSpec


def _build(project: allsolve.Project, d: Design, spec: SweepSpec):
    project.create_variables([
        ("R", d.r_le, "Leading-edge radius [m]"), ("ts", d.t_shell, "GFRP shell [m]"),
        ("th", d.t_heater, "Heater mat [m]"), ("tc", d.t_cover, "Cover laminate [m]"),
        ("phi", spec.phis[0], "Heater half-angle [deg]"), ("q_heat", Q_REF, "Heater power [W/m2]"),
        ("h_out", spec.hs[0], "Effective h incl. droplet impingement [W/m2K]"), ("T_amb", T_REF_K, "Ambient [K]"),
    ])
    gb = project.geometry_builder()

    def disk(name, r_in, r_out, a1, a2):
        gb.add_disk(name=name, position=(0, 0), radius=r_out, inner_radius=r_in, angle1=a1, angle2=a2)

    disk("shell", "R-ts", "R", 90, 270)
    disk("heater", "R", "R+th", "180-phi", "180+phi")
    disk("layer_a", "R", "R+th", 90, "180-phi")
    disk("layer_b", "R", "R+th", "180+phi", 270)
    disk("cover", "R+th", "R+th+tc", 90, 270)
    gb.build(print_logs=False, on_error=allsolve.OnError.RAISE)

    SURF, CURVE = allsolve.Region.SURFACE, allsolve.Region.CURVE
    Op = allsolve.RegionOperation
    comp = project.create_region_computed

    def rule(n):
        return project.create_region_rule(name=n, entity_type=SURF, attribute_path=[("name", n)])

    shell, heater, cover = rule("shell"), rule("heater"), rule("cover")
    layers = comp(name="layers", entity_type=SURF, operation=Op.UNION, source_regions=[rule("layer_a"), rule("layer_b")])
    inner = comp(name="inner", entity_type=SURF, operation=Op.UNION, source_regions=[shell, heater, layers])
    cover_b = comp(name="cover_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[cover])
    inner_b = comp(name="inner_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[inner])
    outer = comp(name="outer", entity_type=CURVE, operation=Op.DIFFERENCE, source_regions=[cover_b, inner_b])

    mat = project.create_material
    gfrp = dict(density=1900, heat_capacity=1000, thermal_conductivity=0.35)
    mat(name="GFRP shell", target_region=shell, **gfrp)
    mat(name="GFRP layer", target_region=layers, **gfrp)
    mat(name="Cover laminate", target_region=cover, **gfrp)
    mat(name="Carbon heater mat", target_region=heater, density=1600, heat_capacity=800, thermal_conductivity=5)

    heat = project.get_default_physics_set().add_physics(allsolve.Physics.HeatTransfer())
    heat.add_interactions([
        allsolve.Interaction.HeatTransferHeatSource(name="Heater", target=heater, heat_source_power_density="q_heat/th"),
        allsolve.Interaction.HeatTransferConvection(
            name="Wet airflow", target=outer,
            heat_transfer_convection_heat_transfer_coefficient="h_out",
            heat_transfer_convection_fluid_temperature="T_amb"),
    ])
    sweep = project.create_variable_overrides(
        name="phi x h", sweep_type=allsolve.SweepType.CARTESIAN_PRODUCT,
        overrides=[("phi", spec.phis), ("h_out", spec.hs)],
    )
    mesh = project.create_mesh(allsolve.MeshSettings(name="mesh", max_run_time_minutes=15, variable_overrides=[sweep]))
    sim = project.create_simulation_static(
        name="anti-icing steady state", description=f"q={Q_REF} W/m2", max_run_time_minutes=20,
        mesh=mesh, variable_overrides=sweep,
    )
    sim.add_outputs([allsolve.Output.FieldOutput(name="T_surface", expression="T", target=outer)])
    sim.save()
    return mesh, sweep, sim


def _read_points(path: Path) -> tuple[np.ndarray, np.ndarray]:
    with h5py.File(path, "r") as f:
        g = f["VTKHDF"]
        return g["Points"][:], g["PointData"]["T"][:]


def build_anti_surface(design: Design | None = None, spec: SweepSpec | None = None, log=print) -> Path:
    design, spec = design or Design(), spec or SweepSpec()
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(name="Anti-icing steady state", description="Ice-free heated leading edge", dimension=2)
    url = client.get_url(project)
    log(f"Project: {url}")
    t0 = time.perf_counter()
    mesh, sweep, sim = _build(project, design, spec)
    mesh.get_override(sweep).run(print_logs=False, on_error=allsolve.OnError.STRICT)
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    log(f"Solved {len(spec.phis) * len(spec.hs)} static cases in {time.perf_counter() - t0:.0f} s; downloading fields…")

    data = sim.get_output_data(refresh=True)
    r_outer = design.r_le + design.t_heater + design.t_cover
    table: dict[str, dict[str, float]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for si, ov in enumerate(data.get_sweep_step_overrides()):
            phi, h = ov["phi"][0], ov["h_out"][0]
            out = Path(tmp) / str(si)
            out.mkdir()
            sim.save_output_field(name="T_surface", output_dir=str(out), sweep_index=si,
                                  step_index=data.get_step_index(data.NO_STEP))
            pts, T = _read_points(next(out.glob("*.hdf")))
            on_arc = np.abs(np.hypot(pts[:, 0], pts[:, 1]) - r_outer) < 1e-4
            ang = np.degrees(np.arctan2(pts[:, 1], -pts[:, 0]))  # 0 at the nose
            heated = on_arc & (np.abs(ang) <= phi - 1.0)
            table.setdefault(f"{phi:g}", {})[f"{h:g}"] = float(T[heated].min() - T_REF_K)

    path = CACHE_DIR / f"anti_{design.key().split('_ice')[0]}.json"
    path.write_text(json.dumps({"q_ref": Q_REF, "phis": spec.phis, "hs": spec.hs, "min_dT": table,
                                "project_url": url, "wall_time_s": round(time.perf_counter() - t0)}))
    log(f"Saved {path.name} in {time.perf_counter() - t0:.0f} s")
    return path


class AntiSurface:
    """q_needed(T_amb, h, phi) for running-wet anti-icing."""

    def __init__(self, path: Path):
        d = json.loads(path.read_text())
        self.meta, self.q_ref = d, d["q_ref"]
        self.hs = np.array(sorted(d["hs"]), dtype=float)
        self.table = {float(p): np.array([v[f"{h:g}"] for h in self.hs]) for p, v in d["min_dT"].items()}

    def q_needed(self, t_amb_c: float, h: float, phi: float, t_target: float = 0.0) -> float:
        if t_amb_c >= t_target:
            return 0.0
        g = np.interp(math.log(np.clip(h, self.hs[0], self.hs[-1])), np.log(self.hs), self.table[float(phi)])
        return self.q_ref * (t_target - t_amb_c) / g
