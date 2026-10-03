"""Allsolve connection test.

Stage 1 (default, free): authenticate, read quota, list projects.
Stage 2 (--run): solve a tiny transient heat problem in the cloud and compare
it against the analytic lumped-capacitance solution.

Test case: 5 cm aluminium cube, 80 °C, dropped into 20 °C water (h = 500 W/m²K).
Biot = h*(V/A)/k ≈ 0.018 << 0.1, so the cube is nearly isothermal and
T(t) = T_inf + (T0 - T_inf) * exp(-t/tau), tau = rho*cp*V / (h*A) ≈ 40.5 s.
If FEM and analytic agree, the whole pipeline (geometry → mesh → physics → solve
→ outputs) works.

Usage:
    ../.venv/bin/python test_connection.py          # stage 1
    ../.venv/bin/python test_connection.py --run    # stage 1 + 2
    ../.venv/bin/python test_connection.py --run --keep   # keep project for browser
"""

import argparse
import math
import time
from pathlib import Path

import allsolve

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

A = 0.05  # cube edge [m]
RHO, CP, K = 2700.0, 900.0, 237.0  # aluminium
H_CONV = 500.0  # [W/m²K]
T0, T_INF = 353.15, 293.15  # [K]
T_END, DT = 200.0, 2.0  # [s]


def stage1(client: allsolve.Client) -> None:
    print(f"Host: {client.host}  SDK: {client.sdk_version}")
    print(f"Organization key: {client.is_organization_api_key()}")
    quota = client.get_quota()
    print(f"Quota: {quota}")
    projects = client.get_projects()
    print(f"Visible projects: {len(projects)}")
    for p in projects[:5]:
        print(f"  - {p.name} ({p.id})")


def build_project(client: allsolve.Client) -> tuple[allsolve.Project, allsolve.Simulation]:
    project = client.create_project(name="connection-test cube cooling", description="SDK smoke test")
    print(f"Project: {client.get_url(project)}")

    project.create_variables([
        ("a", A, "Cube edge [m]"),
        ("h_conv", H_CONV, "Convection coefficient [W/m²K]"),
        ("T_inf", T_INF, "Water temperature [K]"),
        ("T_init", T0, "Initial temperature [K]"),
    ])

    builder = project.geometry_builder()
    builder.add_box(name="cube", position=(0, 0, 0), size=("a", "a", "a"))
    builder.build(print_logs=True, on_error=allsolve.OnError.RAISE)

    cube = project.create_region_rule(
        name="cube",
        entity_type=allsolve.Region.VOLUME,
        bounding_box=(("-a", "-a", "-a"), ("a", "a", "a")),
    )
    skin = project.create_region_computed(
        name="skin",
        entity_type=allsolve.Region.SURFACE,
        operation=allsolve.RegionOperation.BOUNDARY,
        source_regions=[cube],
    )

    project.create_material(
        name="Aluminium", target_region=cube,
        density=RHO, heat_capacity=CP, thermal_conductivity=K,
    )

    heat = project.get_default_physics_set().add_physics(allsolve.Physics.HeatTransfer())
    heat.add_interactions([
        allsolve.Interaction.HeatTransferConvection(
            name="Water bath",
            target=skin,
            heat_transfer_convection_heat_transfer_coefficient="h_conv",
            heat_transfer_convection_fluid_temperature="T_inf",
        ),
    ])

    mesh = project.create_mesh(allsolve.MeshSettings(name="coarse", scale_factor=2.0, max_run_time_minutes=10))

    sim = project.create_simulation_transient(
        name="cooling",
        description="Lumped-capacitance check",
        max_run_time_minutes=10,
        mesh=mesh,
        timestep_algorithm=allsolve.TimestepAlgorithm.IMPLICIT_EULER,
        transient_start_time="0",
        transient_end_time=str(T_END),
        transient_timestep_size=str(DT),
    )
    # Default initial temperature is 0 K — set a physical one.
    sim.set_scripts([
        allsolve.Script(
            name="init_temp.py",
            section_name=allsolve.CustomSection.AFTER_FIELDS_CREATED,
            content="fld.T.setvalue(reg.cube, expr.T_init)",
        )
    ])
    sim.add_outputs([allsolve.Output.ValueOutput(name="T_avg", expression="average(reg.cube, T, 3)")])
    sim.save()

    t = time.perf_counter()
    mesh.run(print_logs=True, on_error=allsolve.OnError.STRICT)
    print(f"Mesh done in {time.perf_counter() - t:.0f} s")
    return project, sim


def stage2(client: allsolve.Client, keep: bool) -> None:
    t_start = time.perf_counter()
    project, sim = build_project(client)
    try:
        t = time.perf_counter()
        sim.run(print_logs=True, on_error=allsolve.OnError.STRICT)
        print(f"Solve done in {time.perf_counter() - t:.0f} s (total {time.perf_counter() - t_start:.0f} s)")

        values = sim.get_output_values(refresh=True)
        rows = []
        for step, vals in values.items():
            if step == "nostep" or "T_avg" not in vals:
                continue
            v = vals["T_avg"]
            rows.append((float(step), float(v[0] if isinstance(v, list) else v)))
        rows.sort()

        tau = RHO * CP * A / (6 * H_CONV)
        print(f"\n tau = {tau:.1f} s\n   t[s]   FEM[°C]  analytic[°C]")
        max_err = 0.0
        for ts, T in rows[:: max(1, len(rows) // 10)]:
            T_an = T_INF + (T0 - T_INF) * math.exp(-ts / tau)
            max_err = max(max_err, abs(T - T_an))
            print(f"  {ts:6.0f}  {T - 273.15:8.2f}  {T_an - 273.15:8.2f}")
        print(f"\nMax |FEM - analytic| = {max_err:.2f} K  ({'OK' if max_err < 2.0 else 'CHECK'})")
    finally:
        if keep:
            print(f"Project kept: {client.get_url(project)}")
        else:
            project.delete()
            print("Project deleted.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", help="also run a tiny cloud simulation")
    parser.add_argument("--keep", action="store_true", help="keep the cloud project after the run")
    args = parser.parse_args()

    client = allsolve.Client(dotenv_file=ENV_FILE)
    stage1(client)
    if args.run:
        stage2(client, args.keep)


if __name__ == "__main__":
    main()
