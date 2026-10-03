"""Allsolve FEM model of a heated blade leading edge, run as one cloud sweep job.

The 2D model (see spikes/deicing_spike.py for the first validated version):
  half-annulus leading edge, nose pointing -x, layers from inside out
  GFRP shell | heater mat (±phi around the nose) + unheated GFRP | cover laminate | ice
The ice is split into N_SECTORS angular sectors; for each sector we record the minimum
ice/cover interface temperature over time.

Linearity: with constant material properties, constant h and an initial state equal to the
ambient temperature, the temperature rise above ambient is proportional to heater power:
    T(x, t) = T_amb + (q / Q_REF) * dT_ref(x, t; h, phi)
So one sweep over (phi, h) at Q_REF and T_amb = 0 °C gives the response for every ambient
temperature and heater power. Only h (non-linear in the solution) and phi (geometry) are swept.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import allsolve

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
CACHE_DIR = Path(__file__).resolve().parents[1] / "cache"

N_SECTORS = 12  # 15° each over the ±90° iced arc
Q_REF = 1000.0  # reference heater power [W/m²]
T_REF_K = 273.15  # reference ambient for the sweep (dT is measured from here)


@dataclass
class Design:
    """Geometry of the heated leading edge (SI units)."""

    r_le: float = 0.05  # leading-edge radius at the inner skin [m]
    t_shell: float = 0.006  # structural GFRP shell [m]
    t_heater: float = 0.0005  # carbon heater mat [m]
    t_cover: float = 0.0015  # cover laminate + paint above the heater [m]
    t_ice: float = 0.010  # ice thickness [m]

    def key(self) -> str:
        return "le{:.0f}_cov{:.1f}_ice{:.0f}".format(self.r_le * 1e3, self.t_cover * 1e3, self.t_ice * 1e3)


@dataclass
class SweepSpec:
    phis: list[float] = field(default_factory=lambda: [30, 45, 60, 75])  # heater half-angle [deg]
    hs: list[float] = field(default_factory=lambda: [10, 20, 40, 80, 160, 320, 640])  # [W/m²K]
    t_end: float = 3600.0
    dt: float = 5.0


def sector_mid_angles() -> list[float]:
    """Sector centre angles measured from the nose [deg], -82.5 … +82.5."""
    step = 180 / N_SECTORS
    return [90 + (k + 0.5) * step - 180 for k in range(N_SECTORS)]


def _build(project: allsolve.Project, design: Design, spec: SweepSpec, q: float = Q_REF, t_amb_k: float = T_REF_K):
    project.create_variables([
        ("R", design.r_le, "Leading-edge radius (inner skin) [m]"),
        ("ts", design.t_shell, "GFRP shell [m]"),
        ("th", design.t_heater, "Heater mat [m]"),
        ("tc", design.t_cover, "Cover laminate + paint [m]"),
        ("ti", design.t_ice, "Ice thickness [m]"),
        ("phi", spec.phis[0], "Heater half-angle [deg]"),
        ("q_heat", q, "Heater areal power [W/m2]"),
        ("h_out", spec.hs[0], "External convection [W/m2K]"),
        ("T_amb", t_amb_k, "Ambient [K]"),
    ])

    gb = project.geometry_builder()

    def disk(name, r_in, r_out, a1, a2):
        gb.add_disk(name=name, position=(0, 0), radius=r_out, inner_radius=r_in, angle1=a1, angle2=a2)

    disk("shell", "R-ts", "R", 90, 270)
    disk("heater", "R", "R+th", "180-phi", "180+phi")
    disk("layer_a", "R", "R+th", 90, "180-phi")
    disk("layer_b", "R", "R+th", "180+phi", 270)
    disk("cover", "R+th", "R+th+tc", 90, 270)
    step = 180 / N_SECTORS
    for k in range(N_SECTORS):
        disk(f"ice_{k}", "R+th+tc", "R+th+tc+ti", 90 + k * step, 90 + (k + 1) * step)
    gb.build(print_logs=False, on_error=allsolve.OnError.RAISE)

    SURF, CURVE = allsolve.Region.SURFACE, allsolve.Region.CURVE
    Op = allsolve.RegionOperation
    comp = project.create_region_computed

    def rule(name):
        return project.create_region_rule(name=name, entity_type=SURF, attribute_path=[("name", name)])

    shell, heater, cover = rule("shell"), rule("heater"), rule("cover")
    layers = comp(name="layers", entity_type=SURF, operation=Op.UNION, source_regions=[rule("layer_a"), rule("layer_b")])
    ice_k = [rule(f"ice_{k}") for k in range(N_SECTORS)]
    ice = comp(name="ice", entity_type=SURF, operation=Op.UNION, source_regions=ice_k)
    blade = comp(name="blade", entity_type=SURF, operation=Op.UNION, source_regions=[shell, heater, layers, cover])
    everything = comp(name="everything", entity_type=SURF, operation=Op.UNION, source_regions=[blade, ice])

    cover_b = comp(name="cover_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[cover])
    ice_b = comp(name="ice_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[ice])
    outer = comp(name="outer", entity_type=CURVE, operation=Op.DIFFERENCE, source_regions=[ice_b, cover_b])
    for k in range(N_SECTORS):
        b = comp(name=f"ice_{k}_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[ice_k[k]])
        comp(name=f"iface_{k}", entity_type=CURVE, operation=Op.INTERSECTION, source_regions=[b, cover_b])

    mat = project.create_material
    gfrp = dict(density=1900, heat_capacity=1000, thermal_conductivity=0.35)
    mat(name="GFRP shell", target_region=shell, **gfrp)
    mat(name="GFRP layer", target_region=layers, **gfrp)
    mat(name="Cover laminate", target_region=cover, **gfrp)
    mat(name="Carbon heater mat", target_region=heater, density=1600, heat_capacity=800, thermal_conductivity=5)
    mat(name="Glaze ice", target_region=ice, density=917, heat_capacity=2050, thermal_conductivity=2.2)

    heat = project.get_default_physics_set().add_physics(allsolve.Physics.HeatTransfer())
    heat.add_interactions([
        allsolve.Interaction.HeatTransferInitialValue(name="Start at ambient", heat_transfer_initial_value="T_amb", target=everything),
        allsolve.Interaction.HeatTransferHeatSource(name="Heater", target=heater, heat_source_power_density="q_heat/th"),
        allsolve.Interaction.HeatTransferConvection(
            name="Airflow over ice", target=outer,
            heat_transfer_convection_heat_transfer_coefficient="h_out",
            heat_transfer_convection_fluid_temperature="T_amb",
        ),
    ])

    sweep = project.create_variable_overrides(
        name="phi x h",
        sweep_type=allsolve.SweepType.CARTESIAN_PRODUCT,
        overrides=[("phi", spec.phis), ("h_out", spec.hs)],
    )
    mesh = project.create_mesh(allsolve.MeshSettings(name="mesh", max_run_time_minutes=15, variable_overrides=[sweep]))
    sim = project.create_simulation_transient(
        name="de-icing response", description=f"Heater step at t=0, q={Q_REF} W/m2",
        max_run_time_minutes=30, mesh=mesh, variable_overrides=sweep,
        timestep_algorithm=allsolve.TimestepAlgorithm.IMPLICIT_EULER,
        transient_start_time="0", transient_end_time=str(spec.t_end), transient_timestep_size=str(spec.dt),
    )
    sim.add_outputs([
        allsolve.Output.ValueOutput(name=f"T_iface_{k}", expression=f"minvalue(reg.iface_{k}, T, 3)")
        for k in range(N_SECTORS)
    ])
    sim.save()
    return mesh, sweep, sim


def build_surface(design: Design, spec: SweepSpec | None = None, log=print) -> Path:
    """Run the cloud sweep and store the response surface as JSON. Returns the cache path."""
    spec = spec or SweepSpec()
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(
        name=f"De-icing response surface {design.key()}",
        description="Heated leading edge, 2D transient, phi x h sweep", dimension=2,
    )
    url = client.get_url(project)
    log(f"Project: {url}")

    t0 = time.perf_counter()
    mesh, sweep, sim = _build(project, design, spec)
    log(f"Model set up in {time.perf_counter() - t0:.0f} s; meshing {len(spec.phis)} geometries…")
    mesh.get_override(sweep).run(print_logs=False, on_error=allsolve.OnError.STRICT)
    log(f"Meshed at {time.perf_counter() - t0:.0f} s; solving {len(spec.phis) * len(spec.hs)} transients…")
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    log(f"Solved at {time.perf_counter() - t0:.0f} s; downloading…")

    data = sim.get_output_data(refresh=True)
    labels = data.get_step_labels()
    steps = sorted(((float(l), i) for i, l in enumerate(labels) if l != data.NO_STEP))
    times = [0.0] + [t for t, _ in steps]

    surface: dict[str, dict[str, list[list[float]]]] = {}
    for si, ov in enumerate(data.get_sweep_step_overrides()):
        phi, h = ov["phi"][0], ov["h_out"][0]
        curves = []
        for k in range(N_SECTORS):
            curve = [0.0] + [data.get_value_at(si, idx, f"T_iface_{k}") - T_REF_K for _, idx in steps]
            curves.append([round(v, 4) for v in curve])
        surface.setdefault(f"{phi:g}", {})[f"{h:g}"] = curves

    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / f"surface_{design.key()}.json"
    path.write_text(json.dumps({
        "design": asdict(design), "spec": asdict(spec), "q_ref": Q_REF,
        "sector_angles": sector_mid_angles(), "times": times, "surface": surface,
        "project_url": url, "wall_time_s": round(time.perf_counter() - t0),
    }))
    log(f"Saved {path.name} ({path.stat().st_size / 1e6:.1f} MB) in {time.perf_counter() - t0:.0f} s total")
    return path


def run_exact(design: Design, phi: float, h: float, t_amb_c: float, q: float, t_end: float = 3600.0, log=print) -> dict:
    """One fresh Allsolve run at the exact conditions (no response surface, no scaling, no interpolation).

    Returns interface temperature per sector [°C] over time, for checking the response surface.
    """
    spec = SweepSpec(phis=[phi], hs=[h], t_end=t_end)
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(
        name=f"De-icing check {t_amb_c:.1f}C h{h:.0f} q{q:.0f}", description="Exact-conditions verification run", dimension=2)
    url = client.get_url(project)
    log(f"Allsolve project created: {url}")
    t0 = time.perf_counter()
    mesh, sweep, sim = _build(project, design, spec, q=q, t_amb_k=t_amb_c + 273.15)
    log("Geometry, regions, materials, physics and outputs set up — meshing…")
    mesh.get_override(sweep).run(print_logs=False, on_error=allsolve.OnError.STRICT)
    log(f"Mesh ready after {time.perf_counter() - t0:.0f} s — solving the transient in the cloud…")
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    data = sim.get_output_data(refresh=True)
    labels = data.get_step_labels()
    steps = sorted((float(l), i) for i, l in enumerate(labels) if l != data.NO_STEP)
    curves = [[t_amb_c] + [data.get_value_at(0, idx, f"T_iface_{k}") - 273.15 for _, idx in steps] for k in range(N_SECTORS)]
    wall = time.perf_counter() - t0
    log(f"Done in {wall:.0f} s")
    return {"times": [0.0] + [t for t, _ in steps], "curves": curves, "angles": sector_mid_angles(),
            "project_url": url, "wall_time_s": wall}
