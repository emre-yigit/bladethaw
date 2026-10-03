"""Blade De-icing Planner — Streamlit front end.

Run:  ../.venv/bin/streamlit run app.py
"""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from engine.decision import Planner, Settings, Turbine, compare, h_cylinder
from engine.fem import CACHE_DIR, Design, run_exact
from engine.fem3d import build_fields
from engine.fem_anti import AntiSurface
from engine.surface import load_all_surfaces
from engine.viz3d import list_fields, load_fields, segment_figure, turbine_figure
from engine.weather import add_hub_conditions, get_forecast, get_history, get_spot_prices

st.set_page_config(page_title="Blade De-icing Planner", page_icon="❄️", layout="wide")

ACTION_COLORS = {"clean": "#d1fae5", "let ice": "#93c5fd", "anti-ice": "#f59e0b", "de-ice": "#dc2626",
                 "wait": "#cbd5e1", "curtail": "#6b7280"}
ACTION_TEXT = {
    "clean": "Blades clean — nothing to do",
    "let ice": "Icing, heaters off — ice builds up",
    "anti-ice": "Switch heaters on to keep blades ice-free",
    "de-ice": "Run one heating cycle to shed the ice",
    "wait": "Ice on blades — wait",
    "curtail": "Negative price — stop the turbine",
}
SCENARIOS = {
    "Hailuoto · 24 Nov 2023 — icing, then cold & windy": (65.00, 24.70, date(2023, 11, 24)),
    "Kristinestad · 5 Dec 2023 — long icing, light wind": (62.27, 21.38, date(2023, 12, 5)),
    "Raahe · 27 Nov 2023 — deep cold (−15 °C)": (64.68, 24.48, date(2023, 11, 27)),
}
SITES = {"Hailuoto": (65.00, 24.70), "Raahe": (64.68, 24.48), "Tornio": (65.80, 24.16), "Kristinestad": (62.27, 21.38)}
D_ICE10 = 2 * (0.05 + 0.0005 + 0.0015 + 0.010)  # outer diameter of the 10 mm ice model [m]

st.markdown("""
<style>
.block-container {padding-top: 1.6rem; max-width: 1400px;}
div[data-testid="stMetric"] {background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 12px 16px;}
.hero {background: linear-gradient(135deg,#eef2ff,#ffffff); border:1px solid #e0e7ff; border-radius:16px; padding:18px 22px; margin-bottom:12px}
.hero h2 {margin:0 0 4px 0; font-size:1.5rem}
.chip {display:inline-block; background:#eef2ff; color:#3730a3; border-radius:999px; padding:2px 10px; margin:2px 4px 2px 0; font-size:0.8rem}
.legend span {display:inline-block; padding:2px 10px; border-radius:6px; margin:2px 6px 2px 0; font-size:0.8rem}
.explain {color:#4b5563; font-size:0.9rem}
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------- cached data
@st.cache_resource
def fem_data():
    return load_all_surfaces(), AntiSurface(next(CACHE_DIR.glob("anti_*.json")))


@st.cache_data(ttl=900, show_spinner="Fetching weather…")
def fetch_weather(live: bool, lat: float, lon: float, day: date) -> pd.DataFrame:
    return get_forecast(lat, lon, 48) if live else get_history(lat, lon, day, 48)


@st.cache_data(ttl=900, show_spinner=False)
def fetch_prices():
    return get_spot_prices()


surfaces, anti = fem_data()

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.subheader("📍 Situation")
    mode = st.radio("Weather", ["Replay a real past icing event", "Live forecast — next 48 h"], label_visibility="collapsed")
    live = mode.startswith("Live")
    if live:
        site = st.selectbox("Wind farm", list(SITES))
        lat, lon = SITES[site]
        day = date.today()
    else:
        scen = st.selectbox("Event", list(SCENARIOS))
        lat, lon, day = SCENARIOS[scen]
        site = scen.split(" ·")[0]

    st.subheader("🌀 Turbine")
    rated = st.number_input("Rated power [MW]", 1.0, 10.0, 4.2, 0.1)
    hub_h = st.number_input("Hub height [m]", 60, 200, 120)
    heated_span = st.slider("Heated length per blade [m]", 5, 50, 25)
    heated_width = st.slider("Heated width around leading edge [m]", 0.2, 1.5, 0.5, 0.1)

    st.subheader("🔥 Heater")
    q_max = st.slider("Installed heater power [W/m²]", 1000, 6000, 3000, 250)
    phis = sorted(next(iter(surfaces.values())).phis)
    phi = st.select_slider("Heater coverage of the iced nose", options=phis, value=60.0, format_func=lambda p: f"±{p:.0f}°")

    st.subheader("🧊 Ice & money")
    accretion = st.slider("Ice growth while icing [mm/h]", 0.5, 4.0, 1.5, 0.5)
    loss_max = st.slider("Production lost when fully iced [%]", 10, 80, 40) / 100
    price = st.number_input("Electricity price [€/MWh]", -100.0, 500.0, 60.0, 5.0,
                            help="Used for replays, and for live hours without a published spot price. Try a negative price!")
    use_spot = st.checkbox("Use Finnish spot price (live)", value=True, disabled=not live)
    with st.expander("Advanced physics"):
        lwc = st.slider("Cloud liquid water [g/m³]", 0.05, 0.6, 0.2, 0.05)
        film = st.slider("Melt film to release ice [mm]", 0.0, 1.0, 0.2, 0.1)
        ice_full = st.slider("Ice at which loss is maximal [mm]", 2, 20, 10)

turbine = Turbine(rated_mw=rated, hub_height=hub_h, heated_span=heated_span, heated_width=heated_width)
settings = Settings(q_max=q_max, phi=phi, loss_max=loss_max, ice_full_mm=ice_full, accretion_mm_h=accretion,
                    lwc=lwc, film_mm=film, default_price=price)
planner = Planner(surfaces, anti, turbine, settings)

# ---------------------------------------------------------------- data + plan
try:
    weather = fetch_weather(live, lat, lon, day)
except Exception as e:
    st.error(f"Weather service unavailable: {e}")
    st.stop()
weather = add_hub_conditions(weather, hub_h)
price_src = f"{price:.0f} €/MWh (flat)"
if live and use_spot:
    pr = fetch_prices()
    if pr is not None:
        weather = weather.merge(pr, on="time", how="left")
        price_src = "Finnish day-ahead spot price"

plan, summary = compare(planner, weather)
plan["local"] = plan["time"].dt.tz_convert("Europe/Helsinki")


def fmt(t):
    return t.strftime("%a %d %b %H:%M")


# ---------------------------------------------------------------- hero
first = plan[plan["action"].isin(["anti-ice", "de-ice", "curtail"])].head(1)
n_icing = int(plan["icing"].sum())
if n_icing == 0:
    headline, sub = "No icing expected — heaters stay off", "Hub-height temperature and humidity do not indicate in-cloud icing in the next 48 hours."
elif first.empty:
    headline, sub = "Let it ice — heating does not pay off", "Too little wind to save, or the heater is too weak for these conditions."
else:
    r0 = first.iloc[0]
    headline = f"{ACTION_TEXT[r0.action]} — {fmt(r0.local)}"
    sub = r0.note
p_row = summary.set_index("strategy")
st.markdown(f"""
<div class="hero"><h2>❄️ {headline}</h2>
<div class="explain">{sub}</div>
<div style="margin-top:8px"><span class="chip">📍 {site} ({lat:.2f}, {lon:.2f})</span>
<span class="chip">🌦 {'Open-Meteo forecast' if live else 'Open-Meteo archive (ERA5)'}</span>
<span class="chip">💶 {price_src}</span>
<span class="chip">🧊 {n_icing} icing hours in 48 h</span>
<span class="chip">🧮 FEM: Quanscient Allsolve (precomputed response surfaces)</span></div></div>
""", unsafe_allow_html=True)

pl, nv, al = p_row.loc["Planner"], p_row.loc["Never heat"], p_row.loc["Always heat when icing"]
c = st.columns(4)
c[0].metric("Planner net revenue (48 h)", f"{pl.revenue_eur:,.0f} €", f"{pl.vs_never_eur:+,.0f} € vs never heating")
c[1].metric("vs. 'always heat when icing'", f"{pl.revenue_eur - al.revenue_eur:+,.0f} €",
            f"{(al.heater_mwh - pl.heater_mwh) * 1000:,.0f} kWh less heater energy", delta_color="off")
c[2].metric("Heater energy (planner)", f"{pl.heater_mwh * 1000:,.0f} kWh")
c[3].metric("Hours with iced blades", f"{int(pl.iced_hours)} h", f"{int(pl.iced_hours - nv.iced_hours):+d} h vs never heating", delta_color="inverse")

tab_plan, tab_3d, tab_fem, tab_how = st.tabs(["📅 Operating plan", "🧊 3D heat map", "🔬 Why simulation matters", "⚙️ How it works"])

# ---------------------------------------------------------------- tab: plan
with tab_plan:
    st.markdown('<div class="legend">' + "".join(
        f'<span style="background:{col}">{a}</span>' for a, col in ACTION_COLORS.items()) + "</div>", unsafe_allow_html=True)
    x = plan["local"]
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.06, row_heights=[0.38, 0.24, 0.38],
                        specs=[[{}], [{"secondary_y": True}], [{}]],
                        subplot_titles=("Hub-height temperature — blue bands = icing conditions",
                                        "What to do each hour  ·  ice on the blade (line)",
                                        "Production: clean blades (dashed) vs. this plan"))
    lo, hi = min(plan["t_hub"].min(), 0) - 1, max(plan["t_hub"].max(), 0) + 1
    fig.add_trace(go.Bar(x=x + pd.Timedelta(minutes=30), y=np.where(plan["icing"], hi - lo, 0), base=lo, width=3.6e6,
                         marker_color="#93c5fd", opacity=0.45, hoverinfo="skip"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=plan["t_hub"], line=dict(color="#dc2626", width=2.5),
                             hovertemplate="%{y:.1f} °C<extra></extra>"), row=1, col=1)
    fig.add_hline(y=0, line_dash="dot", line_color="#9ca3af", row=1, col=1)
    fig.add_trace(go.Bar(x=x + pd.Timedelta(minutes=30), y=[1] * len(plan), marker_color=[ACTION_COLORS[a] for a in plan["action"]],
                         width=3.6e6, customdata=np.stack([plan["action"], plan["note"]], axis=1),
                         hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]}<extra></extra>"), row=2, col=1)
    fig.add_trace(go.Scatter(x=x, y=plan["ice_end"], line=dict(color="#1e3a8a", width=2), line_shape="hv",
                             hovertemplate="ice %{y:.1f} mm<extra></extra>"), row=2, col=1, secondary_y=True)
    fig.add_trace(go.Scatter(x=x, y=plan["p_clean_mw"], line=dict(color="#9ca3af", dash="dash"),
                             hovertemplate="%{y:.2f} MW<extra>clean</extra>"), row=3, col=1)
    fig.add_trace(go.Scatter(x=x, y=plan["p_mw"], fill="tozeroy", line=dict(color="#4f46e5"),
                             hovertemplate="%{y:.2f} MW<extra>plan</extra>"), row=3, col=1)
    fig.update_yaxes(title_text="°C", row=1, col=1, range=[lo, hi])
    fig.update_yaxes(visible=False, row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="ice mm", row=2, col=1, secondary_y=True, rangemode="tozero")
    fig.update_yaxes(title_text="MW", row=3, col=1)
    fig.update_layout(height=640, showlegend=False, margin=dict(t=40, b=10), bargap=0, plot_bgcolor="#fff")
    st.plotly_chart(fig, width="stretch")
    st.markdown('<div class="explain">Read it top-down: <b>when</b> icing conditions occur (blue bands), <b>what</b> the planner does '
                'each hour (coloured strip — hover for the reason) and how much ice sits on the blades, and <b>what it earns</b> '
                '— the gap between the dashed line and the filled area is production lost to ice or to heating stops.</div>',
                unsafe_allow_html=True)

    st.markdown("#### Strategy comparison over the 48 hours")
    show = summary.rename(columns={"strategy": "Strategy", "production_mwh": "Production [MWh]", "heater_mwh": "Heater energy [MWh]",
                                   "revenue_eur": "Net revenue [€]", "iced_hours": "Iced hours", "vs_never_eur": "Gain vs never [€]"})
    st.dataframe(show.round(2), hide_index=True, width="stretch")
    with st.expander("Hour-by-hour plan"):
        tbl = plan[["local", "t_hub", "wind_hub", "rh", "cloud_low", "price", "icing", "action", "ice_end", "e_kwh", "p_mw", "note"]].copy()
        tbl["local"] = tbl["local"].dt.strftime("%a %H:%M")
        st.dataframe(tbl.round(2), hide_index=True, width="stretch")

# ---------------------------------------------------------------- tab: 3D
with tab_3d:
    designs = list_fields()
    if not designs:
        st.info("No 3D results yet — run build_fields3d.py")
    else:
        top = st.columns([2.2, 2.6, 1.3, 1.4])
        dname = top[0].selectbox("3D design (each one = its own Allsolve 3D run)", [p.name for p in designs],
                                 format_func=lambda n: load_fields(n).label)
        f3 = load_fields(dname)
        focus = plan[plan["action"].isin(["de-ice", "anti-ice", "let ice"])]
        default_row = int(focus.index[0]) if not focus.empty else int(plan["t_hub"].idxmin())
        labels = {int(i): f"{fmt(plan.loc[i, 'local'])} · {plan.loc[i, 't_hub']:.1f} °C · wind {plan.loc[i, 'wind_hub']:.1f} m/s · {plan.loc[i, 'action']}"
                  for i in plan.index}
        i = top[1].selectbox("Weather of hour", list(labels), index=default_row, format_func=labels.get)
        spinning = top[2].radio("Rotor while heating", ["spinning", "stopped"]) == "spinning"
        q3 = top[3].slider("Heater power [W/m²]", 1000, 6000, q_max, 250, key="q3")
        row = plan.loc[i]

        # every heated zone along the blade sees its own airspeed -> own h -> own 3D field
        zr = turbine.zone_radii()
        zone = []
        for r_frac in zr:
            v = turbine.relative_speed(row.wind_hub, spinning, r_frac)
            h = h_cylinder(v, D_ICE10, row.t_hub)
            T = f3.field(row.t_hub, q3, h)
            zone.append(dict(r=r_frac, v=v, h=h, T=T, rel=f3.released_fraction(T)))
        released = np.array([z["rel"] for z in zone])
        free_at = [next((t for t, r in zip(f3.times, z["rel"]) if r >= 0.995), np.inf) for z in zone]
        worst = max(range(len(zone)), key=lambda z: (free_at[z], -zone[z]["rel"][-1], z))  # slowest zone, ties -> tip
        zw = zone[worst]
        t_free = None if np.isinf(free_at[worst]) else free_at[worst]
        k0 = int(np.argmax(zw["rel"] >= 0.995)) if t_free is not None else len(f3.times) - 1
        gap_min = float(zw["T"][-1, f3.gap].min())

        tc1, tc2 = st.columns([4, 1])
        k_sel = tc1.select_slider("Minutes since the heater was switched on", options=list(range(len(f3.times))), value=k0,
                                  format_func=lambda kk: f"{f3.times[kk] / 60:.0f} min", key=f"time-{dname}-{lat}-{day}-{i}-{spinning}-{q3}-{k0}")
        animate = tc2.toggle("▶ Animate", help="Render all frames with a play button (heavier page)")
        k = st.columns(4)
        k[0].metric("Slowest zone", f"r/R = {zw['r']:.2f}", f"{zw['v']:.0f} m/s airspeed · h = {zw['h']:.0f} W/m²K", delta_color="off")
        k[1].metric("Ice over the mats released", f"{zw['rel'][-1]:.0%}", f"after {f3.times[-1] / 60:.0f} min", delta_color="off")
        k[2].metric("All ice over the mats free after", "not within 20 min" if t_free is None else f"{t_free / 60:.0f} min")
        k[3].metric("Coldest point between the mats", f"{gap_min:.1f} °C", "ice stays bonded there" if gap_min < 0 else "gap clears too",
                    delta_color="off")

        a, b = st.columns(2)
        with a:
            st.markdown(f"**Leading edge of the slowest zone — Allsolve 3D field** · {f3.label}")
            st.plotly_chart(segment_figure(f3, zw["T"], k_sel, animate=animate), width="stretch")
        with b:
            st.markdown(f"**Whole rotor** — {turbine.n_zones} heated zones per blade, each with its own airspeed")
            st.plotly_chart(turbine_figure(zr, released, f3.times, k_sel, heated_span, turbine.rotor_radius, hub_h, animate=animate),
                            width="stretch")
        st.markdown('<div class="explain">The time slider starts at the moment the slowest zone is free (or 20 min) — move it, or switch on '
                    '<b>Animate</b> and press play to watch from heater-on. Left: colour = temperature where the ice touches the blade, the translucent shell = ice still '
                    'attached. Ice outside the heated arc (the two flanks) and at the unheated segment ends never melts — that is '
                    'real, there is no heater there. Right: each zone shows how much of its ice has let go. The tip moves fastest '
                    'through the air, cools most and frees last. Rotor and blade shapes are schematic; the zone colours come from '
                    'the 3D FEM field evaluated at each zone\'s airspeed.</div>', unsafe_allow_html=True)

        f5 = go.Figure()
        for z in zone:
            f5.add_trace(go.Scatter(x=f3.times / 60, y=z["rel"] * 100, name=f"r/R {z['r']:.2f} ({z['v']:.0f} m/s)",
                                    hovertemplate="%{x:.0f} min: %{y:.0f} %<extra></extra>"))
        f5.update_layout(height=280, margin=dict(t=40, b=10), title="Share of the ice over the heater mats that has let go — per blade zone",
                         xaxis_title="minutes since heater on", yaxis_title="%", yaxis_range=[0, 102], plot_bgcolor="#fff",
                         legend=dict(orientation="h", y=-0.3))
        st.plotly_chart(f5, width="stretch")

        st.markdown("#### Run Allsolve now")
        v1, v2 = st.columns(2)
        with v1:
            st.markdown(f"**Check this hour with a fresh simulation** (~20 s). Runs the 2D model in the cloud at exactly "
                        f"{row.t_hub:.1f} °C, h = {zw['h']:.0f} W/m²K, {q3} W/m² — no response surface, no scaling — and compares "
                        "it with what the app predicted.")
            if st.button("▶ Run exact simulation in Allsolve", key="exact"):
                with st.status("Running in the Allsolve cloud…", expanded=True) as stat:
                    res = run_exact(Design(t_ice=0.010), phi, zw["h"], float(row.t_hub), float(q3), t_end=1800, log=st.write)
                    stat.update(label=f"Fresh Allsolve run finished in {res['wall_time_s']:.0f} s", state="complete")
                st.session_state["exact_result"] = (res, float(row.t_hub), float(q3), zw["h"])
            if "exact_result" in st.session_state:
                res, tc_, q_, h_ = st.session_state["exact_result"]
                pred = surfaces[10.0].evaluate(tc_, q_, h_, phi)
                fx = go.Figure()
                for kk, ang in enumerate(res["angles"]):
                    if ang < 0 or kk % 2:
                        continue
                    fx.add_trace(go.Scatter(x=np.array(res["times"]) / 60, y=res["curves"][kk], name=f"{ang:.0f}° fresh run",
                                            line=dict(width=3)))
                    fx.add_trace(go.Scatter(x=pred.times / 60, y=pred.curves[kk], name=f"{ang:.0f}° app prediction",
                                            line=dict(dash="dot", color="#111827", width=1.5)))
                fx.add_hline(y=0, line_dash="dash", line_color="#9ca3af")
                fx.update_layout(height=320, margin=dict(t=30, b=10), xaxis_range=[0, 30], plot_bgcolor="#fff",
                                 title="Ice/blade interface temperature: fresh run (solid) vs. app (dotted)",
                                 xaxis_title="min", yaxis_title="°C", legend=dict(font=dict(size=10)))
                st.plotly_chart(fx, width="stretch")
                st.caption(f"[Open this run in Allsolve]({res['project_url']})")
        with v2:
            st.markdown("**Simulate a new 3D heater design** (~3 min). Builds the 3D leading edge with your heater gap and "
                        "coverage, solves three airflow cases and downloads the temperature field every minute.")
            g1, g2 = st.columns(2)
            new_gap = g1.slider("Gap between heater mats [cm]", 0.5, 6.0, 2.0, 0.5)
            new_phi = g2.select_slider("Coverage", options=phis, value=phi, format_func=lambda p: f"±{p:.0f}°", key="newphi")
            if st.button("▶ Run new 3D design in Allsolve", key="new3d"):
                with st.status("Running the 3D model in the Allsolve cloud…", expanded=True) as stat:
                    build_fields(Design(), phi=new_phi, gap=new_gap / 100, log=st.write)
                    load_fields.cache_clear()
                    stat.update(label="3D design ready — pick it in the 3D design list above", state="complete")

# ---------------------------------------------------------------- tab: why FEM
with tab_fem:
    st.markdown("A hand calculation looks at one point of the blade. The finite-element model sees the whole leading edge — "
                "and the places that warm up last decide whether the ice actually comes off.")
    icing_rows = plan[plan["icing"]]
    ref = plan.loc[icing_rows.index[0]] if not icing_rows.empty else plan.loc[plan["t_hub"].idxmin()]
    t_c, wind = float(ref.t_hub), float(ref.wind_hub)
    st.caption(f"Conditions of {fmt(ref.local)}: {t_c:.1f} °C, wind {wind:.1f} m/s, rotor spinning, heater {q_max} W/m², coverage ±{phi:.0f}°.")
    a, b, c3 = st.columns(3)
    o = planner.deice(t_c, wind, 10.0, True)
    with a:
        st.markdown("**1 · How long a de-icing cycle takes**")
        if o.t_release:
            f6 = go.Figure(go.Bar(x=["1D estimate (nose only)", "FEM (whole heated zone)"], y=[o.t_nose / 60, o.t_release / 60],
                                  marker_color=["#9ca3af", "#4f46e5"], text=[f"{o.t_nose / 60:.1f} min", f"{o.t_release / 60:.1f} min"],
                                  textposition="outside"))
            f6.update_layout(height=300, margin=dict(t=10, b=10), yaxis_title="min", plot_bgcolor="#fff")
            st.plotly_chart(f6, width="stretch")
            st.caption(f"Ice over the heater edge (±{o.last_angle:.0f}°) lets go last. A controller using the 1D time stops too early.")
        else:
            st.warning("The heater is too weak to release the ice while spinning in these conditions — stop the rotor or add power.")
    with b:
        st.markdown("**2 · Power to keep the blade ice-free**")
        q_fem = planner.anti_power(t_c, wind)
        v_rel = turbine.relative_speed(wind, True)
        h_eff = h_cylinder(v_rel, planner._d_clean, t_c) + lwc * 1e-3 * settings.collection * v_rel * 4186
        q_1d = h_eff * max(0.0, -t_c)
        f7 = go.Figure(go.Bar(x=["1D: h·ΔT", "FEM: coldest point over heater"], y=[q_1d, q_fem], marker_color=["#9ca3af", "#f59e0b"],
                              text=[f"{q_1d:.0f}", f"{q_fem:.0f}"], textposition="outside"))
        f7.update_layout(height=300, margin=dict(t=10, b=10), yaxis_title="W/m² needed", plot_bgcolor="#fff")
        st.plotly_chart(f7, width="stretch")
        st.caption("Heat leaks sideways into the unheated laminate, so the heater edge needs more power to stay above 0 °C.")
    with c3:
        st.markdown("**3 · Heater coverage trade-off**")
        srf = surfaces[10.0]
        rows = []
        for ph in srf.phis:
            r3 = srf.evaluate(t_c, q_max, o.h, ph)
            t = None if r3.t_release is None else r3.t_release + settings.film_time(q_max)
            area = turbine.heated_span * turbine.blades * heated_width * ph / 60
            rows.append({"heater": f"±{ph:.0f}°", "ice shed": f"{ph / 90:.0%}",
                         "cycle": "never" if t is None else f"{t / 60:.1f} min",
                         "kWh": None if t is None else round(q_max * area * t / 3.6e6, 1)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("A wider heater sheds more of the iced nose but heats more area, so each cycle costs more energy. "
                   "Cycle time depends on where the coldest spot ends up — the FEM decides, not a rule of thumb.")

# ---------------------------------------------------------------- tab: how it works
with tab_how:
    st.markdown("""
#### Does the app simulate every time?
Two kinds of questions, two ways of using Allsolve:

| Question | How the app answers it | Allsolve run |
|---|---|---|
| *Operations:* what to do in each of the next 48 hours, at 5 zones along each blade | evaluates FEM results already computed for this blade design | none — instant (240 evaluations per page load) |
| *Check:* is the fast answer right for this exact hour? | **Run exact simulation** button (3D tab) — new 2D model at the exact temperature, airflow and power | ~20 s |
| *Design:* what if the heater mats had a 4 cm gap, or covered ±45°? | **Run new 3D design** button (3D tab) — new 3D geometry, mesh and solve | ~3 min |
| *New blade / layers / ice grid* | `build_surface.py`, `build_anti.py` | ~1 min each |

This is how simulation is used in industry, too: an operator re-planning a whole wind farm every hour cannot wait for
hundreds of cloud solves, so the physics is solved once per design (a *reduced-order model* / digital twin) and re-run
when the design changes or a result needs checking. A fresh exact run matched the app's answer within 1–3 % (release
times 360 / 145 / 130 s fresh vs. 356 / 142 / 130 s from the response surface).

#### Why does the page update instantly when I change the location?
The heavy physics runs **once per blade design** in the Quanscient Allsolve cloud and is stored as a *response surface*
(the ~60 s is that cloud job, not a page load). Heat conduction here is linear, so a temperature field computed at a
reference heater power and 0 °C scales exactly to any outdoor temperature and heater power:
**T = T_outdoor + (q / q_ref) · ΔT_ref(h)**. Only the airflow cooling (h) and the geometry need separate simulations — each
is one sweep job. Changing location, date or price only changes the weather and money fed into these FEM results, so the
48 hourly decisions take milliseconds. Changing the blade design (layers, ice thickness grid, heater gap) needs a new cloud run.
""")
    jobs = []
    for p in sorted(CACHE_DIR.glob("surface_*.json")):
        m = json.loads(p.read_text())
        jobs.append({"model": f"2D de-icing, transient, ice {m['design']['t_ice'] * 1000:.0f} mm",
                     "simulations": len(m["spec"]["phis"]) * len(m["spec"]["hs"]), "cloud wall time": f"{m['wall_time_s']} s",
                     "Allsolve project": m["project_url"]})
    am = anti.meta
    jobs.append({"model": "2D anti-icing, steady state, ice-free", "simulations": len(am["phis"]) * len(am["hs"]),
                 "cloud wall time": f"{am['wall_time_s']} s", "Allsolve project": am["project_url"]})
    for fp in list_fields():
        f_ = load_fields(fp.name)
        jobs.append({"model": f"3D leading-edge segment, {f_.label}, transient", "simulations": len(f_.hs),
                     "cloud wall time": f"{f_.meta['wall_time_s']} s", "Allsolve project": f_.meta["project_url"]})
    st.dataframe(pd.DataFrame(jobs), hide_index=True, width="stretch",
                 column_config={"Allsolve project": st.column_config.LinkColumn(display_text="open in Allsolve")})
    st.markdown(f"""
#### Where the inputs come from
| Input | Source |
|---|---|
| Temperature, humidity, low cloud, wind at 80–120 m | Open-Meteo — forecast API (live) or ERA5 archive (replay); hub temperature via −6.5 K/km |
| Icing hours | Rule of thumb for in-cloud icing: hub temperature ≤ 0.5 °C **and** humidity ≥ 95 % or low cloud ≥ 90 % |
| Ice thickness | **Not measured** — grows {accretion} mm/h during icing hours (setting), melts 1 mm per °C·h above 0 °C. A real deployment would read the turbine's ice detector. |
| Electricity price | porssisahko.net (Finnish day-ahead, VAT removed) or the price you set |
| Blade layers & materials | Typical carbon-heater leading edge: GFRP shell 6 mm, carbon mat 0.5 mm, cover 1.5 mm, glaze ice |

#### Physics in the FEM models
- Heat conduction through GFRP shell · carbon heater mat · cover laminate · ice; heater as a volumetric heat source.
- Airflow cooling as a convection boundary; h from a cylinder-in-cross-flow correlation at the airspeed the blade sees
  (spinning: wind + rotation, evaluated in {turbine.n_zones} zones along the heated span; stopped: wind only). Droplets add cooling while icing.
- Ice is released when the whole ice/blade interface over the heater exceeds 0 °C and a {film} mm water film has melted.
- Not modelled: phase change inside the ice, ice-throw mechanics, real airfoil shape, turbine control limits. Generic {rated} MW power curve.
""")

st.caption("Built on the Quanscient Allsolve SDK · Open-Meteo · porssisahko.net — hackathon prototype, not for operational use.")
