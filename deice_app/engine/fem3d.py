"""3D Allsolve model of a leading-edge segment with two heater mats and a gap between them.

Used for the 3D heat map: the ice/blade interface temperature field is exported every FRAME_DT
seconds for a few h values (one sweep job) and cached as compact numpy arrays.
Linearity holds for fields too: T(x, t) = T_amb + (q / q_ref) * dT_ref(x, t; h).
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import allsolve
import h5py
import numpy as np

from .fem import CACHE_DIR, ENV_FILE, Q_REF, T_REF_K, Design

HS_3D = [40.0, 150.0, 400.0]  # stopped rotor … spinning, high wind
SEG_L, EDGE = 0.40, 0.01  # segment length, unheated end margin [m]
DT, FRAME_EVERY, T_END = 5.0, 12, 1200.0  # frames every 60 s


def fields_key(design: Design, phi: float, gap: float) -> str:
    return f"{design.key()}_phi{phi:.0f}_gap{gap * 1000:.0f}"


def _build(project: allsolve.Project, d: Design, phi: float, gap: float, hs=None, q: float = Q_REF,
           t_amb_k: float = T_REF_K, t_end: float = T_END, dt: float = DT, frame_every: int = FRAME_EVERY):
    hs = list(hs or HS_3D)
    project.create_variables([
        ("R", d.r_le, "Leading-edge radius [m]"), ("ts", d.t_shell, "GFRP shell [m]"), ("th", d.t_heater, "Heater mat [m]"),
        ("tc", d.t_cover, "Cover laminate [m]"), ("ti", d.t_ice, "Ice [m]"),
        ("L", SEG_L, "Segment length [m]"), ("gap", gap, "Gap between heater mats [m]"), ("edge", EDGE, "Unheated end margin [m]"),
        ("phi", phi, "Heater half-angle [deg]"), ("q_heat", q, "Heater power [W/m2]"),
        ("h_out", hs[0], "External convection [W/m2K]"), ("T_amb", t_amb_k, "Ambient [K]"), ("eps", 1e-4, "tolerance [m]"),
    ])
    gb = project.geometry_builder()

    def cyl(name, r_in, r_out, a1, a2, z0, length):
        gb.add_cylinder(name=name, position=(0, 0, z0), axis=(0, 0, length), radius=r_out, inner_radius=r_in,
                        angle1=a1, angle2=a2, alignment=allsolve.CadAlignment.BASE)

    cyl("shell", "R-ts", "R", 90, 270, 0, "L")
    cyl("layer", "R", "R+th", 90, 270, 0, "L")
    cyl("heater_1", "R", "R+th", "180-phi", "180+phi", "edge", "L/2-gap/2-edge")
    cyl("heater_2", "R", "R+th", "180-phi", "180+phi", "L/2+gap/2", "L/2-gap/2-edge")
    cyl("cover", "R+th", "R+th+tc", 90, 270, 0, "L")
    cyl("ice", "R+th+tc", "R+th+tc+ti", 90, 270, 0, "L")
    gb.build(print_logs=False, on_error=allsolve.OnError.RAISE)

    V, S = allsolve.Region.VOLUME, allsolve.Region.SURFACE
    Op = allsolve.RegionOperation
    comp = project.create_region_computed

    def rule(n):
        return project.create_region_rule(name=n, entity_type=V, attribute_path=[("name", n)])

    shell, cover, ice = rule("shell"), rule("cover"), rule("ice")
    heater = comp(name="heater", entity_type=V, operation=Op.UNION, source_regions=[rule("heater_1"), rule("heater_2")])
    layer = comp(name="layer_only", entity_type=V, operation=Op.DIFFERENCE, source_regions=[rule("layer"), heater])
    everything = comp(name="everything", entity_type=V, operation=Op.UNION, source_regions=[shell, layer, heater, cover, ice])
    thin = comp(name="thin_layers", entity_type=V, operation=Op.UNION, source_regions=[layer, heater, cover])
    big = "R+th+tc+ti+0.01"
    cap0 = project.create_region_rule(name="cap0", entity_type=S, bounding_box=((f"-({big})", f"-({big})", "-eps"), (big, big, "eps")))
    cap1 = project.create_region_rule(name="cap1", entity_type=S, bounding_box=((f"-({big})", f"-({big})", "L-eps"), (big, big, "L+eps")))
    caps = comp(name="caps", entity_type=S, operation=Op.UNION, source_regions=[cap0, cap1])
    ice_b = comp(name="ice_b", entity_type=S, operation=Op.BOUNDARY, source_regions=[ice])
    cover_b = comp(name="cover_b", entity_type=S, operation=Op.BOUNDARY, source_regions=[cover])
    iface = comp(name="iface", entity_type=S, operation=Op.INTERSECTION, source_regions=[ice_b, cover_b])
    not_outer = comp(name="not_outer", entity_type=S, operation=Op.UNION, source_regions=[cover_b, caps])
    outer = comp(name="outer", entity_type=S, operation=Op.DIFFERENCE, source_regions=[ice_b, not_outer])

    mat = project.create_material
    gfrp = dict(density=1900, heat_capacity=1000, thermal_conductivity=0.35)
    mat(name="GFRP shell", target_region=shell, **gfrp)
    mat(name="GFRP layer", target_region=layer, **gfrp)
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
            heat_transfer_convection_fluid_temperature="T_amb"),
    ])

    sweep = project.create_variable_overrides(name="h sweep", overrides=[("h_out", hs)])
    # thin layers need small elements, otherwise sliver tets -> PARTIAL_SUCCESS
    mesh = project.create_mesh(allsolve.MeshSettings(
        name="mesh", max_run_time_minutes=15, mesh_size_max=0.01,
        refinements=[allsolve.MeshRefinement(region=thin, max_size=0.003)],
    ))
    sim = project.create_simulation_transient(
        name="3D de-icing", description="Heater step at t=0", max_run_time_minutes=40, mesh=mesh, variable_overrides=sweep,
        timestep_algorithm=allsolve.TimestepAlgorithm.IMPLICIT_EULER,
        transient_start_time="0", transient_end_time=str(t_end), transient_timestep_size=str(dt),
    )
    sim.add_outputs([
        allsolve.Output.FieldOutput(
            name="T_iface", expression="T", target=iface,
            field_output_filter_type=allsolve.FieldOutputFilterType.EVERY_NTH_STEP,
            field_output_filter_every_nth_step=str(frame_every)),
    ])
    sim.save()
    return mesh, sim


def _read_vtkhdf(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Return triangle-corner points (n_tri*3, 3) and point values (n_tri*3,) from a quadratic-triangle VTKHDF file."""
    with h5py.File(path, "r") as f:
        g = f["VTKHDF"]
        off = g["Offsets"][:-1]
        conn = g["Connectivity"][:]
        corners = conn[(off[:, None] + np.arange(3)[None, :]).ravel()]
        return g["Points"][:][corners].astype(np.float32), g["PointData"]["T"][:][corners].astype(np.float32)


def build_fields(design: Design | None = None, phi: float = 60.0, gap: float = 0.02, log=print) -> Path:
    design = design or Design()
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(name=f"De-icing 3D segment {fields_key(design, phi, gap)}", description="3D heat map frames")
    url = client.get_url(project)
    log(f"Project: {url}")
    t0 = time.perf_counter()
    mesh, sim = _build(project, design, phi, gap)
    mesh.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    log(f"Meshed at {time.perf_counter() - t0:.0f} s; solving {len(HS_3D)} 3D transients…")
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    log(f"Solved at {time.perf_counter() - t0:.0f} s; downloading field frames…")

    data = sim.get_output_data(refresh=True)
    # with a step filter only the exported steps are listed (first + every nth + last)
    frame_labels = [l for l in data.get_step_labels() if l != data.NO_STEP]
    points, frames = None, []
    with tempfile.TemporaryDirectory() as tmp:
        for si in range(data.get_sweep_count()):
            per_h = []
            for lab in frame_labels:
                out = Path(tmp) / f"{si}_{lab}"
                out.mkdir()
                sim.save_output_field(name="T_iface", output_dir=str(out), sweep_index=si, step_index=data.get_step_index(lab))
                pts, vals = _read_vtkhdf(next(out.glob("*.hdf")))
                if points is None:
                    points = pts
                elif not np.allclose(points, pts):
                    raise RuntimeError("field meshes differ between sweep points")
                per_h.append(vals - T_REF_K)
            per_h.insert(0, np.zeros_like(per_h[0]))  # t = 0: everything at ambient
            frames.append(per_h)
            log(f"  h = {HS_3D[si]:g}: {len(per_h)} frames")

    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / f"fields3d_{fields_key(design, phi, gap)}.npz"
    tmp = path.with_suffix(".part")
    with open(tmp, "wb") as fh:  # write then rename, so the app never reads a half-written file
        np.savez_compressed(
        fh, points=points, dT=np.array(frames, dtype=np.float32),  # (n_h, n_frames, n_vertices)
        times=np.array([0.0] + [float(l) for l in frame_labels]), hs=np.array(HS_3D),
        meta=json.dumps({"project_url": url, "phi": phi, "seg_l": SEG_L, "gap": gap, "edge": EDGE,
                         "q_ref": Q_REF, "design": design.__dict__, "wall_time_s": round(time.perf_counter() - t0)}),
        )
    tmp.replace(path)
    log(f"Saved {path.name} ({path.stat().st_size / 1e6:.1f} MB) in {time.perf_counter() - t0:.0f} s")
    return path
