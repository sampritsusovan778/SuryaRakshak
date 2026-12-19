# Phase 3 Plan: Fault Injector, Bootstrap RUL & Zero-Leakage Evaluator

**Phase:** 3 of 5
**Requirements:** `REQ-INJ-01`, `REQ-INJ-02`, `REQ-RUL-01`, `REQ-EVAL-01` (core engine)
**Blueprint IDs:** `C5`, `C6`, `U7`
**Mode:** Interactive (confirm plan before execution)

## Files to Create

1. **`src/fault_injector.py`** (`REQ-INJ-01`, `C5`):
   - `GroundTruthEvent` & `GroundTruthLog` strictly isolated metadata container.
   - `FaultInjector` supporting 4 one-click stress tests:
     - `cloud_pass` — fleet-wide irradiance & proportional DC/AC dip (`expected_root_cause="NONE"`).
     - `panel_soiling` — localized DC drop preserving nominal `conv_eff` & thermal (`expected_root_cause="PV_Strings"`).
     - `inverter_overheat` — gradual bounded `+12..22°C` ramp (`< 95°C`) + `conv_eff` drop (`expected_root_cause="Inverter_Core"`).
     - `break_temp_sensor` — sensor corruption (`spike`, `out_of_range`, or `flatline`) (`expected_sensor_status="SENSOR_FAULT"`).
   - `apply_to_tick(raw_tick_df)` and `apply_to_dataframe(raw_df)` return **only** raw corrupted telemetry (exact same columns as input, zero label columns attached), recording truth exclusively in `self.ground_truth_log`.
2. **`src/rul_forecaster.py`** (`REQ-RUL-01`, `C6`):
   - `RULForecast` dataclass (`health_index`, `slope_per_day`, `rul_days_point`, `rul_ci_low_90`, `rul_ci_high_90`, `p_fail_7d`, `rul_frozen`, `trajectory_days`, `trajectory_median`, `trajectory_p5`, `trajectory_p95`, `status_note`).
   - `BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)`:
     - Tracks valid per-inverter `HealthIndex` history via `record_tick(twin_state, scored_tick_df)`.
     - Enforces `rul_frozen=True` on `SENSOR_FAULT`/`COMM_DROPOUT` (skips history append and freezes RUL decay).
     - Fits rolling linear slope + 200-iteration residual bootstrap for 90% CI (`p5`–`p95`), 7-day failure probability (`p_fail_7d`), and forecast band arrays for Plotly.
3. **`src/evaluator.py`** (`REQ-EVAL-01`, `U7`):
   - `BenchmarkReport` + `run_chronological_benchmark(plant1_ds, plant2_ds=None)` scoring Days 11–34 strictly after inference finishes:
     - Precision, Recall, F1
     - Cloud FA rate & count vs. Naive SCADA cloud/total alarms
     - Real rain-drop false-spike check (Plant 1 `-20.57°C` & Plant 2 `-21.72°C`)
     - Detection latency (ticks & minutes)
     - Root-cause accuracy (`PV_Strings` vs. `Inverter_Core`)
     - RUL MAE & lead time (controlled degradation crossing `H_crit=80`)
     - Baseline `RMSE` & `R²`
     - Twin sync latency (`ms/tick`)
     - Sensor-Guard catch rate (`Break Temp Sensor`)
     - Plant 2 cross-plant smoke check
   - `to_flat_dict()` and `to_markdown()` helpers ready for Phase 5 Tab 4 scoreboard.
4. **`tests/test_no_leakage.py`** (`REQ-INJ-02`, `C5`):
   - Static AST audit proving zero imports/references to `fault_injector` or `GroundTruthLog` across all detection/twin/RUL modules.
   - Column-schema audit proving `FaultInjector` outputs exact raw input columns only.
   - Function-signature audit proving detectors/guard/RUL never accept ground-truth/label arguments.
   - Temporal-split audit confirming `HybridAnomalyEngine.fit()` blocks `tick_idx >= 960`.
5. **`tests/test_phase3_injector_rul_eval.py`**:
   - Unit tests for all 4 fault injections & `GroundTruthLog` isolation.
   - Unit tests for `BootstrapRULForecaster` (healthy, degrading, 200-iter CI ordering, `rul_frozen` freeze check, reproducibility).
   - Full end-to-end `run_chronological_benchmark(plant1_ds, plant2_ds)` assertion test.

## Execution Steps

1. Write `src/fault_injector.py` and `src/rul_forecaster.py`.
2. Write `src/evaluator.py`.
3. Write `tests/test_no_leakage.py` and `tests/test_phase3_injector_rul_eval.py`.
4. Run full `pytest` suite (`Phases 1 + 2 + 3`) and print the real benchmark scoreboard JSON.
5. Update `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `.planning/STATE.md`, write `03-SUMMARY.md`, and commit Phase 3 locally (`no push`).

## Risks & Mitigations

- **Injected fault collisions across windows:** Mitigation: evaluator spaces each stress scenario on distinct non-overlapping tick windows and evaluates `Cloud Pass`, `Panel Soiling`, `Inverter Overheat`, and `Break Temp Sensor` cleanly against `GroundTruthLog`.
- **Bootstrap runtime:** Mitigation: vectorized NumPy 200-draw matrix bootstrap computes in `< 1 ms` per inverter.

---
*Plan created: 2026-12-19 — awaiting confirmation to execute*
