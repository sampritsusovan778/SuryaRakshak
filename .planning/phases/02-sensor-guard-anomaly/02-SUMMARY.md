# Phase 2 Summary: Sensor Guard, Hybrid Anomaly Engine & Naive SCADA Counter

**Status:** Complete & Verified
**Date:** 2026-12-19
**Tests:** `19 passed` total (`12` Phase 1 + `7` Phase 2; fixed test night-power setup and re-verified)

## Delivered Artifacts

- `src/sensor_guard.py` — Stateful gap-aware pre-ML `SensorIntegrityGuard` detecting `COMM_DROPOUT`, `NIGHT_GHOST_POWER`, `TEMP_OUT_OF_RANGE`, `TEMP_SPIKE` (`>25.0°C` single consecutive tick), `FLATLINE_TEMP`, `FLATLINE_DC` (non-zero `>10 W` only, 4 consecutive ticks, broken across gaps), and weather faults; outputs `*_CLEAN` safe imputed columns and `rul_frozen=True` without mutating raw telemetry.
- `src/anomaly_engine.py` — `HybridAnomalyEngine` trained strictly on Days 1–10 (`tick_idx < 960`, explicit temporal-leakage guard raising `ValueError` otherwise): IQR-trimmed `Ridge` expected-DC baseline, calibrated Ross NOCT thermal residual, 22-inverter `peer_ratio`, 4D `IsolationForest`, fleet-wide cloud suppression, 3-tick persistence filter, DC vs. AC root-cause attribution (`PV_Strings`, `Inverter_Core`, `DC_Bus_MPPT`), and `apply_to_twin()` updating `PlantTwinState` & `NetworkX` causal DAG nodes.
- `src/naive_scada.py` — Static-threshold SCADA alarm counter (`AC < 200 W` during `08:00–17:00`, `T_mod > 60°C`, `conv_eff < 0.90`) for live contrast.
- `tests/test_phase2_guard_anomaly.py` — 7 tests covering real rain-drop zero-false-spike regressions, Sensor Guard catches, gap-aware flatlines vs. zero-output outages, leakage blocking, Ridge quality, cloud suppression, 3-tick persistence, and root-cause DAG propagation.

## Verified Real-Data Calibration Metrics (Days 11–34 Live)

| Metric | Plant 1 (`4135001`) | Plant 2 (`4136001` Stress) |
|--------|---------------------|----------------------------|
| Ridge Days 1–10 `R²` / `RMSE` | `0.9901` / `35.04 W` | `0.6224` / `245.27 W` |
| IQR trimmed rows (Days 1–10) | `923 / 9,352` | `782 / 8,688` |
| Calibrated NOCT / baseline `conv_eff` | `45.84°C` / `0.9789` | `41.33°C` / `0.9785` |
| Real rain-drop false `TEMP_SPIKE` | **`0`** | **`0`** |
| Live `COMM_DROPOUT` rows caught | `1,154` | `1,858` |
| Live cloud ticks detected | `101` | `257` |
| InfraRakshak persisted alerts | **`79`** (`51` DC_Bus_MPPT, `22` PV_Strings, `6` Inverter_Core) | **`2,241`** (`1,885` DC_Bus_MPPT, `352` PV_Strings, `4` Inverter_Core) |
| Naive SCADA alarms (cloud alarms) | **`1,079`** (`180` cloud) — **92.7% reduction** | **`4,518`** (`899` cloud) |
| Total 3,264-tick pipeline time | `40.7 s` (`~12.5 ms/tick`) | `40.9 s` (`~12.5 ms/tick`) |
