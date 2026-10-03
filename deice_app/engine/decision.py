"""Turbine, airflow, ice state and economics: turns weather + FEM responses into an hourly operating plan.

Every hour the planner picks one action:
  clean     – no ice, nothing to do
  let ice   – icing conditions, heaters off: ice grows, production loss grows with ice thickness
  anti-ice  – icing conditions, heaters on just enough to keep the heated surface >= 0 °C (FEM steady state)
  de-ice    – after icing, one heating cycle until the ice over the heater is released (FEM transient)
  wait      – ice on the blade, but de-icing is not worth it now (or not possible)
  curtail   – negative spot price: producing costs money, turbine stopped, heaters off

Main assumptions (shown in the app):
  - The heated span is split into zones along the blade. Each zone sees its own airspeed
    (spinning: sqrt(V² + (ω r)²); stopped: V), hence its own h, ice growth and heater demand. Zones are
    controlled separately; a de-icing cycle lasts until the slowest zone has shed its ice.
  - External h: leading edge as a cylinder in cross-flow (Churchill–Bernstein) at the zone airspeed.
    Supercooled droplets add h_w = LWC·β·V·c_w (anti-icing only).
  - Ice grows at a fixed rate (quoted at the middle zone, proportional to airspeed along the blade) during icing
    hours; production loss = loss_max · min(1, ice / ice_full).
  - Ice melts by itself at 1 mm per degree-hour above 0 °C.
  - De-icing: ice released when the whole interface over the heater is >= 0 °C plus a thin water film melted.
  - Heater energy is valued at the same hourly price as production.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .fem_anti import AntiSurface
from .surface import Surface


@dataclass
class Turbine:
    rated_mw: float = 4.2
    cut_in: float = 3.0
    rated_speed: float = 11.5
    cut_out: float = 25.0
    hub_height: float = 120.0
    rotor_radius: float = 75.0  # m
    tip_speed_max: float = 85.0  # m/s
    tsr: float = 8.0  # tip speed ratio below rated
    heated_span: float = 25.0  # heated outer length per blade [m]
    heated_width: float = 0.5  # heated chord-wise width per blade [m]
    blades: int = 3
    n_zones: int = 5

    @property
    def heated_area(self) -> float:
        return self.heated_span * self.heated_width * self.blades

    def zone_radii(self) -> np.ndarray:
        """Radius fraction r/R at the centre of each heated zone (root → tip)."""
        r0 = 1 - self.heated_span / self.rotor_radius
        edges = np.linspace(r0, 1, self.n_zones + 1)
        return (edges[:-1] + edges[1:]) / 2

    @property
    def zone_area(self) -> float:
        return self.heated_area / self.n_zones

    def power_mw(self, v: float) -> float:
        if v < self.cut_in or v >= self.cut_out:
            return 0.0
        if v >= self.rated_speed:
            return self.rated_mw
        return self.rated_mw * (v**3 - self.cut_in**3) / (self.rated_speed**3 - self.cut_in**3)

    def relative_speed(self, v: float, spinning: bool, r_frac: float = 0.8) -> float:
        if not spinning or v < self.cut_in or v >= self.cut_out:
            return max(v, 1.0)
        tip = min(self.tsr * v, self.tip_speed_max)
        return math.hypot(v, r_frac * tip)

    def ice_factors(self) -> np.ndarray:
        """Ice thickness per zone relative to the middle zone (accretion ∝ airspeed, spinning at 8 m/s)."""
        v = np.array([self.relative_speed(8.0, True, r) for r in self.zone_radii()])
        return v / v[len(v) // 2]


def h_cylinder(v: float, d: float, t_c: float) -> float:
    """Average h on a cylinder in cross-flow (Churchill–Bernstein) [W/m²K]."""
    tk = t_c + 273.15
    k = 0.0241 * (tk / 273.15) ** 0.81
    nu = 1.33e-5 * (tk / 273.15) ** 1.75
    pr = 0.71
    re = v * d / nu
    nu_d = 0.3 + (0.62 * re**0.5 * pr ** (1 / 3)) / (1 + (0.4 / pr) ** (2 / 3)) ** 0.25 * (1 + (re / 282000) ** 0.625) ** 0.8
    return nu_d * k / d


@dataclass
class Settings:
    q_max: float = 3000.0  # installed heater power density [W/m²]
    phi: float = 60.0  # heater half-angle [deg]
    loss_max: float = 0.4  # production lost with a fully iced rotor
    ice_full_mm: float = 10.0  # ice thickness at which the loss reaches loss_max
    accretion_mm_h: float = 1.5  # ice growth during icing hours
    lwc: float = 0.2  # liquid water content in cloud [g/m³]
    collection: float = 0.6  # droplet collection efficiency
    film_mm: float = 0.2  # melt film needed to break adhesion
    default_price: float = 60.0  # €/MWh where no spot price is available

    def film_time(self, q: float) -> float:
        return 917 * 334e3 * self.film_mm / 1000 / q  # [s]


@dataclass
class DeiceOption:
    spinning: bool
    t_release: float | None  # slowest zone, whole heated arc released [s] incl. melt film
    t_nose: float | None  # 1D-style estimate: nose point of the slowest zone [s]
    last_angle: float | None  # where the ice lets go last in the slowest zone [deg from nose]
    h: float  # h of the slowest zone
    v_rel: float  # airspeed of the slowest zone
    e_kwh: float = math.inf  # heater energy, zones switched off individually when released
    zones: list = None  # per zone: dict(r, v_rel, h, ice_mm, t_release)


class Planner:
    def __init__(self, surfaces: dict[float, Surface], anti: AntiSurface, turbine: Turbine, s: Settings):
        self.surfaces = dict(sorted(surfaces.items()))  # ice thickness [mm] -> de-icing response surface
        self.anti, self.turbine, self.s = anti, turbine, s
        d = next(iter(self.surfaces.values())).meta["design"]
        self._d_clean = 2 * (d["r_le"] + d["t_heater"] + d["t_cover"])  # ice-free leading-edge diameter [m]

    # ---------------------------------------------------------------- physics helpers
    def surface_for(self, ice_mm: float) -> tuple[float, Surface]:
        """Smallest cached ice thickness >= actual ice (conservative), else the thickest."""
        for mm, srf in self.surfaces.items():
            if ice_mm <= mm + 1e-9:
                return mm, srf
        return next(reversed(self.surfaces.items()))

    def deice(self, t_c: float, wind: float, ice_mm: float, spinning: bool, q: float | None = None) -> DeiceOption:
        """De-icing cycle over all heated zones. ice_mm is the ice at the middle zone."""
        q = q or self.s.q_max
        film = self.s.film_time(q)
        zones = []
        for r_frac, f in zip(self.turbine.zone_radii(), self.turbine.ice_factors()):
            ice_z = ice_mm * f
            _, srf = self.surface_for(ice_z)
            v_rel = self.turbine.relative_speed(wind, spinning, r_frac)
            h = h_cylinder(v_rel, srf.ice_outer_diameter(), t_c)
            res = srf.evaluate(t_c, q, h, self.s.phi)
            t = None if res.t_release is None else res.t_release + film
            z = dict(r=r_frac, v_rel=v_rel, h=h, ice_mm=ice_z, t_release=t,
                     t_nose=None if res.t_nose is None else res.t_nose + film, last_angle=res.last_angle)
            zones.append(z)
        if any(z["t_release"] is None for z in zones):
            worst = next(z for z in zones[::-1] if z["t_release"] is None)
            return DeiceOption(spinning, None, None, None, worst["h"], worst["v_rel"], math.inf, zones)
        worst = max(zones, key=lambda z: z["t_release"])
        e = sum(q * self.turbine.zone_area * z["t_release"] for z in zones) / 3.6e6
        return DeiceOption(spinning, worst["t_release"], worst["t_nose"], worst["last_angle"], worst["h"], worst["v_rel"], e, zones)

    def anti_zones(self, t_c: float, wind: float) -> list[dict]:
        """Running-wet anti-icing power per zone while spinning [W/m²]."""
        out = []
        for r_frac in self.turbine.zone_radii():
            v_rel = self.turbine.relative_speed(wind, True, r_frac)
            h = h_cylinder(v_rel, self._d_clean, t_c)
            h_w = self.s.lwc * 1e-3 * self.s.collection * v_rel * 4186  # droplet impingement as extra h
            out.append(dict(r=r_frac, v_rel=v_rel, h=h + h_w, q=self.anti.q_needed(t_c, h + h_w, self.s.phi)))
        return out

    def anti_power(self, t_c: float, wind: float) -> float:
        """Highest zone power density needed for anti-icing [W/m²] (decides feasibility)."""
        return max(z["q"] for z in self.anti_zones(t_c, wind))

    def loss_fraction(self, ice_mm: float) -> float:
        return self.s.loss_max * min(1.0, ice_mm / self.s.ice_full_mm)

    # ---------------------------------------------------------------- planning
    def run(self, weather: pd.DataFrame, policy: str = "planner") -> pd.DataFrame:
        """Simulate the horizon hour by hour. policy: 'planner' | 'never' | 'always'."""
        df = weather.copy().reset_index(drop=True)
        if "price" not in df:
            df["price"] = np.nan
        df["price"] = df["price"].fillna(self.s.default_price)
        df["p_clean_mw"] = [self.turbine.power_mw(v) for v in df["wind_hub"]]
        smart = policy == "planner"
        ice = 0.0
        rows = []
        for i in range(len(df)):
            r = df.loc[i]
            price, p_clean = r.price, r.p_clean_mw
            out = dict(action="clean", ice_start=ice, heater_kw=0.0, e_kwh=0.0, p_mw=p_clean, note="",
                       t_release=np.nan, t_nose=np.nan, last_angle=np.nan, spinning=True, q_anti=np.nan)

            if smart and price < 0:
                out.update(action="curtail", p_mw=0.0, note="negative price — producing costs money")
                if r.icing:
                    ice += self.s.accretion_mm_h * 0.5  # a stopped rotor collects less ice
                else:
                    ice = max(0.0, ice - max(r.t_hub, 0.0))
            elif r.icing:
                zq = [z["q"] for z in self.anti_zones(r.t_hub, r.wind_hub)]
                q_anti = max(zq)
                out["q_anti"] = q_anti
                anti_ok = q_anti <= self.s.q_max and p_clean > 0
                grow = self.s.accretion_mm_h
                loss_let = self.loss_fraction(ice + grow / 2)
                e_anti = sum(zq) * self.turbine.zone_area / 1000  # kWh during this hour, each zone at its own power
                e_first = 0.0
                if ice > 0 and anti_ok:  # blade already iced: one de-icing cycle first, then keep it clean
                    e_first = self.deice(r.t_hub, r.wind_hub, ice, True).e_kwh
                # letting it ice also means a de-icing cycle later — count it so the choice does not flip-flop
                later = [self.deice(r.t_hub, r.wind_hub, ice + grow, sp) for sp in (True, False)]
                e_later = min((o.e_kwh for o in later if o.t_release), default=0.0)
                saved_kwh = p_clean * 1000 * loss_let + e_later - e_anti - e_first
                choose_anti = anti_ok if policy == "always" else (smart and anti_ok and saved_kwh > 0)
                if choose_anti:
                    out.update(action="anti-ice", heater_kw=e_anti, e_kwh=e_anti + e_first,
                               note=f"{min(zq):.0f}–{q_anti:.0f} W/m² (root→tip) keeps the surface ≥ 0 °C")
                    ice = 0.0
                else:
                    if q_anti > self.s.q_max:
                        why = f"heater too weak at the tip (needs {q_anti:.0f} W/m²)"
                    elif p_clean == 0:
                        why = "too little wind — nothing to save"
                    else:
                        why = f"heating {e_anti:.0f} kWh > saving {p_clean * 1000 * loss_let:.0f} kWh"
                    out.update(action="let ice", p_mw=p_clean * (1 - loss_let), note=why if smart else "")
                    ice += grow
            elif ice > 0:
                choice = self._deice_choice(df, i, ice, policy)
                if choice is not None:
                    o, e = choice
                    frac = o.t_release / 3600
                    loss = self.loss_fraction(ice)
                    p = p_clean * (1 - loss * frac) if o.spinning else p_clean * (1 - frac)
                    out.update(action="de-ice", e_kwh=e, heater_kw=e / max(frac, 1e-9) if frac < 1 else e, p_mw=p,
                               t_release=o.t_release, t_nose=o.t_nose, last_angle=o.last_angle, spinning=o.spinning,
                               note=f"{o.t_release / 60:.1f} min, " + ("rotor spinning" if o.spinning else "rotor stopped"))
                    ice = 0.0
                else:
                    melt = max(r.t_hub, 0.0)  # mm per hour
                    out.update(action="wait", p_mw=p_clean * (1 - self.loss_fraction(ice)),
                               note=("melting naturally" if melt > 0 else "later is better / not feasible") if smart else "")
                    ice = max(0.0, ice - melt)
            out["ice_end"] = ice
            rows.append(out)

        res = pd.concat([df, pd.DataFrame(rows)], axis=1)
        res["revenue_eur"] = (res["p_mw"] - res["e_kwh"] / 1000) * res["price"]
        return res

    def _deice_choice(self, df: pd.DataFrame, i: int, ice: float, policy: str) -> tuple[DeiceOption, float] | None:
        """Whether to run a de-icing cycle at hour i, and how. Returns (option, heater kWh) or None."""
        if policy == "never":
            return None
        n = len(df)
        nxt = next((j for j in range(i + 1, n) if df.loc[j, "icing"]), n)
        loss = self.loss_fraction(ice)

        def best_at(j: int):
            r = df.loc[j]
            best = None
            for spinning in (True, False):
                o = self.deice(r.t_hub, r.wind_hub, ice, spinning)
                if o.t_release is None:
                    continue
                frac = o.t_release / 3600
                e = o.e_kwh
                stop_kwh = 0.0 if spinning else r.p_clean_mw * 1000 * (1 - loss) * frac
                gain = sum(df.loc[k, "p_clean_mw"] * 1000 * loss * (1 - (frac if k == j else 0)) * df.loc[k, "price"]
                           for k in range(j, nxt)) / 1000
                net = gain - (e + stop_kwh) / 1000 * r.price
                if best is None or net > best[0]:
                    best = (net, o, e)
            return best

        now = best_at(i)
        if now is None:
            return None
        if policy == "always":
            return now[1], now[2]
        later = [best_at(j) for j in range(i + 1, min(nxt, i + 6))]
        later_best = max((b[0] for b in later if b is not None), default=-math.inf)
        if now[0] > 0 and now[0] >= later_best:
            return now[1], now[2]
        return None


def compare(planner: Planner, weather: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run the planner and two naive baselines; return (planner plan, summary table)."""
    plans = {name: planner.run(weather, pol) for name, pol in
             [("Planner", "planner"), ("Never heat", "never"), ("Always heat when icing", "always")]}
    summary = pd.DataFrame([{
        "strategy": name,
        "production_mwh": p["p_mw"].sum(),
        "heater_mwh": p["e_kwh"].sum() / 1000,
        "revenue_eur": p["revenue_eur"].sum(),
        "iced_hours": int((p["ice_start"] > 0).sum()),
    } for name, p in plans.items()])
    base = summary.loc[summary.strategy == "Never heat", "revenue_eur"].iloc[0]
    summary["vs_never_eur"] = summary["revenue_eur"] - base
    return plans["Planner"], summary
