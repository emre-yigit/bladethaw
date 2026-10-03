"""Feasibility spike: wind turbine blade leading-edge de-icing (2D, no phase change).

Leading edge = half annulus (angles 90..270°, nose pointing -x), layers from inside out:
  GFRP shell | heater mat (only ±PHI around the nose) + unheated GFRP | GFRP/paint cover | ice
Ice is split into N angular sectors so the ice/cover interface can be tracked per sector.
Detachment criterion: every interface point above 0 °C.

Checks: dimension=2 project, add_disk annular sectors, name-based regions after fragment,
CURVE regions via intersection of boundaries, HeatTransferInitialValue, transient,
many minvalue outputs.
"""

from pathlib import Path

import allsolve

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

N = 12  # ice sectors (15° each)
PHI = 60  # heater half-angle [deg]
Q_AREA = 3000.0  # heater power [W/m²]
T_END, DT = 1800, 5


def main() -> None:
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(name="spike: blade de-icing 2D", description="Feasibility spike", dimension=2)
    print(client.get_url(project))

    project.create_variables([
        ("R", 0.05, "Leading-edge radius (inner skin) [m]"),
        ("ts", 0.006, "GFRP shell [m]"),
        ("th", 0.0005, "Heater mat [m]"),
        ("tc", 0.0015, "Cover laminate + paint [m]"),
        ("ti", 0.010, "Ice thickness [m]"),
        ("q_heat", Q_AREA, "Heater areal power [W/m2]"),
        ("h_out", 150, "External convection [W/m2K]"),
        ("T_amb", 263.15, "Ambient [K]"),
    ])

    gb = project.geometry_builder()
    disk = lambda name, r_in, r_out, a1, a2: gb.add_disk(name=name, position=(0, 0), radius=r_out, inner_radius=r_in, angle1=a1, angle2=a2)
    disk("shell", "R-ts", "R", 90, 270)
    disk("heater", "R", "R+th", 180 - PHI, 180 + PHI)
    disk("layer_a", "R", "R+th", 90, 180 - PHI)
    disk("layer_b", "R", "R+th", 180 + PHI, 270)
    disk("cover", "R+th", "R+th+tc", 90, 270)
    step = 180 / N
    for k in range(N):
        disk(f"ice_{k}", "R+th+tc", "R+th+tc+ti", 90 + k * step, 90 + (k + 1) * step)
    gb.build(print_logs=False, on_error=allsolve.OnError.RAISE)

    SURF, CURVE = allsolve.Region.SURFACE, allsolve.Region.CURVE
    Op = allsolve.RegionOperation
    rule = lambda name: project.create_region_rule(name=name, entity_type=SURF, attribute_path=[("name", name)])
    comp = project.create_region_computed

    shell, heater, cover = rule("shell"), rule("heater"), rule("cover")
    layers = comp(name="layers", entity_type=SURF, operation=Op.UNION, source_regions=[rule("layer_a"), rule("layer_b")])
    ice_k = [rule(f"ice_{k}") for k in range(N)]
    ice = comp(name="ice", entity_type=SURF, operation=Op.UNION, source_regions=ice_k)
    blade = comp(name="blade", entity_type=SURF, operation=Op.UNION, source_regions=[shell, heater, layers, cover])
    everything = comp(name="everything", entity_type=SURF, operation=Op.UNION, source_regions=[blade, ice])

    cover_b = comp(name="cover_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[cover])
    ice_b = comp(name="ice_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[ice])
    iface = comp(name="iface", entity_type=CURVE, operation=Op.INTERSECTION, source_regions=[ice_b, cover_b])
    outer = comp(name="outer", entity_type=CURVE, operation=Op.DIFFERENCE, source_regions=[ice_b, cover_b])
    for k in range(N):
        b = comp(name=f"ice_{k}_b", entity_type=CURVE, operation=Op.BOUNDARY, source_regions=[ice_k[k]])
        comp(name=f"iface_{k}", entity_type=CURVE, operation=Op.INTERSECTION, source_regions=[b, cover_b])

    mat = project.create_material
    gfrp = dict(density=1900, heat_capacity=1000, thermal_conductivity=0.35)
    mat(name="GFRP shell", target_region=shell, **gfrp)
    mat(name="GFRP layer", target_region=layers, **gfrp)
    mat(name="Cover", target_region=cover, **gfrp)
    mat(name="Heater mat (carbon)", target_region=heater, density=1600, heat_capacity=800, thermal_conductivity=5)
    mat(name="Ice", target_region=ice, density=917, heat_capacity=2050, thermal_conductivity=2.2)

    heat = project.get_default_physics_set().add_physics(allsolve.Physics.HeatTransfer())
    heat.add_interactions([
        allsolve.Interaction.HeatTransferInitialValue(name="Init", heat_transfer_initial_value="T_amb", target=everything),
        allsolve.Interaction.HeatTransferHeatSource(name="Heater", target=heater, heat_source_power_density="q_heat/th"),
        allsolve.Interaction.HeatTransferConvection(
            name="Airflow", target=outer,
            heat_transfer_convection_heat_transfer_coefficient="h_out",
            heat_transfer_convection_fluid_temperature="T_amb",
        ),
    ])

    mesh = project.create_mesh(allsolve.MeshSettings(name="mesh", max_run_time_minutes=10))
    sim = project.create_simulation_transient(
        name="de-ice", description="Heater on at t=0", max_run_time_minutes=10, mesh=mesh,
        timestep_algorithm=allsolve.TimestepAlgorithm.IMPLICIT_EULER,
        transient_start_time="0", transient_end_time=str(T_END), transient_timestep_size=str(DT),
    )
    sim.add_outputs(
        [allsolve.Output.ValueOutput(name="T_iface_min", expression="minvalue(reg.iface, T, 3)")]
        + [allsolve.Output.ValueOutput(name=f"T_iface_{k}", expression=f"minvalue(reg.iface_{k}, T, 3)") for k in range(N)]
    )
    sim.save()

    mesh.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)

    vals = sim.get_output_values(refresh=True)
    steps = sorted((s for s in vals if s != "nostep"), key=float)
    f = lambda v: float(v[0] if isinstance(v, list) else v) - 273.15

    def first_above_zero(key):
        return next((float(s) for s in steps if f(vals[s][key]) >= 0), None)

    print("\nsector  angle_from_nose  t(>0°C)[s]  T@end[°C]")
    for k in range(N):
        mid = 90 + (k + 0.5) * 180 / N - 180
        print(f"  {k:2d}     {mid:+6.1f}°       {first_above_zero(f'T_iface_{k}')}      {f(vals[steps[-1]][f'T_iface_{k}']):6.1f}")
    t_det = first_above_zero("T_iface_min")
    print(f"\nWhole interface > 0 °C at t = {t_det} s")
    if t_det:
        arc = 0.05 * 2 * 3.14159 * (2 * PHI / 360)
        print(f"Heater energy until detachment: {Q_AREA * arc * t_det / 3.6e6 * 1000:.1f} Wh per metre of span")
    print(f"Project kept: {client.get_url(project)}")


if __name__ == "__main__":
    main()
