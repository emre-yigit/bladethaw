"""Feasibility spike for idea 1 (cold-climate battery cabinet).

Checks the risky SDK parts in one cloud run:
  - nested volumes (insulation shell / air cavity / battery / heater pad) via implicit fragment
  - static HeatTransfer with a volumetric heat source and outer convection
  - min/avg battery temperature outputs
  - geometry sweep over insulation thickness (remesh per sweep point)

Physics trick: with constant k and h the problem is linear, so
    T(x) = T_out + P * g(x)
One solve at reference power P_ref gives the cabinet's effective conductance
    K = P_ref / (T_min_battery - T_out)   [W/K]
and therefore the required heater power for ANY outdoor temperature:
    P_req = K * (T_target - T_out)
"""

from pathlib import Path

import allsolve

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

THICKNESSES = [0.03, 0.05, 0.10, 0.15]  # insulation [m]
P_REF = 20.0  # heater reference power [W]
T_OUT = 253.15  # -20 °C
H_OUT = 10.0  # outdoor convection [W/m²K]
K_INS = 0.030  # insulation (EPS/mineral wool class) [W/mK]
K_AIR_EFF = 0.10  # cavity air incl. natural convection, effective [W/mK]
T_TARGET_C = 5.0


def main() -> None:
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(name="spike: battery cabinet", description="Feasibility spike")
    print(client.get_url(project))

    project.create_variables([
        ("bx", 0.60, "Battery length [m]"),
        ("by", 0.45, "Battery width [m]"),
        ("bz", 0.35, "Battery height [m]"),
        ("g", 0.05, "Air gap [m]"),
        ("hz", 0.01, "Heater pad thickness [m]"),
        ("t_ins", THICKNESSES[1], "Insulation thickness [m]"),
        ("P_ref", P_REF, "Heater power [W]"),
        ("T_out", T_OUT, "Outdoor temperature [K]"),
        ("h_out", H_OUT, "Outdoor convection [W/m2K]"),
        ("eps", 1e-4, "Bounding box tolerance [m]"),
    ])

    gb = project.geometry_builder()
    gb.add_box(name="outer", position=(0, 0, 0), size=("bx+2*g+2*t_ins", "by+2*g+2*t_ins", "bz+2*g+2*t_ins"))
    gb.add_box(name="cavity", position=(0, 0, 0), size=("bx+2*g", "by+2*g", "bz+2*g"))
    gb.add_box(name="battery", position=(0, 0, 0), size=("bx", "by", "bz"))
    gb.add_box(name="heater", position=(0, 0, "-bz/2-hz/2"), size=("bx", "by", "hz"))
    gb.build(print_logs=False, on_error=allsolve.OnError.RAISE)

    V, S = allsolve.Region.VOLUME, allsolve.Region.SURFACE

    def bbox_rule(name, hx, hy, zmin, zmax):
        return project.create_region_rule(
            name=name, entity_type=V,
            bounding_box=((f"-({hx})-eps", f"-({hy})-eps", f"{zmin}-eps"), (f"{hx}+eps", f"{hy}+eps", f"{zmax}+eps")),
        )

    battery = bbox_rule("battery", "bx/2", "by/2", "-bz/2", "bz/2")
    heater = bbox_rule("heater", "bx/2", "by/2", "-bz/2-hz", "-bz/2")
    cavity_all = bbox_rule("cavity_all", "bx/2+g", "by/2+g", "-bz/2-g", "bz/2+g")
    everything = bbox_rule("everything", "bx/2+g+t_ins", "by/2+g+t_ins", "-bz/2-g-t_ins", "bz/2+g+t_ins")

    comp = project.create_region_computed
    D, U, B = allsolve.RegionOperation.DIFFERENCE, allsolve.RegionOperation.UNION, allsolve.RegionOperation.BOUNDARY
    pack = comp(name="pack", entity_type=V, operation=U, source_regions=[battery, heater])
    air = comp(name="air", entity_type=V, operation=D, source_regions=[cavity_all, pack])
    insulation = comp(name="insulation", entity_type=V, operation=D, source_regions=[everything, cavity_all])
    skin = comp(name="skin", entity_type=S, operation=B, source_regions=[everything])

    mat = project.create_material
    mat(name="Battery (LFP pack, effective)", target_region=battery, density=2000, heat_capacity=1000, thermal_conductivity=1.5)
    mat(name="Heater pad", target_region=heater, density=2700, heat_capacity=900, thermal_conductivity=10)
    mat(name="Cavity air (effective)", target_region=air, density=1.3, heat_capacity=1005, thermal_conductivity=K_AIR_EFF)
    mat(name="Insulation", target_region=insulation, density=30, heat_capacity=1400, thermal_conductivity=K_INS)

    heat = project.get_default_physics_set().add_physics(allsolve.Physics.HeatTransfer())
    heat.add_interactions([
        allsolve.Interaction.HeatTransferHeatSource(
            name="Heater", target=heater, heat_source_power_density="P_ref/(bx*by*hz)",
        ),
        allsolve.Interaction.HeatTransferConvection(
            name="Outdoor air", target=skin,
            heat_transfer_convection_heat_transfer_coefficient="h_out",
            heat_transfer_convection_fluid_temperature="T_out",
        ),
    ])

    sweep = project.create_variable_overrides(name="insulation sweep", overrides=[("t_ins", THICKNESSES)])
    mesh = project.create_mesh(allsolve.MeshSettings(
        name="mesh", scale_factor=1.5, max_run_time_minutes=10, variable_overrides=[sweep],
    ))
    sim = project.create_simulation_static(
        name="steady heater", description="Steady state", max_run_time_minutes=10,
        mesh=mesh, variable_overrides=sweep,
    )
    sim.add_outputs([
        allsolve.Output.ValueOutput(name="T_min_battery", expression="minvalue(reg.battery, T, 3)"),
        allsolve.Output.ValueOutput(name="T_avg_battery", expression="average(reg.battery, T, 3)"),
    ])
    sim.save()

    mesh.get_override(sweep).run(print_logs=False, on_error=allsolve.OnError.STRICT)
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)

    data = sim.get_output_data(refresh=True)
    step = data.get_step_index(data.NO_STEP)

    def scalar(v):
        return float(v[0] if isinstance(v, (list, tuple)) else v)

    print(f"\n t_ins   T_min   T_avg    K_FEM   K_1D    P_req@-20°C  P_req@-30°C")
    for si in range(data.get_sweep_count()):
        t = THICKNESSES[si]
        t_min = scalar(data.get_value_at(si, step, "T_min_battery"))
        t_avg = scalar(data.get_value_at(si, step, "T_avg_battery"))
        k_fem = P_REF / (t_min - T_OUT)
        # naive 1D estimate: battery surface -> air gap -> insulation (mid-plane area) -> outdoor film
        a_air = 2 * (0.60 * 0.45 + 0.60 * 0.35 + 0.45 * 0.35)
        dims = [0.60 + 0.10 + t, 0.45 + 0.10 + t, 0.35 + 0.10 + t]
        a_ins = 2 * (dims[0] * dims[1] + dims[0] * dims[2] + dims[1] * dims[2])
        r_1d = 0.05 / (K_AIR_EFF * a_air) + t / (K_INS * a_ins) + 1 / (H_OUT * a_ins)
        k_1d = 1 / r_1d
        print(f"  {t*100:4.0f}cm {t_min-273.15:6.1f}  {t_avg-273.15:6.1f}  {k_fem:6.3f}  {k_1d:6.3f}"
              f"   {k_fem*(T_TARGET_C+20):6.1f} W     {k_fem*(T_TARGET_C+30):6.1f} W")
    print(f"\nProject kept: {client.get_url(project)}")


if __name__ == "__main__":
    main()
