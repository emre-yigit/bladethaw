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

Atmospheric icing on wind turbine blades is a costly challenge across cold-climate wind farms:

1. **Production Loss & Hazards**: Ice accretion degrades blade aerodynamics, slashing power output by 20–70%, inducing severe mechanical imbalance loads, and creating dangerous ice-throw risks.
2. **The Aerothermal Dilemma**: Electrothermal leading-edge heaters face critical operational trade-offs:
   - **Spinning in Deep Cold**: At $-15\,^\circ\text{C}$ and high tip speeds ($>70\text{ m/s}$), massive convective cooling ($h > 300\text{ W/m}^2\text{K}$) dissipates heat into the air, wasting hundreds of kWh without releasing ice.
   - **Cold Stripes & Gaps**: Structural gaps between heater mats create unheated frozen stripes; if this interface stays below $0\,^\circ\text{C}$, the ice remains mechanically bonded across the blade.
   - **Spinning vs. Stopped Rotor**: Stopping the turbine cuts convective losses tenfold ($h \approx 30\text{–}40\text{ W/m}^2\text{K}$), enabling fast de-icing at low energy, but forfeits wind generation during downtime.
3. **Guesswork in Operations**: Operators currently lack physics-based tools to decide *when* to heat, *how long* to heat, whether to pause the rotor, or wait for ambient temperature and spot price shifts.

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

## 🔬 Physics & Engineering Models (How Calculations Are Done)

BladeThaw implements rigorous physics and engineering formulations across atmospheric, aerodynamic, thermal, and economic domains:

### 1. Hub-Height Atmospheric & In-Cloud Icing Model
* **Atmospheric Lapse Rate**: Ground temperature measured at 2 meters is extrapolated to turbine hub height ($H_{\text{hub}} = 120\text{ m}$) using the international standard atmospheric lapse rate ($\Gamma = 0.0065\text{ K/m}$):
  $$T_{\text{hub}} = T_{2\text{m}} - \Gamma \cdot (H_{\text{hub}} - 2)$$
* **In-Cloud Icing Criterion**: Severe rime/glaze icing occurs when sub-zero air coincides with saturated cloud droplets:
  $$\text{Icing Active} \iff T_{\text{hub}} \le 0.5\,^\circ\text{C} \quad \text{AND} \quad (\text{RH} \ge 95\% \;\lor\; \text{CloudCover}_{\text{low}} \ge 90\%)$$

### 2. Spanwise Blade Zones & Relative Airspeeds
The heated outer span of the blade ($25\text{ m}$) is discretized into **5 radial evaluation zones** from inboard to tip ($r/R \in [0.67, 1.0]$):
* **Stopped Rotor**: The blade experiences purely the hub wind speed:
  $$V_{\text{rel}} = V_{\text{wind}}$$
* **Spinning Rotor**: Each zone sees a vector sum of free-stream wind and tangential rotational velocity:
  $$V_{\text{rel}}(r) = \sqrt{V_{\text{wind}}^2 + (\omega \cdot r)^2}$$
  *(Tip speeds reach up to $85\text{ m/s}$, driving massive convective losses at the blade tip).*

### 3. External Convective Heat Transfer ($h$)
The leading edge is treated as a cylinder in cross-flow of diameter $D$ using the **Churchill–Bernstein correlation**:
$$\text{Nu}_D = 0.3 + \frac{0.62 \, \text{Re}_D^{1/2} \, \text{Pr}^{1/3}}{\left[1 + (0.4/\text{Pr})^{2/3}\right]^{1/4}} \left[1 + \left(\frac{\text{Re}_D}{282000}\right)^{5/8}\right]^{4/5}, \qquad h = \frac{\text{Nu}_D \cdot k_{\text{air}}}{D}$$
* In a stopped turbine, $h \approx 30\text{–}40\text{ W/m}^2\text{K}$.
* In a spinning turbine, $h$ climbs to $150\text{–}350\text{ W/m}^2\text{K}$ at the outer zones, drastically increasing heat dissipation.

### 4. 3D Layered Finite Element Model (Quanscient Allsolve Cloud FEM)
A 3D segment of the leading edge ($40\text{ cm}$ span, $5\text{ cm}$ radius) is built from concentric cylindrical sectors:
* **GFRP Blade Shell**: $6.0\text{ mm}$ thickness, $k = 0.35\text{ W/mK}$
* **Two Carbon Heater Mats**: $0.5\text{ mm}$ thickness, $k = 5.0\text{ W/mK}$, separated by a spanwise unheated gap ($0.5\text{–}5\text{ cm}$)
* **Protective Cover Laminate**: $1.5\text{ mm}$ GFRP, $k = 0.35\text{ W/mK}$
* **Glaze Ice Layer**: $10.0\text{ mm}$ thickness, $k = 2.22\text{ W/mK}$

**Governing Transient Heat Equation**:
$$\rho c_p \frac{\partial T}{\partial t} = \nabla \cdot (k \nabla T) + Q_{\text{heater}}$$
* **Volumetric Heat Source**: $Q_{\text{heater}} = q / t_{\text{heater}}$ within the active carbon mats ($W/\text{m}^3$).
* **Robin Convective Boundary Condition** on the exterior iced surface:
  $$-k \nabla T \cdot \mathbf{n} = h (T - T_{\text{amb}})$$
* **Cloud Parameter Sweep**: Solved across 120 implicit-Euler time steps for **6 cases simultaneously** (5 spinning zones + 1 stopped rotor case).

### 5. Ice Shedding / Release Threshold
Ice does not shed merely when the average temperature rises. BladeThaw requires that:
1. **Full Interface Clearance**: The temperature across the entire heated arc **and across the cold gap** reaches $T_{\text{interface}} \ge 0.0\,^\circ\text{C}$ ($>99.5\%$ of the area).
2. **Latent Heat Phase Change**: Sufficient energy is conducted to melt a thin boundary lubrication water film ($\approx 0.1\text{ mm}$ at $L_f = 333\text{ kJ/kg}$), allowing aerodynamic and centrifugal forces to shed the sheet.

### 6. Aerodynamic Degradation & Economic Optimization
* **Turbine Power Curve**: Evaluated for a generic 4.2 MW turbine ($V_{\text{cut-in}} = 3\text{ m/s}$, $V_{\text{rated}} = 11.5\text{ m/s}$, $V_{\text{cut-out}} = 25\text{ m/s}$).
* **Icing Production Penalty**: Power degradation scales with accreted ice thickness:
  $$P_{\text{iced}} = P_{\text{clean}} \cdot \left(1 - \text{Loss}_{\max} \cdot \min\left(1, \frac{d_{\text{ice}}}{d_{\text{full}}}\right)\right)$$
* **Hourly Action Planner**: Selects between `Clean`, `Let Ice`, `Anti-Ice`, `De-Ice`, `Wait`, and `Curtail` by balancing the cost of heater energy against restored generation revenue at real-time spot prices.

---

## 📊 System Inputs & Outputs

### System Inputs

| Category | Parameter | Range / Default | Description |
|---|---|---|---|
| **Location & Time** | Wind farm location | Global geocoding | City or coordinates (e.g. *Raahe, FI*) |
| | Evaluation date | Historical (ERA5) / Forecast | Date selection for 48-hour timeline |
| **Blade & Heater** | Heater Power Density ($q$) | $1000\text{ – }6000\text{ W/m}^2$ ($3000$) | Electrical power flux fed to carbon mats |
| | Heater Nose Coverage ($\phi$) | $\pm 30^\circ\text{ – }75^\circ$ ($\pm 60^\circ$) | Arc coverage from leading-edge stagnation point |
| | Mat Gap Width ($\text{gap}$) | $0.5\text{ – }5.0\text{ cm}$ ($2.0\text{ cm}$) | Unheated spanwise distance between mats |
| | Ice Thickness | $5\text{ – }20\text{ mm}$ ($10\text{ mm}$) | Accreted ice layer thickness |
| | Max Heating Window ($t_{\max}$) | $20, 40, 60\text{ min}$ ($40\text{ min}$) | Duration simulated in transient FEM |
| **Economics** | Production Loss | $10\text{ – }80\%$ ($40\%$) | Peak generation deficit under full icing |
| | Fallback Electricity Price | $-20\text{ – }200\text{ €/MWh}$ ($60$) | Price used when spot market data is unavailable |

### System Outputs (Metrics & Decision Support)

* **Shedding Completion Time ($t_{\text{release}}$)**: Time in minutes until the ice/blade interface fully thaws across each zone.
* **Energy Consumption**: Total electrical energy required for the de-icing cycle ($\text{kWh}$).
* **Rotor Strategy Comparison**: Direct comparison showing shedding success and energy required for **Spinning** vs. **Stopped** rotor.
* **Economic Balance**: Net profit/loss balance (€) accounting for heater electricity costs, production downtime, and recovered generation.
* **Hourly Action Recommendation**: Clear operational badge for every hour (`Clean`, `Let Ice`, `Anti-Ice`, `De-Ice`, `Wait`, `Curtail`).

### Outputs for Graphics, Figures & Tables

1. **48-Hour Synchronized Timeline Charts (Chart.js)**:
   - **Atmospheric Curve**: Temperature at hub height, dew point, wind speed, and highlighted in-cloud icing danger zones.
   - **Spot Price Timeline**: Hourly day-ahead electricity prices (€/MWh) by bidding zone.
   - **Turbine Power Profile**: Clean potential production vs. iced production loss, with interactive hour selection.
2. **Interactive 3D Thermal Field Visualizer (Three.js WebGL)**:
   - Fully textured 3D curved leading-edge segment.
   - Interactive time slider ($0\text{ – }40\text{ min}$) showing transient heat diffusion.
   - Sharp colormap centered at $0\,^\circ\text{C}$ (blue: bonded ice, orange/red: thawed interface).
   - Clear visual inspection of the **cold stripe** over the unheated gap between mats.
3. **Whole-Rotor Temperature Map**:
   - Schematic 3-blade rotor visualization.
   - Each spanwise zone dynamically colored by its minimum interface temperature, showing cold outer tips vs. warmer inboard sections.
4. **Case Comparison Table & Summary Cards**:
   - Tabular breakdown of relative airspeeds, convective coefficients ($h$), shedding times, and final gap temperatures across all 6 cases.
   - Action recommendation card summarizing the optimal operational decision.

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
