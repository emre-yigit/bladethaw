# BladeThaw — Wind Turbine Blade De-Icing Decision Support

> **Hack for Humanity — Quanscient Allsolve Challenge**  
> Optimal wind-turbine blade de-icing decisions powered by cloud multiphysics finite-element simulation in **Quanscient Allsolve**.

---

## 👥 Team Members

- **Unat Teksen**
- **Emre Yigit**
- **Marcos Paulo**

---

## ❄️ The Problem

Atmospheric icing on wind turbine blades is a multi-million-euro challenge across Nordic and cold-climate wind farms:

1. **Severe Production Losses & Safety Hazards**: Ice accretion degrades blade aerodynamics, causing significant power output drops (up to 20–70%), blade mass imbalances, extreme fatigue loads, and emergency shutdowns. Thrown ice fragments also pose severe safety hazards to personnel and equipment.
2. **The Aerothermal De-Icing Dilemma**: Many modern blades feature electrothermal heating elements embedded inside the leading edge. However, operators face complex operational tradeoffs:
   - **Spinning rotor in deep cold**: At $-15\,^\circ\text{C}$ and operational tip speeds ($>70\text{ m/s}$), external convective heat loss is extreme ($h > 300\text{ W/m}^2\text{K}$). Heating while spinning can consume hundreds of kilowatt-hours while failing to melt the ice interface.
   - **Cold stripes and mat gaps**: Physical manufacturing constraints leave gaps between heating mats along the blade span. If the interface over these gaps remains below $0\,^\circ\text{C}$, the ice layer remains mechanically bonded and will not shed aerodynamically.
   - **Futile heating during active icing**: Heating during active in-cloud droplet impingement often wastes energy as new ice forms immediately over melted slush.
   - **Spinning vs. Stopped Rotor**: Stopping the turbine drops convective losses by an order of magnitude ($h \approx 30\text{–}40\text{ W/m}^2\text{K}$), enabling rapid de-icing at minimal energy cost—at the expense of temporary production downtime.
3. **Complex Economic Decision-Making**: Turbine operators currently rely on guesswork. Choosing when to heat, how long to heat, whether to stop the rotor, or whether to wait requires balancing turbulent heat transfer physics, local weather forecasts, turbine power curves, and fluctuating day-ahead electricity spot prices.

---

## 💡 How BladeThaw Solves It

**BladeThaw** provides an intelligent, automated operational planning and simulation platform that couples real-world meteorological data and power market dynamics with on-demand 3D finite-element thermal simulations run in the Quanscient Allsolve cloud.

### End-to-End Workflow

```
[ User Input: Location + Date ]
              │
              ▼
[ Weather & Price Engine ] ──► Open-Meteo (ERA5 archive / live forecast)
              │            ──► Energy-Charts / Pörssisähkö (day-ahead spot prices)
              ▼
[ Turbine & Aero Model ]   ──► Hub-height conditions & in-cloud icing detection
              │            ──► Cross-flow convection (h) for 5 blade zones + stopped
              ▼
[ Quanscient Allsolve ]    ──► Parametric 3D CAD geometry generation
  (Cloud FEM Simulation)   ──► Transient heat transfer & parameter sweep
                           ──► Ice/blade interface temperature field export
              │
              ▼
[ Decision Optimizer ]     ──► Shedding time, energy demand (kWh), net financial gain
              │            ──► Recommendation: Clean | Let Ice | Anti-Ice | De-Ice | Wait | Curtail
              ▼
[ Interactive Web UI ]     ──► Three.js 3D transient thermal map + Chart.js dashboard
```

1. **Global Weather & Spot Price Integration**:
   - Geocodes any wind farm worldwide using Open-Meteo.
   - Automatically retrieves hourly ambient temperature, relative humidity, low cloud cover, precipitation, and wind speeds at hub height ($80\text{–}120\text{ m}$) from ERA5 archives or live forecasts.
   - Automatically maps coordinates to European electricity bidding zones (FI, SE1–4, NO1–5, DK1–2, DE-LU, Baltics, etc.) to fetch day-ahead spot electricity prices.

2. **Aerothermal & Turbine Modeling**:
   - Evaluates in-cloud icing conditions (sub-zero temperatures at hub height combined with saturated air or low cloud cover).
   - Divides the heated blade span into 5 radial zones from root to tip, computing local relative airspeeds ($V_{\text{rel}} = \sqrt{V_\infty^2 + (\omega r)^2}$) and convective heat transfer coefficients ($h$) using the Churchill–Bernstein cylinder cross-flow correlation.

3. **3D Multiphysics Cloud FEM in Quanscient Allsolve**:
   - Synthesizes a layered 3D leading-edge CAD assembly using Allsolve SDK primitives (`add_cylinder` annular sectors): GFRP structural shell, two carbon heater mats separated by a configurable gap, protective cover laminate, and the accreted ice layer.
   - Formulates transient heat conduction (`HeatTransfer` physics) with volumetric heat source terms for the heating mats and Robin convective boundary conditions on the ice surface.
   - Dispatches a single cloud simulation job executing a variable sweep over convection coefficients: **5 spinning zones + 1 rotor-stopped case**.
   - Solves 120 implicit-Euler time steps, extracting temperature distribution fields at the ice/blade interface over time.
   - Ice release is evaluated physically: shedding occurs when the entire interface across the heated arc and gap exceeds $0\,^\circ\text{C}$ plus latent heat for water film melting.

4. **Operator Decision Support & Economic Optimization**:
   - Computes exact energy consumption ($\text{kWh}$) and net financial impact for every hour.
   - Directly answers critical operator questions:
     - *Should we de-ice now or wait?*
     - *Should the rotor keep spinning or come to a full stop?*
     - *How many minutes of heating are needed until full shedding?*
     - *Will the cold stripe over the heater gap prevent shedding?*
     - *What is the net revenue recovered before the next icing cycle?*

5. **Interactive 3D Visualizer & Dashboard**:
   - Features a WebGL / Three.js 3D viewer rendering the thermal diffusion and gap temperature gradient directly on the leading edge in real time.
   - Timeline charts powered by Chart.js display 48-hour weather, electricity prices, aerodynamic power losses, and scheduled heating actions.

---

## 🛠️ What It Uses (Tech Stack & Architecture)

| Component | Technology | Description |
|---|---|---|
| **Simulation Engine** | **Quanscient Allsolve SDK** (`allsolve`) | Cloud finite-element solver, CAD geometry builder, `HeatTransfer` physics, parametric sweeps, and VTKHDF field extraction. |
| **Backend Framework** | **FastAPI** + **Uvicorn** | Asynchronous Python REST API serving weather, dispatching simulation jobs, and streaming binary field arrays. |
| **Scientific Computing** | **NumPy**, **Pandas**, **h5py** | Array operations, time-series data management, and parsing VTKHDF quadratic finite-element mesh results. |
| **Weather & Market APIs** | **Open-Meteo**, **Energy-Charts**, **Pörssisähkö** | Open meteorological data (ERA5 historical + forecast) and European day-ahead power market pricing. |
| **Frontend 3D Graphics** | **Three.js** (WebGL) | Client-side 3D rendering of the leading-edge segment and dynamic colormapping of the ice/blade interface temperature field. |
| **Frontend Charts & UI** | **Chart.js**, **Vanilla JavaScript**, **CSS3** | Responsive dashboard with synchronized 48-hour timelines and operational controls. |
| **Caching Engine** | **File-based JSON / NPZ Cache** | SHA-1 keyed caching of simulation inputs and 3D field arrays (`cache/runs/`), allowing instant demo replays without cloud credit consumption. |

---

## 📦 Package List & Dependencies

The project runs on **Python 3.12+**. The primary Python dependencies (specified in [`deice_app/requirements.txt`](deice_app/requirements.txt)) are:

| Package | Version | Purpose |
|---|---|---|
| `allsolve` | `>=0.5.2` | Official Quanscient Allsolve Python SDK for cloud FEM modeling and execution |
| `fastapi` | `>=0.110` | High-performance asynchronous web API framework |
| `uvicorn[standard]` | `>=0.29` | Production ASGI web server for FastAPI |
| `numpy` | `>=1.26` | High-performance numerical computing and binary field array manipulation |
| `pandas` | `>=2.0` | Time-series data processing for weather forecasts and spot price curves |
| `requests` | `>=2.31` | HTTP client for interacting with Open-Meteo and energy pricing APIs |
| `h5py` | `>=3.10` | HDF5 reader for parsing Quanscient Allsolve VTKHDF simulation field outputs |
| `plotly` | `>=5.0` | Exploratory data visualization and analysis |

*Frontend libraries (Three.js and Chart.js) are loaded automatically via CDN in the web client.*

---

## 🚀 Installation & Getting Started

### 1. Prerequisites
- **Python 3.12** or newer
- **Quanscient Allsolve Account & API Keys**: Required for running new live cloud simulations. (Optional for running the demo with pre-computed cache).

### 2. Clone the Repository
```bash
git clone https://github.com/emre-yigit/bladethaw.git
cd bladethaw
```

### 3. Set Up Virtual Environment
```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r deice_app/requirements.txt
```

### 4. Configure Environment Variables
Create a `.env` file in the project root based on `.env.example`:
```bash
cp .env.example .env
```
Edit `.env` to include your Quanscient Allsolve credentials (obtainable from Allsolve UI → **Settings** → **API keys**):
```ini
ALLSOLVE_ACCESS_KEY=your_access_key_here
ALLSOLVE_SECRET_KEY=your_secret_key_here
ALLSOLVE_HOST=https://allsolve.quanscient.com/
```

### 5. Launch the Application
```bash
cd deice_app
../.venv/bin/uvicorn server:app --port 8000
```
Open your browser and navigate to:
```
http://localhost:8000
```

> **Note on Live vs. Cached Runs**:  
> Previous simulation runs are pre-cached in `deice_app/cache/runs/`. You can test and demonstrate all features (including 3D temperature field playback, weather loading, and economic decision planning) immediately by selecting any preset example or previously cached run—no Quanscient API quota required!

---

## 📂 Repository Structure

```
bladethaw/
├── README.md                      # Main project documentation
├── SDK_NOTES.md                   # Quanscient Allsolve SDK developer experience & usability log
├── .env.example                   # Template for Allsolve API credentials
│
├── deice_app/                     # Core application directory
│   ├── server.py                  # FastAPI server & API endpoints
│   ├── requirements.txt           # Python dependencies
│   ├── engine/                    # Physical models & simulation workflows
│   │   ├── sim3d.py               # On-demand 3D Allsolve simulation pipeline
│   │   ├── fem3d.py               # 3D CAD & FEM model definition via Allsolve SDK
│   │   ├── decision.py            # Turbine power curve, blade zones & economic optimizer
│   │   ├── weather.py             # Open-Meteo weather & Energy-Charts electricity price clients
│   │   ├── fem.py / surface.py    # Earlier 2D response-surface models
│   │   └── viz3d.py               # VTKHDF to web binary field conversion
│   ├── web/                       # Single-page frontend application
│   │   ├── index.html             # Application dashboard interface
│   │   ├── app.js                 # Frontend application logic & Three.js 3D viewer
│   │   └── style.css              # Dashboard styling
│   └── cache/runs/                # Cached simulation results and binary VTKHDF fields
│
├── connection_test/               # Initial Allsolve connection & analytic verification test
└── spikes/                        # Early feasibility experiments (2D/3D de-icing, battery cabinet)
```

---

## 📝 SDK Feedback & Usability Log

As part of the hackathon evaluation (judging criterion 3), an in-depth usability log was maintained throughout development detailing SDK developer experience, pain points, and concrete improvement suggestions for the Quanscient team. See [`SDK_NOTES.md`](SDK_NOTES.md) for the full report.
