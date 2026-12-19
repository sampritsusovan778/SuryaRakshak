# Requirements: InfraRakshak-Solar

**Defined:** 2026-12-19
**Core Value:** Eliminate false alarms from clouds and broken sensors while delivering zero-leakage anomaly detection, causal root-cause diagnosis, uncertainty-aware RUL, and counterfactual maintenance optimization for a 22-inverter solar plant.

## v1 Requirements

Each requirement maps to the hackathon blueprint IDs (`C1`–`C8`, `U1`–`U7`) and is assigned to one roadmap phase.

### Pillar 1: Real Dual-Plant Data Ingestion & Component Digital Twin (`C1`, `C2`, `U2`, `U3`)

- [x] **REQ-DATA-01 (`C1`):** Load real Kaggle CSVs from `data/raw/` for Plant 1 (`4135001`) and Plant 2 (`4136001`); invoke `scripts/generate_sample_data.py` only when `data/raw/` has no CSVs.
- [x] **REQ-DATA-02 (`C1`):** Explicitly parse mismatched timestamp formats (`DD-MM-YYYY HH:MM` for Plant 1 generation vs. `YYYY-MM-DD HH:MM:SS` for weather & Plant 2), auto-correct Plant 1's ~10× DC power scaling quirk when `median(DC/AC) > 5`, and clip `conv_eff` to `[0, 1]` (handles the 18 ramp rows > 1.0 in both plants).
- [x] **REQ-DATA-03 (`C1`):** Handle missing rows/gaps explicitly (including Plant 2's ~4,000 missing inverter-ticks) on a uniform 15-minute grid without corrupting consecutive-tick delta calculations, and synthesize per-inverter `INVERTER_MODULE_TEMP` from the single plant weather sensor.
- [x] **REQ-TWIN-01 (`C2`):** Maintain 4 subsystem states and a `NetworkX` causal dependency graph per inverter (`22` inverters per plant), updated incrementally per replay tick.
- [x] **REQ-TWIN-02 (`U2`, `U3`):** Enforce strict chronological replay (Days 1–10 train / Days 11–34 live) with Play/Pause, Step, Fast-Forward (`+6h`, `+1d`, `+5d`), Reset, and Historical Time Machine jumps to real Plant 1 underperformers (`1BY6WEcLGh8j5v7`, `bvBOhCH3iADSZry`).

### Pillar 2: Gap-Aware Pre-ML Sensor Integrity Guard (`C3`)

- [x] **REQ-GUARD-01 (`C3`):** Detect flatlines strictly across consecutive 15-minute ticks, night ghost power (`DC > 50 W` when `I == 0`), NaN/communication dropouts, and physics-consistent temperature spikes before any ML model runs.
- [x] **REQ-GUARD-02 (`C3`):** Tune temperature spike thresholds so real rain-drop excursions (Plant 1 `-20.57°C`, Plant 2 `-21.72°C`) do not trigger false `SENSOR_FAULT` alarms.
- [x] **REQ-GUARD-03 (`C3`):** Emit `SENSOR_FAULT` / `COMM_DROPOUT` flags, impute safe downstream values for anomaly scoring, and freeze RUL decay whenever an inverter's sensors are corrupted.

### Pillar 3: Context-Aware Hybrid Anomaly & Root-Cause Engine (`C4`, `U4`)

- [x] **REQ-ANOM-01 (`C4`):** Build an IQR-trimmed `Ridge` expected-DC baseline trained strictly on Days 1–10, paired with a Ross NOCT thermal residual, 22-inverter `peer_ratio`, 4D `IsolationForest` anomaly score, and 3-tick persistence filter.
- [x] **REQ-ANOM-02 (`C4`):** Suppress fleet-wide cloud-pass dips (targeting `0` false alarms on injected/observed cloud passes) and compare live against a naive fixed-threshold SCADA alarm counter.
- [x] **REQ-ANOM-03 (`U4`):** Use DC vs. AC divergence to attribute root cause between `PV_Strings` (soiling / string fault) and `Inverter_Core` (cooling / IGBT / thermal fault) alongside causal graph highlighting.

### Pillar 4: Isolated Fault Injector & Uncertainty-Aware RUL Forecasting (`C5`, `C6`)

- [x] **REQ-INJ-01 (`C5`):** Provide one-click stress-test fault injections (`Cloud Pass`, `Panel Soiling`, `Inverter Overheat`, `Break Temp Sensor`) that output only raw corrupted telemetry while isolating true fault labels/timestamps in `GroundTruthLog`.
- [x] **REQ-INJ-02 (`C5`):** Verify zero ground-truth leakage between the injector/`GroundTruthLog` and the detector/twin pipeline via automated `tests/test_no_leakage.py`.
- [x] **REQ-RUL-01 (`C6`):** Compute `HealthIndex`, rolling degradation slope, 7-day failure probability, and RUL to `H_crit = 80` with 200-iteration bootstrap 90% confidence intervals (`p5`–`p95`).

### Pillar 5: What-If Sandbox, Cost Optimizer & Crew Scheduler (`C7`, `U1`, `U5`, `U6`)

- [x] **REQ-SIM-01 (`C7`):** Deep-clone the live twin state to run 14-day counterfactual simulations with controls for `ambient temp +0..10°C`, `soiling 1–3×`, `cooling 100–50%`, `maintenance delay 0–14d`, and tariff (default `₹4.00/kWh`).
- [x] **REQ-SIM-02 (`C7`, `U1`):** Compare **Continue** vs. **Thermal Derating** (80% cap 11:00–15:00) vs. **Immediate Scheduled Service** (`₹2,500` cleaning, `₹8,000` inverter service, `₹45,000` emergency breakdown) and allow pinning up to 3 scenarios side-by-side.
- [x] **REQ-OPS-01 (`U5`):** Rank all 22 inverters into a crew maintenance schedule respecting a daily technician bay cap (`1–4` bays/day).
- [x] **REQ-OPS-02 (`U6`):** Produce a structured 4-agent reasoning trace (`Diagnostic -> Prognostic -> Simulation -> Maintenance Planner`) with Human-in-the-Loop approval state and CSV / Markdown work-order & report exports.

### Pillar 6: Non-Blocking 4-Tab Streamlit Dashboard & Zero-Leakage Evaluator (`C8`, `U7`)

- [x] **REQ-UI-01 (`C8`):** Implement a 4-tab Streamlit control room using `@st.cache_data` for data/model bootstrap and `@st.fragment(run_every=0.8)` scoped strictly to active auto-playback so interactive controls never stutter.
- [x] **REQ-UI-02 (`C8`):** Provide 6 one-click sidebar Stage Demo Presets, a live 22-inverter tile grid, interactive `NetworkX`/Plotly causal dependency graph, RUL confidence-band chart, What-If sandbox with pinned comparisons, and Naive SCADA vs. InfraRakshak live alarm comparison.
- [x] **REQ-EVAL-01 (`U7`):** Provide a one-click chronological benchmark scoreboard reporting Precision, Recall, F1, Cloud FA rate, real rain-drop false-spike check, detection latency, root-cause accuracy, RUL MAE, lead time, baseline RMSE/R², twin sync latency, Sensor-Guard catch rate, and Plant 2 cross-plant smoke check.
- [x] **REQ-DOC-01 (`C8`):** Deliver full passing `pytest` suite, concise `VIVA_NOTES.md` covering architecture/metrics/Q&A for hackathon judges, and verified live launch on `http://localhost:8501`. *(Running cleanly on `http://localhost:8502` because sibling `D:\InfraRakshak` occupies `8501`.)*

## Out of Scope (v1)

- Cloud deployment, containerization (Docker), or remote hosting
- User authentication, RBAC, or multi-tenant accounts
- External databases (Postgres/SQLite/Redis) or live SCADA hardware/MQTT integration
- Paid LLM / external cloud API calls (all reasoning traces are deterministic, local, offline-first)
- Pushing code to any remote git repository

## Traceability

| Requirement | Blueprint ID | Phase | Status |
|-------------|--------------|-------|--------|
| REQ-DATA-01..03 | C1 | Phase 1 | Complete |
| REQ-TWIN-01..02 | C2, U2, U3 | Phase 1 | Complete |
| REQ-GUARD-01..03 | C3 | Phase 2 | Complete |
| REQ-ANOM-01..03 | C4, U4 | Phase 2 | Complete |
| REQ-INJ-01..02 | C5 | Phase 3 | Complete |
| REQ-RUL-01 | C6 | Phase 3 | Complete |
| REQ-EVAL-01 (core metrics) | U7 | Phase 3 | Complete |
| REQ-SIM-01..02 | C7, U1 | Phase 4 | Complete |
| REQ-OPS-01..02 | U5, U6 | Phase 4 | Complete |
| REQ-UI-01..02 | C8 | Phase 5 | Complete |
| REQ-EVAL-01 (UI scoreboard) | U7 | Phase 5 | Complete |
| REQ-DOC-01 | C8 | Phase 5 | Complete |

---
*Requirements defined: 2026-12-19*
