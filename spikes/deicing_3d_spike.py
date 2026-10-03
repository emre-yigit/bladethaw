"""3D spike: leading-edge segment with two heater mats and a gap; download temperature fields.

Checks: 3D cylinder sectors (inner_radius + angles), overlapping volumes split by implicit fragment,
end-cap selection, FieldOutput with step filter on a surface region, field file download + parsing.
"""

import sys
import time
from pathlib import Path

import allsolve

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
OUT = Path(__file__).resolve().parent / "fields3d"


def main(h_out: float = 150.0) -> None:
    client = allsolve.Client(dotenv_file=ENV_FILE)
    project = client.create_project(name="spike: blade de-icing 3D", description="3D segment with heater gap")
    print(client.get_url(project))
    t0 = time.perf_counter()

    project.create_variables([
        ("R", 0.05, ""), ("ts", 0.006, ""), ("th", 0.0005, ""), ("tc", 0.0015, ""), ("ti", 0.010, ""),
        ("L", 0.40, "Segment length [m]"), ("gap", 0.02, "Gap between heater mats [m]"), ("edge", 0.01, "Unheated margin at ends [m]"),
        ("phi", 60, ""), ("q_heat", 1000.0, ""), ("h_out", h_out, ""), ("T_amb", 273.15, ""), ("eps", 1e-4, ""),
    ])
    gb = project.geometry_builder()
    BASE = allsolve.CadAlignment.BASE

    def cyl(name, r_in, r_out, a1, a2, z0, length):
        gb.add_cylinder(name=name, position=(0, 0, z0), axis=(0, 0, length), radius=r_out, inner_radius=r_in,
                        angle1=a1, angle2=a2, alignment=BASE)

    cyl("shell", "R-ts", "R", 90, 270, 0, "L")
    cyl("layer", "R", "R+th", 90, 270, 0, "L")
    cyl("heater_1", "R", "R+th", "180-phi", "180+phi", "edge", "L/2-gap/2-edge")
    cyl("heater_2", "R", "R+th", "180-phi", "180+phi", "L/2+gap/2", "L/2-gap/2-edge")
    cyl("cover", "R+th", "R+th+tc", 90, 270, 0, "L")
    cyl("ice", "R+th+tc", "R+th+tc+ti", 90, 270, 0, "L")
    gb.build(print_logs=True, on_error=allsolve.OnError.RAISE)
    print(f"geometry {time.perf_counter() - t0:.0f} s")

    V, S = allsolve.Region.VOLUME, allsolve.Region.SURFACE
    Op = allsolve.RegionOperation
    comp = project.create_region_computed
    rule = lambda n: project.create_region_rule(name=n, entity_type=V, attribute_path=[("name", n)])

    shell, cover, ice = rule("shell"), rule("cover"), rule("ice")
    heater = comp(name="heater", entity_type=V, operation=Op.UNION, source_regions=[rule("heater_1"), rule("heater_2")])
    layer = comp(name="layer_only", entity_type=V, operation=Op.DIFFERENCE, source_regions=[rule("layer"), heater])
    everything = comp(name="everything", entity_type=V, operation=Op.UNION, source_regions=[shell, layer, heater, cover, ice])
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
    mat(name="Cover", target_region=cover, **gfrp)
    mat(name="Heater", target_region=heater, density=1600, heat_capacity=800, thermal_conductivity=5)
    mat(name="Ice", target_region=ice, density=917, heat_capacity=2050, thermal_conductivity=2.2)

    heat = project.get_default_physics_set().add_physics(allsolve.Physics.HeatTransfer())
    heat.add_interactions([
        allsolve.Interaction.HeatTransferInitialValue(name="Init", heat_transfer_initial_value="T_amb", target=everything),
        allsolve.Interaction.HeatTransferHeatSource(name="Heater", target=heater, heat_source_power_density="q_heat/th"),
        allsolve.Interaction.HeatTransferConvection(name="Air", target=outer,
            heat_transfer_convection_heat_transfer_coefficient="h_out", heat_transfer_convection_fluid_temperature="T_amb"),
    ])

    thin = comp(name="thin_layers", entity_type=V, operation=Op.UNION, source_regions=[layer, heater, cover])
    mesh = project.create_mesh(allsolve.MeshSettings(
        name="mesh", max_run_time_minutes=15, mesh_size_max=0.01,
        refinements=[allsolve.MeshRefinement(region=thin, max_size=0.003)],
    ))
    sim = project.create_simulation_transient(
        name="3D de-ice", description="", max_run_time_minutes=30, mesh=mesh,
        timestep_algorithm=allsolve.TimestepAlgorithm.IMPLICIT_EULER,
        transient_start_time="0", transient_end_time="900", transient_timestep_size="5",
    )
    sim.add_outputs([
        allsolve.Output.FieldOutput(name="T_iface", expression="T", target=iface,
                                    field_output_filter_type=allsolve.FieldOutputFilterType.EVERY_NTH_STEP,
                                    field_output_filter_every_nth_step="6"),
        allsolve.Output.ValueOutput(name="T_iface_min", expression="minvalue(reg.iface, T, 2)"),
    ])
    sim.save()
    mesh.run(print_logs=True, on_error=allsolve.OnError.STRICT)
    print(f"mesh {time.perf_counter() - t0:.0f} s")
    sim.run(print_logs=False, on_error=allsolve.OnError.STRICT)
    print(f"solve {time.perf_counter() - t0:.0f} s")

    data = sim.get_output_data(refresh=True)
    labels = data.get_step_labels()
    print("steps:", len(labels), labels[:3], labels[-2:])
    OUT.mkdir(exist_ok=True)
    sim.save_output_field(name="T_iface", output_dir=str(OUT), step_index=data.get_step_index(labels[-1]), refresh=True)
    print("files:", list(OUT.iterdir()))
    print(client.get_url(project))


if __name__ == "__main__":
    main(*(float(a) for a in sys.argv[1:]))
