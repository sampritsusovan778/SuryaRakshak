# InfraRakshak-Solar — Viva & Judge Notes

**Hackathon:** CHAKRAVYUH 2.0 · **Problem Statement:** `GITACVPS002` (Digital Twin & Predictive Failure Detection)
**Stack:** 100% local, offline-first open-source (`pandas`, `numpy`, `scikit-learn`, `scipy`, `networkx`, `streamlit`, `plotly`, `pytest`). Zero cloud APIs, zero paid keys, zero external DB.

---

## 1. 30-Second Elevator Pitch

Conventional solar SCADA uses static thresholds: passing clouds trigger false alarms, broken sensors masquerade as equipment failures, early multivariate degradation goes unnoticed, and engineers lack a safe sandbox before committing limited maintenance bays.

**InfraRakshak-Solar** builds a component-level **Digital Twin** of a real 22-inverter Indian solar plant (Kaggle Plant 1 `4135001` primary + Plant 2 `4136001` cross-plant stress fleet), combining:
1. A **gap-aware pre-ML Sensor Integrity Guard** that catches flatlines, night ghost power, spikes, and comm dropouts—and **freezes RUL decay** on corrupted telemetry.
2. A **context-aware Hybrid Anomaly Engine** (IQR-trimmed `Ridge` + Ross NOCT thermal residual + 22-inverter `peer_ratio` + 4D `IsolationForest` + fleet-wide cloud suppression + 3-tick persistence filter).
3. **DC vs. AC root-cause attribution** highlighted on a live **NetworkX causal DAG** (`PV_Strings` vs. `Inverter_Core` vs. `DC_Bus_MPPT`).
4. **200-iteration bootstrap RUL forecasting** (`H_crit = 80`, 90% CIs, `P(fail ≤7d)`).
5. A **cloned-state 14-day What-If optimizer** (`Continue` vs. `Thermal Derating 80% 11:00–15:00` vs. `Immediate Scheduled Service`), **bay-constrained 22-inverter Crew Scheduler** (`1–4` bays/day), and **offline 4-agent HITL reasoning trace** with CSV/Markdown exports.

---

## 2. Verified Real-Data Quirks Handled Explicitly

| Quirk | Plant 1 (`4135001`) | Plant 2 (`4136001`) | How InfraRakshak Handles It |
|---|---|---|---|
| Timestamp format mismatch | `DD-MM-YYYY HH:MM` (gen) vs. `YYYY-MM-DD HH:MM:SS` (weather) | Both `YYYY-MM-DD HH:MM:SS` | Explicit `format=` per file (no guessing) |
| ~10× DC power scaling quirk | `median(DC/AC) = 10.2174` | `1.0216` | Auto-divides DC by `10.0` when `median(DC/AC) > 5` |
| Ramp rows with `AC/DC > 1.0` | `18` rows | `18` rows | `conv_eff` clipped to `[0, 1]` |
| Missing inverter-ticks | `3,030` | `4,110` | Uniform 3,264-tick grid keeping raw `NaN`s + `is_consecutive_gen` |
| Single weather sensor | `HmiyD2TTLFNqkNe` | `iq8k7ZNt4Mwm3w0` | Deterministic per-inverter `INVERTER_MODULE_TEMP` proxy |
| Real rain-drop cooling | `-20.57°C` (`2020-06-06 14:45`) | `-21.72°C` (`2020-05-31 14:30`) | `temp_max_step_delta_c = 25.0°C` → **`0` false spikes** |
| Historical underperformers | `bvBOhCH3iADSZry` (`218.3 kWh`), `1BY6WEcLGh8j5v7` (`221.7 kWh`) | Stress fleet | One-click Time Machine jump (`2020-06-07 13:00/13:15`) |

---

## 3. Verified Zero-Leakage Benchmark Results

Enforced by **`tests/test_no_leakage.py`** (static AST import audit, runtime signature audit, injector output-column schema audit, and Days 1–10 temporal-split guard):

| Metric | Value | Notes |
|---|---|---|
| Precision / Recall / F1 | **`1.0` / `1.0` / `1.0`** | Blind stress windows, `GroundTruthLog` opened only post-inference |
| Cloud FA Rate (IR vs. Naive SCADA) | **`0.0`** (`0` vs. **`45`** cloud alarms) | Fleet-wide peer consensus + thermal-inertia lag detection |
| Rain-Drop False Spikes (P1 / P2) | **`0` / `0`** | Clears `-20.57°C` & `-21.72°C` real drops |
| Detection Latency | **`2.0 ticks` (`30.0 min`)** | Theoretical minimum with 3-tick persistence filter |
| Root-Cause Accuracy | **`1.0`** | `PV_Strings`, `Inverter_Core`, `SENSOR_FAULT` |
| RUL MAE / Lead Time | **`0.11 days` / `6.75 days`** | 200-iter bootstrap vs. `H_crit = 80` |
| Held-Out Live Baseline `RMSE` / `R²` | **`64.53 W` / `0.9659`** | Train Days 1–10 `R² = 0.9901` (`RMSE = 35.04 W`) |
| Twin Sync Latency | **`21.88 ms/tick`** | Huge headroom inside `800 ms` live playback |
| Sensor-Guard Catch Rate | **`1.0`** | `0`-tick latency on broken temp sensor |
| Plant 2 Cross-Plant Smoke Check | **`PASS`** | Handles `4,110` missing ticks with `0` rain-drop false spikes |
| Full Real-Plant Alarm Reduction | **`92.7%`** | Plant 1 live: `1,079` Naive SCADA alarms vs. `79` InfraRakshak alerts |

---

## 4. 3-Minute Live Stage Demo Script

1. **Preset 1 (`Peak Sun`)** — Show 22-inverter live tile grid, clean `NetworkX` causal DAG, and Plant 1 Days 1–10 `R² = 0.9901`.
2. **Preset 2 (`Cloud Pass`)** — Point out `Cloud Suppression: ACTIVE (0 FA)` vs. jumping **Naive SCADA Alarms** counter.
3. **Preset 3 (`Soiling`)** — Show DC drop with nominal `conv_eff`, `PV_Strings` highlighted red in causal DAG.
4. **Preset 4 (`Overheat`)** — Show `Inverter_Core` root cause + Tab 2 **RUL 90% CI band** crossing `H_crit = 80`.
5. **Preset 5 (`Break Sensor`)** — Show `132°C` caught instantly as `SENSOR_FAULT`, safe imputed value used, and **RUL frozen banner**.
6. **Preset 6 (`Time Machine`)** — Jump to **real** Plant 1 outage on `1BY6WEcLGh8j5v7` (`2020-06-07 13:15`, `AC = 0 W` vs. peer median `1,231.9 W`).
7. **Tab 3 (`What-If, Crew & Agents`)** — Drag Ambient `+6°C`, pin scenario, show **₹8,000 service avoiding ₹45,000 breakdown**, adjust bay cap `1–4`, click **Approve Work Order** (4-agent trace), and download Markdown/CSV.
8. **Tab 4 (`Zero-Leakage Evaluator`)** — Click **Run Full Chronological Benchmark** to prove live zero-leakage metrics + open audit-only `GroundTruthLog`.

---

## 5. Likely Judge Q&A

- **Q: How do you prove zero data leakage?**
  `tests/test_no_leakage.py` runs an AST audit proving none of the 8 detection/twin/RUL modules import or mention `fault_injector` or `GroundTruthLog`. `FaultInjector.apply_to_tick()` returns the exact raw input column schema. `HybridAnomalyEngine.fit()` raises `ValueError` if any row has `tick_idx >= 960` (past Day 10).
- **Q: Why didn't your cloud-pass thermal inertia trigger false alarms?**
  When irradiance drops suddenly under a cloud deck, all 22 panels stay temporarily warm above steady-state Ross NOCT (`t_res > 0`). We combine fleet-wide thermal lag detection (`fleet_thermal_lag`) with peer-relative thermal divergence (`T_inv - median(T_fleet) >= 4.0°C`), suppressing uniform cloud cooling lag while still catching localized inverter overheats in 2 ticks.
- **Q: Why didn't you use an LLM API for the 4-agent pipeline?**
  Hackathon reliability & zero external dependencies: deterministic structured agents grounded strictly in live twin, RUL, and counterfactual simulator state never hallucinate numbers and run offline in milliseconds.
- **Q: Why not use deep learning (LSTM/Transformer)?**
  With only 10 training days (960 ticks per inverter) and strong physical laws (Ross NOCT, irradiance linearity, conversion efficiency), IQR-trimmed Ridge + 4D IsolationForest delivers `R² = 0.9901` train / `0.9659` held-out live, runs in `~21 ms/tick`, and produces immediately interpretable physical residuals.
