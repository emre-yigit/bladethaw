# Hack for Humanity — Quanscient Allsolve challenge

**BladeThaw**: wind-turbine blade de-icing decisions, simulated in Quanscient Allsolve. The app is in [`deice_app/`](deice_app/README.md).

| Folder | What |
|---|---|
| `deice_app/` | The app: FastAPI backend + web UI, Allsolve 3D model, weather & price data |
| `SDK_NOTES.md` | Allsolve SDK usability log (judging criterion 3) |
| `spikes/` | Feasibility experiments (battery cabinet, 2D/3D de-icing) |
| `connection_test/` | First SDK connection + analytic check (cube cooling) |
| `908b4a53-…-Quanscient/` | Material from the organisers: challenge PDFs, beer-cooling example app, Cursor SDK skills |

## Setup
```bash
python3.12 -m venv .venv
.venv/bin/pip install -r deice_app/requirements.txt
cp .env.example .env          # add your Allsolve API key (Settings → API keys)
cd deice_app && ../.venv/bin/uvicorn server:app --port 8000   # http://localhost:8000
```
Previous simulation runs are committed in `deice_app/cache/runs/`, so the demo works without new cloud runs
(click them under "Previous simulations").
