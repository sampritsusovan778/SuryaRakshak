# Phase 4 Plan: What-If Optimizer, Crew Scheduler, 4-Agent Pipeline & Exports

**Phase:** 4 of 5
**Requirements:** `REQ-SIM-01`, `REQ-SIM-02`, `REQ-OPS-01`, `REQ-OPS-02`
**Blueprint IDs:** `C7`, `U1`, `U5`, `U6`
**Mode:** Interactive (confirm plan before execution)

## Files to Create

1. **`src/what_if_simulator.py`** (`REQ-SIM-01`, `REQ-SIM-02`, `C7`, `U1`):
   - `WhatIfParams` (`ambient_temp_delta_c` `0..10°C`, `soiling_multiplier` `1–3×`, `cooling_efficiency_pct` `100–50%`, `maintenance_delay_days` `0–14d`, `tariff_inr_per_kwh` default `₹4.00/kWh`, `cleaning_cost_inr=₹2,500`, `inverter_service_cost_inr=₹8,000`, `emergency_breakdown_cost_inr=₹45,000`, `derating_cap_ratio=0.80` for `11:00–15:00`, `horizon_days=14`).
   - `WhatIfSimulator.simulate(twin_state, inverter_id, rul_forecast, params)` — deep-clones `twin_state` (strictly mutation-isolated), runs 14-day counterfactuals comparing:
     - **Continue**
     - **Thermal Derating (80% cap 11:00–15:00)**
     - **Immediate Scheduled Service**
   - `ScenarioPinBoard(max_pins=3)` — pins up to 3 scenarios side-by-side and emits comparison DataFrame.
2. **`src/crew_scheduler.py`** (`REQ-OPS-01`, `U5`):
   - `CrewScheduler` ranking all 22 inverters by urgency (`p_fail_7d`, RUL, health deficit) under a validated `daily_bay_cap` (`1–4` bays/day), mapping root cause to `Panel Cleaning (₹2,500)` vs. `Inverter Service (₹8,000)` vs. `Monitor`.
3. **`src/agent_pipeline.py`** (`REQ-OPS-02`, `U6`):
   - Deterministic offline 4-agent reasoning trace (`Diagnostic -> Prognostic -> Simulation -> Maintenance Planner`) with HITL sign-off state (`PENDING_APPROVAL`, `APPROVED`, `REJECTED`), operator name, notes, and timestamp.
4. **`src/exporters.py`** (`REQ-OPS-02`, `U6`):
   - Clean UTF-8 CSV byte exporters (crew schedule & pinned What-If scenarios) and Markdown work-order/incident report exporter including HITL sign-off block.
5. **`tests/test_phase4_sim_ops.py`**:
   - Clone-immutability test (live `PlantTwinState` unchanged after simulation).
   - Physics & cost monotonicity tests (`+temp`, `soiling`, `cooling`, `derating`, `service` vs. `₹45,000` emergency risk).
   - `ScenarioPinBoard` 3-pin cap test.
   - `CrewScheduler` 22-inverter ranking & bay-cap enforcement for `daily_bay_cap ∈ {1, 2, 3, 4}`.
   - 4-Agent pipeline ordering, HITL approve/reject transitions, and CSV/Markdown export validation.

## Execution Steps

1. Write `src/what_if_simulator.py` and `src/crew_scheduler.py`.
2. Write `src/agent_pipeline.py` and `src/exporters.py`.
3. Write `tests/test_phase4_sim_ops.py` and run full `pytest` suite (`Phases 1–4` including zero-leakage AST audit).
4. Update `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `.planning/STATE.md`, write `04-SUMMARY.md`, and commit Phase 4 locally (`no push`).

## Risks & Mitigations

- **Accidental mutation of live twin state during What-If slider sweeps:** Mitigation: `simulate()` immediately calls `twin_state.clone()` and unit tests verify snapshot equality before & after.
- **Zero-leakage audit compliance:** Mitigation: none of the Phase 4 modules import `fault_injector` or `GroundTruthLog`.

---
*Plan created: 2026-12-19 — awaiting confirmation to execute*
