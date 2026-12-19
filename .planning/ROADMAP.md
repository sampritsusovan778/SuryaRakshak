# Roadmap: InfraRakshak-Solar

**Project:** InfraRakshak-Solar (CHAKRAVYUH 2.0 — `GITACVPS002`)
**Structure:** 5 sequential phases from clean data foundation to live stage-ready Streamlit control room.

## Phases

- [x] **Phase 1: Data Loader, Twin State, NetworkX Graph & Replayer** (`C1`, `C2`, `U2`, `U3`) — *Complete (12/12 tests passing)*
- [x] **Phase 2: Sensor Guard, Hybrid Anomaly Engine & Naive SCADA Counter** (`C3`, `C4`, `U4`) — *Complete (`19/19` cumulative tests passing)*
- [x] **Phase 3: Fault Injector, Bootstrap RUL & Zero-Leakage Evaluator** (`C5`, `C6`, `U7`) — *Complete (`28/28` cumulative tests passing; F1=`1.0`, Cloud FA=`0.0`)*
- [x] **Phase 4: What-If Optimizer, Crew Scheduler, 4-Agent Pipeline & Exports** (`C7`, `U1`, `U5`, `U6`) — *Complete (`37/37` cumulative tests passing)*
- [x] **Phase 5: 4-Tab Streamlit Control Room, Stage Presets, Verification & Viva Notes** (`C8`, `U7`) — *Complete (`39/39` cumulative tests passing; live on `http://localhost:8502`)*

---

## Phase Details

### Phase 1: Data Loader, Twin State, NetworkX Graph & Replayer

**Goal:** Establish the fresh `.venv` environment, `requirements.txt`, `pytest.ini`, real dual-plant Kaggle ingestion (with synthetic fallback only if `data/raw/` is empty), normalized physics features, per-inverter 4-subsystem digital twin + `NetworkX` causal graph, and strict chronological replay engine with Time Machine jumps.
**Requirements:** `REQ-DATA-01`, `REQ-DATA-02`, `REQ-DATA-03`, `REQ-TWIN-01`, `REQ-TWIN-02`
**Success Criteria:**
1. Fresh `.venv` installed with pinned `requirements.txt` (`pandas`, `numpy`, `scikit-learn`, `scipy`, `networkx`, `streamlit>=1.37`, `plotly`, `pytest`).
2. Loader ingests both Plant 1 (`4135001`) and Plant 2 (`4136001`) from `data/raw/`, fixes Plant 1's ~10× DC power scaling (`median DC/AC > 5`), parses mismatched timestamp formats explicitly, clips `conv_eff` to `[0, 1]`, aligns to a 15-minute grid without corrupting consecutive-tick flags, and synthesizes per-inverter `INVERTER_MODULE_TEMP`.
3. `scripts/generate_sample_data.py` exists and only activates when `data/raw/` is empty.
4. `DigitalTwinState` maintains 4 subsystem states and a `NetworkX` causal dependency graph for all 22 inverters per plant.
5. `ChronologicalReplayer` strictly separates Days 1–10 (train) vs. Days 11–34 (live) and supports Play/Pause, Step, Fast-Forward (`+6h`/`+1d`/`+5d`), Reset, and Historical Time Machine jumps to `1BY6WEcLGh8j5v7` and `bvBOhCH3iADSZry`.
6. Phase 1 unit tests pass via `.\.venv\Scripts\python.exe -m pytest`.

### Phase 2: Sensor Guard, Hybrid Anomaly Engine & Naive SCADA Counter

**Goal:** Protect ML from corrupted telemetry via the gap-aware Sensor Integrity Guard, build the Days 1–10 trained hybrid anomaly & root-cause engine, and add the naive fixed-threshold SCADA alarm counter for side-by-side comparison.
**Requirements:** `REQ-GUARD-01`, `REQ-GUARD-02`, `REQ-GUARD-03`, `REQ-ANOM-01`, `REQ-ANOM-02`, `REQ-ANOM-03`
**Success Criteria:**
1. Sensor Guard catches consecutive-tick flatlines, night ghost power (`DC > 50 W` when `I == 0`), NaN/comm dropouts, and physics-consistent temperature spikes, while NOT false-firing on Plant 1's `-20.57°C` or Plant 2's `-21.72°C` rain drops.
2. Flagged `SENSOR_FAULT` / `COMM_DROPOUT` ticks emit imputed safe values and expose a freeze-RUL signal to downstream prognostics.
3. Hybrid Anomaly Engine combines IQR-trimmed `Ridge` expected-DC baseline (fit strictly on Days 1–10), Ross NOCT thermal residual, 22-inverter `peer_ratio`, 4D `IsolationForest`, and 3-tick persistence filter.
4. Fleet-wide cloud passes are suppressed (`0` false alarms targeted) while naive fixed-threshold SCADA counter increments for contrast.
5. Root-cause classifier distinguishes `PV_Strings` vs. `Inverter_Core` using DC vs. AC divergence and maps directly onto causal graph nodes.
6. Phase 2 unit tests pass, including explicit real rain-drop regression tests for both Plant 1 and Plant 2.

### Phase 3: Fault Injector, Bootstrap RUL & Zero-Leakage Evaluator

**Goal:** Add isolated fault injection with strict `GroundTruthLog` separation, uncertainty-aware RUL forecasting (`H_crit = 80`, 200-iteration bootstrap 90% CIs), and the chronological zero-leakage benchmark evaluator.
**Requirements:** `REQ-INJ-01`, `REQ-INJ-02`, `REQ-RUL-01`, `REQ-EVAL-01` (core engine)
**Success Criteria:**
1. Fault Injector provides `Cloud Pass`, `Panel Soiling`, `Inverter Overheat`, and `Break Temp Sensor`, returning only raw corrupted telemetry while storing labels/timestamps exclusively in `GroundTruthLog`.
2. `tests/test_no_leakage.py` proves detectors, twin state, and RUL forecaster have zero read/import/argument access to `GroundTruthLog`.
3. RUL forecaster outputs `HealthIndex`, rolling degradation slope, 7-day failure probability, and RUL to `H_crit = 80` with 200-iteration bootstrap 90% CI bounds (and freezes decay on `SENSOR_FAULT`/`COMM_DROPOUT`).
4. Evaluator computes Precision, Recall, F1, Cloud FA rate, real rain-drop false-spike check, detection latency, root-cause accuracy, RUL MAE, lead time, baseline RMSE/R², twin sync latency, Sensor-Guard catch rate, and Plant 2 cross-plant smoke check.
5. Phase 3 unit tests (including `tests/test_no_leakage.py`) pass.

### Phase 4: What-If Optimizer, Crew Scheduler, 4-Agent Pipeline & Exports

**Goal:** Enable cloned-state 14-day counterfactual simulation, cost/derating/service optimization, bay-constrained 22-inverter crew scheduling, deterministic 4-agent reasoning trace with Human-in-the-Loop approval, and CSV/Markdown exports.
**Requirements:** `REQ-SIM-01`, `REQ-SIM-02`, `REQ-OPS-01`, `REQ-OPS-02`
**Success Criteria:**
1. Counterfactual simulator deep-clones current twin state (never mutating live state) for 14-day projections with `ambient temp +0..10°C`, `soiling 1–3×`, `cooling 100–50%`, `maintenance delay 0–14d`, and tariff (default `₹4.00/kWh`).
2. Optimizer compares Continue vs. Thermal Derating (80% cap 11:00–15:00) vs. Immediate Scheduled Service (`₹2,500` cleaning, `₹8,000` inverter service, `₹45,000` emergency breakdown) and supports pinning up to 3 scenarios side-by-side.
3. Crew Scheduler ranks all 22 inverters under a daily technician bay cap (`1–4` bays/day).
4. 4-Agent pipeline produces structured `Diagnostic -> Prognostic -> Simulation -> Maintenance Planner` reasoning trace with HITL sign-off state and clean CSV + Markdown work-order/report exporters.
5. Phase 4 unit tests pass (including state-clone immutability check).

### Phase 5: 4-Tab Streamlit Control Room, Stage Presets, Verification & Viva Notes

**Goal:** Deliver the non-blocking 4-tab Streamlit dashboard with 6 sidebar Stage Demo Presets, full benchmark scoreboard tab, full passing `pytest` suite, `VIVA_NOTES.md`, and verified live server on `http://localhost:8501`.
**Requirements:** `REQ-UI-01`, `REQ-UI-02`, `REQ-EVAL-01` (UI), `REQ-DOC-01`
**Success Criteria:**
1. Dashboard uses `@st.cache_data` for bootstrap and scopes `@st.fragment(run_every=0.8)` strictly to active auto-playback so sliders/tabs/buttons never stall.
2. All 4 tabs render cleanly: live 22-inverter fleet grid & causal graph, diagnostics/RUL confidence bands, What-If sandbox + crew scheduler + 4-agent HITL exports, and one-click zero-leakage evaluator scoreboard.
3. 6 one-click sidebar Stage Demo Presets reliably jump the UI into compelling hackathon demo states.
4. Full `pytest` suite passes cleanly; `VIVA_NOTES.md` documents architecture, metrics, and judge Q&A.
5. Live Streamlit app verified responding cleanly on `http://localhost:8501` with zero console/traceback errors.

---
*Roadmap created: 2026-12-19*
