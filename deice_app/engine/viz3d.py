"""3D heat-map figures built from the cached Allsolve 3D field frames.

T(x, t) = T_amb + (q / q_ref) * dT_ref(x, t; h), with dT_ref interpolated in log h between the swept h values.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
import plotly.graph_objects as go

from .fem import CACHE_DIR

# blue = frozen to the blade, white = 0 °C, red = released
COLORSCALE = [[0.0, "#1e3a8a"], [0.35, "#60a5fa"], [0.5, "#f8fafc"], [0.65, "#fca5a5"], [1.0, "#b91c1c"]]
ICE_COLOR = "#e0f2fe"


class Fields3D:
    def __init__(self, path: Path):
        d = np.load(path)
        self.path = path
        self.meta = json.loads(str(d["meta"]))
        self.times, self.hs = d["times"], d["hs"]
        pts = d["points"]
        # the export repeats vertices per triangle: deduplicate for a light-weight browser mesh
        uniq, first, inv = np.unique(np.round(pts, 6), axis=0, return_index=True, return_inverse=True)
        self.points = uniq.astype(np.float32)
        self.tri = inv.reshape(-1, 3)
        self.dT = d["dT"][:, :, first]  # (n_h, n_frames, n_points)
        p, m = self.points, self.meta
        self.angle = np.degrees(np.arctan2(p[:, 1], -p[:, 0]))  # 0 at the nose
        self.z = p[:, 2]
        over = np.abs(self.angle) <= m["phi"] - 1
        mid = m["seg_l"] / 2
        self.heated = over & (self.z > m["edge"]) & (self.z < m["seg_l"] - m["edge"]) & (np.abs(self.z - mid) > m["gap"] / 2)
        self.gap = over & (np.abs(self.z - mid) < m["gap"] / 2 - 1e-3)

    @property
    def label(self) -> str:
        m = self.meta
        return f"heater ±{m['phi']:.0f}°, gap between mats {m['gap'] * 100:.0f} cm"

    def field(self, t_amb: float, q: float, h: float) -> np.ndarray:
        """Interface temperature [°C], shape (n_frames, n_points)."""
        lh = np.log(np.clip(h, self.hs[0], self.hs[-1]))
        lhs = np.log(self.hs)
        i = int(np.clip(np.searchsorted(lhs, lh) - 1, 0, len(lhs) - 2))
        w = (lh - lhs[i]) / (lhs[i + 1] - lhs[i])
        dT = (1 - w) * self.dT[i] + w * self.dT[i + 1]
        return t_amb + (q / self.meta["q_ref"]) * dT

    def released_fraction(self, T: np.ndarray) -> np.ndarray:
        return (T[:, self.heated] >= 0).mean(axis=1)


def list_fields() -> list[Path]:
    """Readable 3D result files (a file still being written is skipped)."""
    ok = []
    for p in sorted(CACHE_DIR.glob("fields3d_*.npz")):
        try:
            with np.load(p) as d:
                d["meta"]
            ok.append(p)
        except Exception:
            continue
    return ok


@lru_cache(maxsize=6)
def load_fields(name: str | None = None) -> Fields3D | None:
    files = list_fields()
    if not files:
        return None
    return Fields3D(CACHE_DIR / name if name else files[0])


def _slider(times, active):
    steps = [dict(method="animate", label=f"{t / 60:.0f}",
                  args=[[str(k)], dict(mode="immediate", frame=dict(duration=0, redraw=True), transition=dict(duration=0))])
             for k, t in enumerate(times)]
    return [dict(active=active, steps=steps, x=0.16, len=0.82, y=0.0, pad=dict(t=10),
                 currentvalue=dict(prefix="minutes since heater on: ", font=dict(size=13), xanchor="left"))]


def _play():
    return [dict(type="buttons", direction="left", x=0.0, y=0.0, xanchor="left", yanchor="top", showactive=False, pad=dict(t=45),
                 buttons=[dict(label="▶ play", method="animate",
                               args=[None, dict(frame=dict(duration=400, redraw=True), fromcurrent=False, transition=dict(duration=0))])])]


def segment_figure(f: Fields3D, T: np.ndarray, k0: int, ice_mm: float = 10.0, cmax: float = 10.0, animate: bool = False) -> go.Figure:
    """3D leading-edge segment: interface temperature + the ice that is still attached (translucent)."""
    p, tri = f.points, f.tri
    d = f.meta["design"]
    r_if = d["r_le"] + d["t_heater"] + d["t_cover"]
    grow = (r_if + ice_mm / 1000) / r_if
    cm = 100.0
    X, Y, Z = p[:, 2] * cm, p[:, 1] * cm, -p[:, 0] * cm  # span, chord-wise, height (nose on top)

    def traces(k: int):
        frozen = tri[(T[k][tri] < 0).all(axis=1)]
        surface = go.Mesh3d(
            x=X, y=Y, z=Z, i=tri[:, 0], j=tri[:, 1], k=tri[:, 2], intensity=np.round(T[k], 2),
            colorscale=COLORSCALE, cmin=-cmax, cmax=cmax, colorbar=dict(title="°C", len=0.6, y=0.6),
            lighting=dict(ambient=0.8, diffuse=0.35, specular=0.05), name="blade surface",
            hovertemplate="span %{x:.0f} cm<br>%{intensity:.1f} °C<extra></extra>",
        )
        ice = go.Mesh3d(
            x=X, y=Y * grow, z=Z * grow, i=frozen[:, 0] if len(frozen) else [0], j=frozen[:, 1] if len(frozen) else [0],
            k=frozen[:, 2] if len(frozen) else [0], color=ICE_COLOR, opacity=0.55, name="ice still attached",
            hoverinfo="skip", flatshading=True,
        )
        return [surface, ice]

    frames = [go.Frame(data=traces(k), name=str(k)) for k in range(len(f.times))] if animate else None
    fig = go.Figure(data=traces(0 if animate else k0), frames=frames)
    fig.update_layout(
        height=440, margin=dict(l=0, r=0, t=0, b=60 if animate else 0),
        sliders=_slider(f.times, 0) if animate else None, updatemenus=_play() if animate else None,
        scene=dict(aspectmode="data", xaxis_title="span [cm]",
                   yaxis=dict(visible=False), zaxis=dict(visible=False),
                   camera=dict(eye=dict(x=-0.9, y=-1.9, z=1.3), up=dict(x=0, y=0, z=1))),
    )
    return fig


def _blade_mesh(angle_deg, radius, hub, r_from, r_to, n, chord_root=5.0, chord_tip=1.6):
    """Leading-edge strip of a blade between r_from and r_to (fractions of radius) in the rotor plane."""
    a = math.radians(angle_deg)
    u = np.array([math.cos(a), 0, math.sin(a)])
    v = np.array([-math.sin(a), 0, math.cos(a)])
    r = np.linspace(r_from, r_to, n) * radius
    chord = chord_root + (chord_tip - chord_root) * r / radius
    hub = np.asarray(hub)
    le = hub + r[:, None] * u + 0.4 * chord[:, None] * v
    te = hub + r[:, None] * u - 0.6 * chord[:, None] * v
    return r, le, te


def _strip(le, te, color=None, intensity=None, **kw):
    pts = np.vstack([le, te])
    m = len(le)
    i = list(range(m - 1)) + list(range(1, m))
    j = list(range(1, m)) + [m + q + 1 for q in range(m - 1)]
    k = [m + q for q in range(m - 1)] + [m + q for q in range(m - 1)]
    return go.Mesh3d(x=pts[:, 0], y=pts[:, 1], z=pts[:, 2], i=i, j=j, k=k, color=color,
                     intensity=None if intensity is None else np.concatenate([intensity, intensity]), **kw)


def turbine_figure(zone_r: np.ndarray, released: np.ndarray, times: np.ndarray, k0: int, heated_span: float,
                   rotor_radius: float, hub_height: float, animate: bool = False) -> go.Figure:
    """Turbine with each heated zone coloured by the share of its ice that has let go (3D FEM per zone airspeed).

    released: (n_zones, n_frames) fraction 0..1.
    """
    hub = (0.0, -4.0, hub_height)
    r0 = 1 - heated_span / rotor_radius
    edges = np.linspace(r0, 1, len(zone_r) + 1)
    tower = go.Mesh3d(x=[-2, 2, 1.2, -1.2, -2, 2, 1.2, -1.2], y=[-2, -2, -1.2, -1.2, 2, 2, 1.2, 1.2],
                      z=[0, 0, hub_height, hub_height, 0, 0, hub_height, hub_height],
                      i=[0, 0, 1, 1, 2, 2, 3, 3, 0, 4], j=[1, 2, 2, 5, 3, 6, 0, 7, 4, 5], k=[2, 3, 5, 6, 6, 7, 7, 4, 1, 6],
                      color="#cbd5e1", flatshading=True, hoverinfo="skip")
    nacelle = go.Mesh3d(x=[-3, 3, 3, -3, -3, 3, 3, -3], y=[-6, -6, 9, 9, -6, -6, 9, 9],
                        z=[hub_height - 2.5] * 4 + [hub_height + 2.5] * 4,
                        i=[0, 0, 4, 4, 0, 0, 1, 1, 2, 2, 3, 3], j=[1, 2, 5, 6, 1, 5, 2, 6, 3, 7, 0, 4],
                        k=[2, 3, 6, 7, 5, 4, 6, 5, 7, 6, 4, 7], color="#e2e8f0", flatshading=True, hoverinfo="skip")
    statics = [tower, nacelle]
    for ang in (90, 210, 330):
        _, le, te = _blade_mesh(ang, rotor_radius, hub, 0.03, r0, 12)
        statics.append(_strip(le, te, color="#e5e7eb", flatshading=True, hoverinfo="skip"))
    rs = ["#1d4ed8", "#60a5fa", "#facc15", "#4ade80", "#15803d"]  # iced → partly → free
    cscale = [[k / (len(rs) - 1), c] for k, c in enumerate(rs)]

    def zones(k: int):
        out = []
        for ang in (90, 210, 330):
            for z in range(len(zone_r)):
                _, le, te = _blade_mesh(ang, rotor_radius, hub, edges[z], edges[z + 1], 4)
                val = float(released[z, k])
                out.append(_strip(le, te, intensity=np.full(4, val), colorscale=cscale, cmin=0, cmax=1,
                                  showscale=(ang == 90 and z == 0),
                                  colorbar=dict(title="ice<br>released", tickformat=".0%", len=0.6, y=0.6),
                                  flatshading=True, lighting=dict(ambient=1.0, diffuse=0.0, specular=0.0),
                                  hovertemplate=f"zone r/R = {zone_r[z]:.2f}<br>{val:.0%} of the ice released<extra></extra>"))
        return out

    frames = [go.Frame(data=statics + zones(k), name=str(k)) for k in range(len(times))] if animate else None
    fig = go.Figure(data=statics + zones(0 if animate else k0), frames=frames)
    fig.update_layout(
        height=440, margin=dict(l=0, r=0, t=0, b=60 if animate else 0), showlegend=False,
        sliders=_slider(times, 0) if animate else None, updatemenus=_play() if animate else None,
        scene=dict(aspectmode="data", xaxis=dict(visible=False), yaxis=dict(visible=False), zaxis=dict(visible=False),
                   camera=dict(eye=dict(x=0.0, y=-2.45, z=0.1), center=dict(x=0, y=0, z=0.05))),
    )
    return fig
