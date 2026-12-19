# Phase 2 Plan: Sensor Guard, Hybrid Anomaly Engine & Naive SCADA Counter

**Phase:** 2 of 5
**Requirements:** `REQ-GUARD-01`, `REQ-GUARD-02`, `REQ-GUARD-03`, `REQ-ANOM-01`, `REQ-ANOM-02`, `REQ-ANOM-03`
**Blueprint IDs:** `C3`, `C4`, `U4`
**Mode:** Interactive (confirm plan before execution)

## Measured Real-Data Calibration Baseline

| Signal | Plant 1 (`4135001`) | Plant 2 (`4136001`) | Calibration Decision |
|--------|---------------------|---------------------|----------------------|
| Sharpest 15-min module temp drop | `-20.57°C` (`2020-06-06 14:45`, `dirr=-0.20`) | `-21.72°C` (`2020-05-31 14:30`, `dirr=-0.37`) | `temp_max_step_delta_c = 25.0°C` (0 false rain-drop spikes) |
| Sharpest 15-min module temp rise | `+15.82°C` (`2020-06-06 13:45`, `dirr=+0.23`) | `+13.80°C` (`2020-06-01 12:00`, `dirr=+0.59`) | Cleared by `25.0°C` threshold |
| Module temp range | `[18.14, 65.55]°C` | `[20.27, 66.64]°C` | Physical bounds `[-5.0, 110.0]°C` |
| Night ghost power (`DC > 50 W, I == 0`) | `0 / 30,398` | `0 / 28,976` | Zero real false positives |
| Daytime `DC == 0` (`I > 0.2`) | `63` rows | `3,758` rows | Equipment outage, **NOT** sensor flatline |
| Exact `ΔDC == 0` daylight rows | `48` | `3,246` | Flatline checks **non-zero** DC (`DC > 10`) only |
| Exact `ΔT_inv == 0` daylight rows | `0` | `0` | `flatline_ticks = 4` consecutive ticks (`1e-4` tol) |

## Files to Create

1. **`src/sensor_guard.py`** (`REQ-GUARD-01..03`):
   - `SensorGuardConfig` dataclass with calibrated bounds above.
   - `SensorIntegrityGuard` supporting both batch (`evaluate_dataframe(df)`) and stateful tick-by-tick (`evaluate_tick(tick_df)`) execution.
   - Checks executed **before** any ML model:
     1. Missing generation row / `NaN` in `DC_POWER` or `AC_POWER` → `COMM_DROPOUT`.
     2. Night ghost power (`DC_POWER > 50.0` when `IRRADIATION <= 0.001`) → `SENSOR_FAULT` (`NIGHT_GHOST_POWER`).
     3. Out-of-range temperature (`< -5°C` or `> 110°C`) → `SENSOR_FAULT` (`TEMP_OUT_OF_RANGE`).
     4. Single-tick temperature spike (`|ΔT| > 25.0°C` on consecutive 15-min ticks only) → `SENSOR_FAULT` (`TEMP_SPIKE`).
     5. Consecutive-tick non-zero flatline (`flatline_ticks = 4`) on `INVERTER_MODULE_TEMP` or `DC_POWER > 10.0` (breaks strictly across gaps) → `SENSOR_FAULT` (`FLATLINE_TEMP` / `FLATLINE_DC`).
     6. Missing/out-of-range weather sensor readings → `COMM_DROPOUT` / `SENSOR_FAULT` (`WEATHER_MISSING` / `WEATHER_OUT_OF_RANGE`).
   - Safe imputation produces `*_CLEAN` columns (`DC_POWER_CLEAN`, `AC_POWER_CLEAN`, `INVERTER_MODULE_TEMP_CLEAN`, `AMBIENT_TEMPERATURE_CLEAN`, `MODULE_TEMPERATURE_CLEAN`, `IRRADIATION_CLEAN`) without ever mutating raw telemetry.
   - Outputs `sensor_status` (`OK`, `SENSOR_FAULT`, `COMM_DROPOUT`), `sensor_fault_reason`, and `rul_frozen` (`True` on corrupted/missing ticks).
2. **`src/anomaly_engine.py`** (`REQ-ANOM-01..03`):
   - `HybridAnomalyEngine` trained strictly on Days 1–10 (`tick_idx < 960`) clean daylight ticks:
     - **IQR-trimmed `Ridge` Expected-DC Baseline:** Fits per-plant `Ridge(alpha=1.0)` on `[IRRADIATION, AMBIENT_TEMPERATURE, MODULE_TEMPERATURE, IRRADIATION*MODULE_TEMPERATURE, inv_onehot]` after `[Q1 - 1.5*IQR, Q3 + 1.5*IQR]` residual trimming on Days 1–10. Tracks train & held-out `baseline_rmse` and `baseline_r2`.
     - **Ross NOCT Thermal Residual:** Calibrates effective `NOCT` (clamped `[38, 52]°C`) from Days 1–10 daylight slope (`T_expected = T_amb + ((NOCT - 20)/0.8) * I`), computes `thermal_residual = INVERTER_MODULE_TEMP_CLEAN - T_expected`.
     - **22-Inverter `peer_ratio`:** Clean per-tick ratio of inverter DC/AC power to fleet median.
     - **4D `IsolationForest`:** Trained strictly on Days 1–10 clean daylight `[dc_residual_norm, thermal_residual_z, peer_ratio_dev, conv_eff_drop]`, emitting normalized `iforest_score` in `[0, 1]`.
     - **Fleet-Wide Cloud Suppression:** Flags `is_cloud_event` when irradiance drops or fleet median power dips while healthy peer spread stays tight (`peer_ratio ≈ 1.0`), suppressing cloud-induced false alarms (`0` targeted).
     - **3-Tick Persistence Filter:** Tracks consecutive anomalous daylight ticks per inverter; raises active `anomaly_alert` only at `persistence >= 3` (cleared cleanly on healthy ticks or `SENSOR_FAULT`/`COMM_DROPOUT`).
     - **DC vs. AC Root-Cause Classifier (`U4`):** Attributes alerted inverters to `PV_Strings` (soiling/string loss: DC deficit with nominal `conv_eff` & thermal), `Inverter_Core` (thermal/IGBT/cooling: low `conv_eff` or high `thermal_residual`), or `DC_Bus_MPPT` (hard outage: `peer_ratio < 0.15`), with helper `apply_to_twin(twin_state, scored_tick_df)` updating subsystem health scores, `root_cause`, `rul_frozen`, and `NetworkX` DAG nodes.
3. **`src/naive_scada.py`** (`REQ-ANOM-02`):
   - Static-threshold baseline (`AC_POWER < 200 W` during `08:00–17:00`, `MODULE_TEMPERATURE > 60°C`, `conv_eff < 0.90` when `AC > 10`) tracking tick alarms and cumulative `naive_alarm_count` vs. `infrarakshak_alarm_count`.
4. **`tests/test_phase2_guard_anomaly.py`**:
   - Real Plant 1 (`-20.57°C` / `+15.82°C`) and Plant 2 (`-21.72°C` / `+13.80°C`) rain-drop zero-false-spike regression tests.
   - Sensor Guard catch tests: flatline temp, non-zero flatline DC, night ghost power, out-of-range temp, `>25°C` single-tick spike, comm dropout, `rul_frozen=True`, safe finite imputed values.
   - Zero-output daytime outages (`DC == 0`) NOT flagged as flatlines.
   - Gap-breaking flatline test (identical readings across a missing tick do not trigger).
   - Strict Days 1–10 training verification + Plant 1 Ridge `R² > 0.90`.
   - Fleet-wide cloud-pass suppression test (`0` InfraRakshak false alarms while Naive SCADA fires).
   - 3-tick persistence filter test (1 & 2 ticks suppressed, tick 3 triggers).
   - Root-cause separation test (`PV_Strings` vs. `Inverter_Core`) + `PlantTwinState` causal DAG propagation check.

## Execution Steps

1. Write `src/sensor_guard.py` and `src/naive_scada.py`.
2. Write `src/anomaly_engine.py` with Days 1–10 training, cloud suppression, 3-tick persistence, root-cause attribution, and `apply_to_twin`.
3. Write `tests/test_phase2_guard_anomaly.py` and run full pytest suite (`tests/test_phase1_data_twin.py` + `tests/test_phase2_guard_anomaly.py`).
4. Verify live calibration stats on Plant 1 & Plant 2 (rain-drop false spikes = `0`, Ridge `RMSE`/`R²`, Naive vs. InfraRakshak alarm counts).
5. Update `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `.planning/STATE.md`, write `02-SUMMARY.md`, and commit Phase 2 locally (`no push`).

## Risks & Mitigations

- **Masking real overheat faults in Sensor Guard:** Mitigation: `temp_max_step_delta_c = 25.0°C` and `temp_max_c = 110.0°C` catch broken sensors while letting realistic `+12..25°C` gradual inverter overheats pass cleanly to the Anomaly Engine.
- **Over-suppressing plant-wide real faults with Cloud Suppression:** Mitigation: Cloud suppression checks `IRRADIATION` drop / low-irradiance regime AND low cross-inverter dispersion (`std(peer_ratio) < 0.15`), so single-inverter drops or inverter thermal faults are never masked.

---
*Plan created: 2026-12-19 — awaiting confirmation to execute*
