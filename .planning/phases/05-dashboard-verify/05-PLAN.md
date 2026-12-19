# Phase 5 Plan: 4-Tab Streamlit Control Room, Stage Presets, Verification & Viva Notes

**Phase:** 5 of 5
**Requirements:** `REQ-UI-01`, `REQ-UI-02`, `REQ-EVAL-01` (UI scoreboard), `REQ-DOC-01`
**Blueprint IDs:** `C8`, `U7`
**Mode:** Interactive (confirm plan before execution)

## Files to Create

1. **`app/__init__.py`** — Package marker.
2. **`app/charts.py`** — Clean dark-theme Plotly chart builders:
   - `build_causal_dag_figure(inverter_twin)` — Interactive `NetworkX` causal dependency DAG highlighting active root-cause subsystem nodes & physical edge mechanisms.
   - `build_rul_band_figure(rul_forecast)` — 30-day degradation median curve + 90% bootstrap confidence band (`p5`–`p95`) + `H_crit = 80` threshold line.
   - `build_what_if_figure(what_if_result)` — 14-day counterfactual health curves for Continue vs. Thermal Derating (80% 11:00–15:00) vs. Immediate Service.
   - `build_dc_tracking_figure(history_df, inverter_id)` — Live DC Actual vs. Ridge Expected-DC curve with cloud/alert markers.
   - `build_alarm_comparison_figure(naive_count, naive_cloud, ir_count, ir_cloud)` — Naive SCADA vs. InfraRakshak noise-reduction bar chart.
3. **`app/dashboard.py`** — Non-blocking 4-tab Streamlit control room (`http://localhost:8501`):
   - `@st.cache_data` for real dual-plant dataset loading and Days 1–10 model training.
   - Scoped `@st.fragment(run_every=0.8)` running **strictly** during active auto-playback so sliders/tabs/buttons never stutter.
   - Sidebar: Plant 1/Plant 2 switcher, Playback (`Play/Pause`, `Step`, `+6h`, `+1d`, `+5d`, `Reset`), Historical Time Machine (`1BY6WEcLGh8j5v7`, `bvBOhCH3iADSZry`, `Live Peak Irradiance`), Manual Fault Injector, and **6 one-click Stage Demo Presets**:
     1. Normal Peak Sun
     2. Cloud Pass (FA Check)
     3. Panel Soiling (`PV_Strings`)
     4. Inverter Overheat (`Inverter_Core`)
     5. Break Temp Sensor (`SENSOR_FAULT` + `RUL Frozen`)
     6. Historical Underperformer (`1BY6WEcLGh8j5v7`)
   - 4 Tabs:
     - **Tab 1: Fleet Digital Twin** — KPI strip, 22-inverter color-coded tile grid, causal DAG, DC tracking chart.
     - **Tab 2: Diagnostics & RUL** — Subsystem health bars, Sensor Guard / `rul_frozen` status, bootstrap RUL 90% CI band chart, residuals, Naive vs. InfraRakshak alarm chart.
     - **Tab 3: What-If, Crew & Agents** — 14-day sliders + 3-strategy optimizer, Pin Scenario (max 3) + CSV download, 22-inverter bay-capped Crew Scheduler (`1–4` bays/day) + CSV download, 4-Agent Reasoning Trace with HITL Approve/Reject & Markdown work-order export.
     - **Tab 4: Zero-Leakage Evaluator** — One-click benchmark scoreboard, per-event stress results, Markdown export, and audit-only `GroundTruthLog` view.
4. **`tests/test_phase5_smoke.py`** — Chart builder smoke tests, dashboard preset execution smoke test, and headless Streamlit `AppTest` check confirming zero runtime exceptions across initial render and tab interactions.
5. **`VIVA_NOTES.md`** — Concise CHAKRAVYUH 2.0 judge brief covering architecture, real-data quirks, verified zero-leakage metrics, live stage demo script, and Q&A.

## Execution Steps

1. Write `app/__init__.py` and `app/charts.py`.
2. Write `app/dashboard.py` with clean dark styling, scoped `@st.fragment(run_every=0.8)`, 6 stage presets, and 4 tabs.
3. Write `tests/test_phase5_smoke.py` and `VIVA_NOTES.md`.
4. Run **full** `pytest` suite (`Phases 1–5` + zero-leakage audit).
5. Launch Streamlit on port `8501`, verify HTTP `200` + live browser render (zero console/UI tracebacks across tabs & presets).
6. Update `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `.planning/STATE.md`, write `05-SUMMARY.md`, and commit Phase 5 locally (`no push`).

## Risks & Mitigations

- **Streamlit reruns stalling widgets:** Mitigation: keep `@st.fragment(run_every=0.8)` narrowly scoped to the playback ticker and cache CSV/Ridge/IsolationForest bootstrap via `@st.cache_data`.
- **Stage presets accidentally leaking labels to detectors:** Mitigation: presets invoke `FaultInjector.schedule_fault()` + `apply_to_tick()` and feed **only** raw corrupted telemetry into `SensorIntegrityGuard` and `HybridAnomalyEngine`.

---
*Plan created: 2026-12-19 — awaiting confirmation to execute*
