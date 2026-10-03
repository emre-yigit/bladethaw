"""Evaluate the cached FEM response surface for any ambient temperature, heater power and h.

T_iface(sector, t) = T_amb + (q / q_ref) * dT_ref(sector, t; h, phi)

h is interpolated linearly in log(h) between the swept values; phi must be one of the swept values.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .fem import CACHE_DIR


@dataclass
class DeiceResult:
    t_release: float | None  # time until every heated-zone interface point is > 0 °C [s]; None = never
    t_nose: float | None  # same, but only the nose sector (what a 1D model at the nose would predict) [s]
    sector_times: list[float | None]  # per-sector time to 0 °C [s]
    sector_angles: list[float]  # sector centre angles from nose [deg]
    heated: list[bool]  # sector lies over the heater
    last_angle: float | None  # angle of the heated sector that releases last [deg]
    times: np.ndarray  # [s]
    curves: np.ndarray  # interface min temperature per sector [°C], shape (sectors, times)


class Surface:
    def __init__(self, path: Path):
        d = json.loads(path.read_text())
        self.meta = d
        self.q_ref = d["q_ref"]
        self.times = np.array(d["times"])
        self.angles = d["sector_angles"]
        self.phis = sorted(float(p) for p in d["surface"])
        self.hs = sorted(float(h) for h in next(iter(d["surface"].values())))
        self._data = {
            float(p): np.array([d["surface"][p][f"{h:g}"] for h in self.hs])  # (n_h, sectors, times)
            for p in d["surface"]
        }

    def dT_ref(self, phi: float, h: float) -> np.ndarray:
        """Temperature rise above ambient at q_ref, shape (sectors, times)."""
        cube = self._data[float(phi)]
        lh = np.log(np.clip(h, self.hs[0], self.hs[-1]))
        lhs = np.log(self.hs)
        i = int(np.clip(np.searchsorted(lhs, lh) - 1, 0, len(lhs) - 2))
        w = (lh - lhs[i]) / (lhs[i + 1] - lhs[i])
        return (1 - w) * cube[i] + w * cube[i + 1]

    def evaluate(self, t_amb_c: float, q: float, h: float, phi: float) -> DeiceResult:
        curves = t_amb_c + (q / self.q_ref) * self.dT_ref(phi, h)
        heated = [abs(a) < phi for a in self.angles]

        def first_above_zero(c: np.ndarray) -> float | None:
            idx = np.argmax(c >= 0.0)
            if c[idx] < 0.0:
                return None
            if idx == 0:
                return 0.0
            # linear interpolation between steps
            t0, t1, c0, c1 = self.times[idx - 1], self.times[idx], c[idx - 1], c[idx]
            return float(t0 + (0.0 - c0) * (t1 - t0) / (c1 - c0))

        sector_times = [first_above_zero(c) for c in curves]
        heated_times = [t for t, hz in zip(sector_times, heated) if hz]
        t_release = None if any(t is None for t in heated_times) else max(heated_times)
        nose = int(np.argmin(np.abs(self.angles)))
        last_angle = None
        if t_release is not None:
            last_angle = max((abs(a) for a, t, hz in zip(self.angles, sector_times, heated) if hz and t == t_release), default=None)
        return DeiceResult(
            t_release=t_release, t_nose=sector_times[nose], sector_times=sector_times,
            sector_angles=self.angles, heated=heated, last_angle=last_angle,
            times=self.times, curves=curves,
        )

    def heater_arc_length(self, phi: float) -> float:
        """Heated arc per metre of span [m] (heater mid-plane)."""
        d = self.meta["design"]
        return (d["r_le"] + d["t_heater"] / 2) * 2 * math.radians(phi)

    def ice_outer_diameter(self) -> float:
        d = self.meta["design"]
        return 2 * (d["r_le"] + d["t_heater"] + d["t_cover"] + d["t_ice"])


@lru_cache(maxsize=4)
def load_surface(name: str | None = None) -> Surface:
    if name:
        return Surface(CACHE_DIR / name)
    files = sorted(CACHE_DIR.glob("surface_*.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise FileNotFoundError("No response surface in cache/ — run build_surface.py first")
    return Surface(files[-1])


def load_all_surfaces() -> dict[float, Surface]:
    """All cached de-icing surfaces keyed by ice thickness [mm]."""
    out = {}
    for path in CACHE_DIR.glob("surface_*.json"):
        srf = load_surface(path.name)
        out[round(srf.meta["design"]["t_ice"] * 1000, 1)] = srf
    if not out:
        raise FileNotFoundError("No response surface in cache/ — run build_surface.py first")
    return dict(sorted(out.items()))
