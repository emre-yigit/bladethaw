# BladeThaw — wind-turbine blade de-icing, simulated in Quanscient Allsolve

**Problem.** Ice on wind-turbine blades costs Nordic wind farms production every winter (and stops turbines for safety).
Many blades have electric heater mats in the leading edge, but whether and *how* to run them is a guess:
heating while the rotor spins at −15 °C can fail completely, heating during icing is wasted, and a gap between
heater mats can leave a frozen stripe that keeps the ice bonded.

**App.** Type a wind-farm location and a date (any place; geocoded with Open-Meteo). Weather comes automatically
(ERA5 archive for past dates, forecast for today/future) and so does the local day-ahead electricity price
(Energy-Charts, per bidding zone — FI, SE1–4, NO1–5, DK1/2, DE-LU, Baltics, …). Pick an hour from the 48 h chart,
set the heater (power, coverage, gap between mats) and ice, and press **Simulate in Allsolve**. The backend builds
and solves a 3D heat-transfer model of the heated leading edge in the Quanscient cloud (~2 min) and answers:
*heat now? rotor spinning or stopped? for how long? how many kWh? what do we win back before the next icing?*

## What runs in Allsolve on every click (`engine/sim3d.py`)
- 3D geometry from SDK primitives (`add_cylinder` sectors): GFRP shell · two carbon heater mats with a gap · cover laminate · ice
- regions, materials, `HeatTransfer` physics, heater as heat source, convection on the ice, initial temperature
- one variable sweep over the convection coefficient: **5 zones along a spinning blade** (each zone moves through the air at its
  own speed) **+ the rotor stopped** → 6 transient cases; heating window 20/40/60 min (always 120 time steps, so the cost is the same)
- temperature field on the ice/blade interface every minute → downloaded in parallel (`client.in_thread()`), shown in the 3D viewer
- identical inputs are cached (`cache/runs/`), so demos can replay a run instantly

## Run
```bash
cd deice_app
../.venv/bin/pip install -r requirements.txt
../.venv/bin/uvicorn server:app --port 8000      # open http://localhost:8000
```
`.env` in the repo root must hold `ALLSOLVE_ACCESS_KEY`, `ALLSOLVE_SECRET_KEY`, `ALLSOLVE_HOST`.

## Files
- `server.py` — FastAPI: weather, start simulation job, job progress, results (binary field arrays)
- `web/` — single-page UI (three.js 3D viewer, Chart.js)
- `engine/sim3d.py` — the on-demand Allsolve 3D simulation + post-processing
- `engine/fem3d.py` — 3D leading-edge model builder (SDK calls)
- `engine/weather.py` — geocoding, Open-Meteo forecast/archive, day-ahead prices per bidding zone (Energy-Charts)
- `engine/decision.py` — turbine power curve, blade zones, airflow (h) correlation
- `engine/fem.py`, `fem_anti.py`, `surface.py` — earlier 2D models (response surfaces, anti-icing) used during development
- `tools/e2e.py` — browser end-to-end test (runs a real simulation from the UI)
- `legacy/` — first Streamlit prototype

## Assumptions
h from a cylinder-in-cross-flow correlation at the zone airspeed; ice counted as released where the ice/blade interface is above 0 °C
(no melting inside the ice, no ice-throw mechanics); schematic airfoil (circular leading edge); generic 4.2 MW turbine.
