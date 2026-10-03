"""BladeThaw backend — FastAPI.

Run:  ../.venv/bin/uvicorn server:app --port 8000    then open http://localhost:8000
"""

from __future__ import annotations

import threading
import traceback
import uuid
from datetime import date

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from engine import sim3d
from engine.decision import Turbine
from engine.weather import add_hub_conditions, geocode, get_prices_for, get_weather

app = FastAPI(title="BladeThaw")
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.mount("/static", StaticFiles(directory="web"), name="static")

TURBINE = Turbine()
EXAMPLES = [  # real icing events in Finnish wind-farm areas (ERA5)
    {"name": "Raahe", "region": "North Ostrobothnia", "country": "Finland", "cc": "FI", "lat": 64.68, "lon": 24.48, "day": "2023-11-27", "why": "deep cold −15 °C"},
    {"name": "Hailuoto", "region": "North Ostrobothnia", "country": "Finland", "cc": "FI", "lat": 65.00, "lon": 24.70, "day": "2023-11-24", "why": "icing, then windy"},
    {"name": "Kristinestad", "region": "Ostrobothnia", "country": "Finland", "cc": "FI", "lat": 62.27, "lon": 21.38, "day": "2023-12-05", "why": "light wind"},
]
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()  # one cloud job at a time (shared hackathon quota)


@app.get("/")
def index():
    return FileResponse("web/index.html")


@app.get("/api/examples")
def examples():
    return EXAMPLES


@app.get("/api/geocode")
def places(q: str):
    return geocode(q)


@app.get("/api/weather")
def weather(lat: float, lon: float, cc: str = "", day: str | None = None, price: float = 60.0):
    start = date.fromisoformat(day) if day else date.today()
    df, wsrc = get_weather(lat, lon, start, 48)
    pr, psrc = get_prices_for(cc, lat, lon, start, 48)
    if pr is not None:
        df = df.merge(pr, on="time", how="left")
    df = add_hub_conditions(df, TURBINE.hub_height)
    if "price" not in df:
        df["price"] = np.nan
    n_missing = int(df["price"].isna().sum())
    df["price"] = df["price"].fillna(price)
    if pr is not None and n_missing:
        psrc += f" · {n_missing} h without published price use {price:.0f} €/MWh"
    elif pr is None:
        psrc += f" ({price:.0f} €/MWh)"
    local = df["time"].dt.tz_convert("Europe/Helsinki")
    icing = df["icing"].to_numpy()
    after = [i for i in range(1, len(df)) if not icing[i] and icing[i - 1]]
    hours = [dict(i=i, label=t.strftime("%a %H:%M"), day=t.strftime("%d %b"), t_hub=round(float(r.t_hub), 1),
                  wind=round(float(r.wind_hub), 1), rh=int(r.rh), cloud_low=int(r.cloud_low), icing=bool(r.icing),
                  price=round(float(r.price), 1), p_clean=round(TURBINE.power_mw(float(r.wind_hub)), 2))
             for i, (t, r) in enumerate(zip(local, df.itertuples()))]
    return {"hours": hours, "suggested": after[0] if after else None, "n_icing": int(icing.sum()),
            "weather_source": wsrc, "price_source": psrc}


class SimRequest(BaseModel):
    t_amb_c: float
    wind: float
    q: float = 3000
    ice_mm: float = 10
    phi: float = 60
    gap_cm: float = 2
    t_max_min: float = 40


@app.post("/api/simulate")
def simulate(req: SimRequest):
    inp = sim3d.SimInput(**req.model_dump())
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = {"status": "queued", "pct": 0, "log": [], "key": None, "error": None}

    def progress(stage, msg, pct):
        j = JOBS[jid]
        j.update(status=stage, pct=round(pct))
        if not j["log"] or j["log"][-1]["stage"] != stage:
            j["log"].append({"stage": stage, "msg": msg})
        else:
            j["log"][-1]["msg"] = msg

    def work():
        try:
            with LOCK:
                res = sim3d.run(inp, TURBINE, progress)
            JOBS[jid].update(status="done", pct=100, key=res["key"])
        except Exception as e:  # surface cloud errors to the UI
            traceback.print_exc()
            JOBS[jid].update(status="error", error=str(e))

    threading.Thread(target=work, daemon=True).start()
    return {"job": jid, "key": inp.key()}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    if jid not in JOBS:
        raise HTTPException(404)
    return JOBS[jid]


def _decision(a: dict, p_series: list[float], price_series: list[float], loss: float) -> dict:
    """Spinning vs stopped: heater energy, production lost while stopped, production regained.

    p_series / price_series: clean-blade production [MW] and price [€/MWh] for each dry hour from the selected hour
    until the next icing (first entry = the selected hour).
    """
    p_clean = p_series[0] if p_series else 0.0
    price = price_series[0] if price_series else 60.0
    clean_hours = len(p_series)
    opts = []
    for mode, t, e in (("spinning", a["t_spin"], a["e_spin"]), ("stopped", a["t_stop"], a["e_stop"])):
        if t is None:
            opts.append(dict(mode=mode, feasible=False))
            continue
        h = t / 3600
        stop_mwh = p_clean * (1 - loss) * min(h, 1) if mode == "stopped" else 0.0
        share = [max(0.0, 1 - h) if j == 0 else 1.0 for j in range(clean_hours)]  # first hour is partly spent heating
        gain_mwh = sum(p * loss * w for p, w in zip(p_series, share))
        gain_eur = sum(p * loss * w * pr for p, w, pr in zip(p_series, share, price_series))
        net = gain_eur - (stop_mwh + e / 1000) * price
        opts.append(dict(mode=mode, feasible=True, minutes=round(t / 60, 1), heater_kwh=round(e, 1),
                         stop_loss_mwh=round(stop_mwh, 3), gain_mwh=round(gain_mwh, 2), net_eur=round(net)))
    ok = [o for o in opts if o["feasible"]]
    best = max(ok, key=lambda o: o["net_eur"]) if ok else None
    return {"options": opts, "best": best["mode"] if best and best["net_eur"] > 0 else None,
            "clean_hours": clean_hours, "price": price}


@app.get("/api/runs")
def runs():
    out = []
    for p in sorted(sim3d.RUNS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        m = sim3d.json.loads(p.read_text())
        out.append({k: m[k] for k in ("key", "input", "wall_time_s", "created", "project_url")})
    return out


@app.get("/api/runs/{key}")
def run_meta(key: str, p_series: str = "", price_series: str = "", loss: float = 0.4):
    try:
        res = sim3d.load(key)
    except FileNotFoundError:
        raise HTTPException(404)
    a = sim3d.analyse(res, TURBINE)
    cases = [{k: c[k] for k in ("mode", "zone", "r", "v_rel", "h", "released", "t_release", "gap_min_end", "gap_clear_end", "mean_mats", "cold")}
             for c in a["cases"]]
    return {"key": key, "input": res["input"], "project_url": res["project_url"], "wall_time_s": res["wall_time_s"],
            "created": res["created"], "times": res["times"].tolist(), "cases": cases,
            "n_points": int(res["points"].shape[0]), "n_tri": int(res["tri"].shape[0]),
            "decision": _decision(a, [float(x) for x in p_series.split(",") if x], [float(x) for x in price_series.split(",") if x], loss),
            "seg": {"R": 0.05 + 0.0005 + 0.0015, "L": sim3d.SEG_L, "ice_mm": res["input"]["ice_mm"]}}


@app.get("/api/runs/{key}/{name}.bin")
def run_binary(key: str, name: str):
    res = sim3d.load(key)
    if name == "points":
        buf = res["points"].astype("<f4").tobytes()
    elif name == "tri":
        buf = res["tri"].astype("<u4").tobytes()
    elif name == "T":  # (cases, frames, points) in 0.1 °C
        buf = np.round(res["T"] * 10).astype("<i2").tobytes()
    elif name == "masks":
        m = sim3d.analyse(res, TURBINE)["masks"]
        buf = (m["over"].astype(np.uint8) | (m["mats"].astype(np.uint8) << 1) | (m["gap"].astype(np.uint8) << 2)).tobytes()
    else:
        raise HTTPException(404)
    return Response(buf, media_type="application/octet-stream")
