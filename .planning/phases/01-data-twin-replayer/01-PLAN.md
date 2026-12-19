# Phase 1 Plan: Data Loader, Twin State, NetworkX Graph & Replayer

**Phase:** 1 of 5
**Requirements:** `REQ-DATA-01`, `REQ-DATA-02`, `REQ-DATA-03`, `REQ-TWIN-01`, `REQ-TWIN-02`
**Blueprint IDs:** `C1`, `C2`, `U2`, `U3`
**Mode:** Interactive (confirm plan before execution)

## Measured Real-Data Baseline (Verified via stdlib CSV probe)

| Metric | Plant 1 (`4135001`) | Plant 2 (`4136001`) |
|--------|---------------------|---------------------|
| Generation rows | 68,778 (0 dups) | 67,698 (0 dups) |
| Inverters | 22 | 22 |
| Date span (34 days, 15-min) | `2020-05-15 00:00` .. `2020-06-17 23:45` | `2020-05-15 00:00` .. `2020-06-17 23:45` |
| Expected / actual gen ticks | 3,264 / 3,158 | 3,264 / 3,259 |
| Missing inverter-ticks | 3,030 | 4,110 |
| Generation timestamp format | `DD-MM-YYYY HH:MM` | `YYYY-MM-DD HH:MM:SS` |
| Weather timestamp format | `YYYY-MM-DD HH:MM:SS` | `YYYY-MM-DD HH:MM:SS` |
| Weather rows / sensor ID | 3,182 / `HmiyD2TTLFNqkNe` | 3,259 / `iq8k7ZNt4Mwm3w0` |
| Missing weather ticks | 82 (`gen_only=1`, `w_only=25`) | 5 (`gen_only=0`, `w_only=0`) |
| `median(DC/AC)` (`AC > 50, DC > 0`) | `10.2174` → auto-divide DC by `10.0` | `1.0216` → scale `1.0` |
| Raw `AC/DC > 1.0` ramp rows | 18 (clip to `[0, 1]`) | 18 (clip to `[0, 1]`) |
| Max 15-min module temp drop | `-20.57°C` (real rain drop) | `-21.72°C` (real rain drop) |
| Lowest cumulative AC inverters | `bvBOhCH3iADSZry` (218.3 kWh), `1BY6WEcLGh8j5v7` (221.7 kWh) | N/A (stress fleet) |

## Files to Create

1. **`requirements.txt`** — Core offline open-source stack (`pandas`, `numpy`, `scikit-learn`, `scipy`, `networkx`, `streamlit>=1.37`, `plotly`, `pytest`).
2. **`pytest.ini`** — Test discovery (`testpaths = tests`, `pythonpath = .`).
3. **`src/__init__.py`** — Package marker.
4. **`src/config.py`** — Central constants:
   - `DATA_RAW_DIR = Path("data/raw")`
   - Plant specs dict (`4135001` and `4136001`, filenames, explicit timestamp formats, weather sensor IDs)
   - Train/live split constants: `TRAIN_DAYS = 10` (ticks `0..959`), `LIVE_START_TICK = 960` (`Days 11–34`, ticks `960..3263`), `FREQ = "15min"`, `TICKS_PER_DAY = 96`
   - Physics constants: `DC_SCALE_RATIO_THRESHOLD = 5.0`, `DAYLIGHT_IRRAD_THRESHOLD = 0.05`, `EFF_CLIP_MIN = 0.0`, `EFF_CLIP_MAX = 1.0`, `NOCT_DEFAULT = 45.0`
   - Time Machine target inverters: `UNDERPERFORMER_INVERTERS = ("1BY6WEcLGh8j5v7", "bvBOhCH3iADSZry")`
   - Subsystem names: `("PV_Strings", "DC_Bus_MPPT", "Inverter_Core", "Cooling_Thermal")`
   - Cost/tariff defaults stored here (unused until Phase 4) or kept scoped to Phase 1 constants only (prefer keeping `config.py` clean and extensible).
5. **`scripts/generate_sample_data.py`** — Deterministic synthetic 22-inverter, 34-day CSV generator matching exact Kaggle schemas & quirks (`Plant 1` 10× DC scaling + `DD-MM-YYYY HH:MM`), invoked **only** if `data/raw/` has no matching CSVs (never overwrites real CSVs).
6. **`src/data_loader.py`** — Dual-plant loader & normalizer:
   - `ensure_data_available(data_dir)` — calls synthetic fallback only when `data/raw/` is empty; never overwrites real files.
   - `load_plant_data(plant_id, data_dir=None)` — returns structured `PlantDataset` dataclass (`plant_id`, `df`, `metadata`, `inverters`, `train_end_ts`, `live_start_ts`, `time_machine_events`).
   - Explicit timestamp parsing per file format (`format=...`, zero silent inference).
   - Auto-correction of Plant 1 ~10× DC scaling when `median(DC_POWER / AC_POWER) > 5.0` (filtered on `AC_POWER > 50` and `DC_POWER > 0`), recording `dc_scale_factor` in `metadata`.
   - Computation of `conv_eff_raw` and clipped `conv_eff` (`clip(0.0, 1.0)`, `0.0` when `DC_POWER <= 0`), recording `conv_eff_clipped_count` (must equal `18` for both real plants).
   - Full uniform 15-minute grid reindexing across all 22 inverters × 3,264 ticks (preserving raw `NaN` on missing rows; NO silent forward-fill of raw telemetry).
   - Explicit gap flags: `is_gen_missing`, `is_weather_missing`, `is_consecutive_gen`, `is_consecutive_weather` (computed strictly on 900-second adjacent steps so Phase 2 deltas/flatlines never bridge across gaps).
   - Per-inverter physics proxy `INVERTER_MODULE_TEMP` synthesized deterministically from `MODULE_TEMPERATURE`, `AMBIENT_TEMPERATURE`, `IRRADIATION`, normalized AC load ratio, and fixed per-inverter thermal offset.
   - Fleet-wide `peer_ac_median` / `peer_dc_median` helper columns marked strictly per-tick (no cross-tick lookahead).
   - Dynamic discovery of Time Machine jump timestamps in Days 11–34 for `1BY6WEcLGh8j5v7` and `bvBOhCH3iADSZry` (peak daytime drop vs. fleet median, falling back gracefully on synthetic/Plant 2).
7. **`src/twin_state.py`** — Component Digital Twin & NetworkX Causal Graph:
   - `SubsystemState` dataclass (`name`, `health_score`, `status`, `anomaly_score`, `evidence`, `last_updated`).
   - `InverterTwinState` dataclass: 22 inverters each holding 4 subsystems (`PV_Strings`, `DC_Bus_MPPT`, `Inverter_Core`, `Cooling_Thermal`), `health_index`, `overall_status`, `rul_frozen`, `last_telemetry`, `last_tick_ts`, `is_missing`, `causal_graph` (`nx.DiGraph`).
   - `build_inverter_causal_graph(inverter_id)` — DAG linking `Weather_Irradiance` & `Weather_AmbientTemp` → `PV_Strings` → `DC_Bus_MPPT` → `Inverter_Core` ← `Cooling_Thermal` → `Grid_AC_Output` with physical edge mechanism metadata.
   - `PlantTwinState` manager with `update_from_tick(tick_df, timestamp)`, `get_inverter(id)`, `get_fleet_snapshot_df()`, `clone()` (clean deep copy for Phase 4 What-If sandbox), and `reset()`.
8. **`src/replayer.py`** — Strict Chronological Replay Engine:
   - `ChronologicalReplayer(dataset, twin_state=None)` starting at `LIVE_START_TICK` (`960`, Day 11 `00:00`) by default.
   - `get_train_df()` — strictly Days 1–10 (`tick_idx < 960`).
   - `get_live_df()` — strictly Days 11–34 (`tick_idx >= 960`).
   - Playback controls: `play()`, `pause()`, `is_playing`, `step(n=1)`, `fast_forward(hours=0, days=0)` (helpers for `+6h`, `+1d`, `+5d`), `reset(to_live_start=True)`, `jump_to_tick(tick_idx)`, `jump_to_timestamp(ts)`, `jump_to_event(event_key)`.
   - Zero-lookahead accessors: `current_tick`, `current_timestamp`, `current_day`, `get_current_frame()`, `get_history_df(inverter_id=None, window_ticks=None)` (strictly `tick_idx <= current_tick`), `progress_fraction`.
   - `advance_if_playing()` hook for Phase 5 `@st.fragment(run_every=0.8)`.
   - `time_machine_events` dictionary exposing real Plant 1 underperformer jump targets (`1BY6WEcLGh8j5v7`, `bvBOhCH3iADSZry`).
9. **`tests/test_phase1_data_twin.py`** — Verification suite covering:
   - Real Plant 1 & Plant 2 ingestion, inverter counts (`22`), date range (`3,264` ticks), zero duplicates.
   - Plant 1 DC scaling auto-fix (`dc_scale_factor == 10.0`, post-fix `median(DC/AC) ≈ 1.02`) and Plant 2 (`dc_scale_factor == 1.0`).
   - `conv_eff` clipped to `[0, 1]` with `conv_eff_clipped_count == 18` on both plants.
   - Gap flags on Plant 2 (`missing_inv_ticks == 4110`) and Plant 1 (`missing_inv_ticks == 3030`); raw `NaN` preserved; `is_consecutive_gen == False` right after gaps.
   - Synthesized `INVERTER_MODULE_TEMP` varies across inverters and tracks weather temperature + load.
   - Synthetic fallback creates valid CSVs in a `tmp_path` when empty and does NOT overwrite real CSVs.
   - `PlantTwinState` initializes 22 inverters × 4 subsystems + valid `nx.DiGraph` DAG (acyclic, expected nodes/edges), updates cleanly from a replay tick, and `clone()` is mutation-isolated.
   - `ChronologicalReplayer` train/live boundary (`max(train_ts) < min(live_ts)`, `960` train ticks / `2,304` live ticks), Step, FF (`+6h`, `+1d`, `+5d`), Reset, Time Machine jumps to both `1BY6WEcLGh8j5v7` and `bvBOhCH3iADSZry`, and strict zero-lookahead check (`get_history_df()` never contains `DATE_TIME > current_timestamp`).

## Execution Steps

1. Create fresh `.venv` using system Python `3.14.7`, write `requirements.txt` & `pytest.ini`, install packages with `.\.venv\Scripts\pip.exe`, verify imports/versions (flag any Python 3.14 wheel issues immediately).
2. Write `src/__init__.py`, `src/config.py`, and `scripts/generate_sample_data.py`.
3. Write `src/data_loader.py` and verify real Plant 1 + Plant 2 loading metrics.
4. Write `src/twin_state.py` and `src/replayer.py`.
5. Write and run `tests/test_phase1_data_twin.py` via `.\.venv\Scripts\python.exe -m pytest -v`.
6. Update `.planning/REQUIREMENTS.md` and `.planning/STATE.md` checkboxes, then commit Phase 1 locally (`no push`).

## Risks & Mitigations

- **Python 3.14 wheel availability:** `scipy`/`scikit-learn`/`pandas`/`streamlit` may require latest pip wheels on Python 3.14.7. Mitigation: upgrade pip inside `.venv` first and verify every import immediately in Step 1 before writing code.
- **Unmatched timestamps in Plant 1 weather (`gen_only=1`, `w_only=25`):** Mitigation: reindex both generation and weather onto the master 3,264-tick grid (`2020-05-15 00:00`..`2020-06-17 23:45`) before left-merging weather onto `(inverter_id, DATE_TIME)` so all ticks align deterministically.
- **Lookahead leakage:** Mitigation: `replayer.get_history_df()` strictly slices `<= current_tick`; per-tick peer medians only aggregate inverters sharing the same `DATE_TIME`.
- **Consecutive-tick flag correctness:** Mitigation: compute `is_consecutive_gen` from observed non-missing timestamps on the exact 15-min grid (`prev_observed & curr_observed`), never just `df.diff()` on dropped-gap rows.

---
*Plan created: 2026-12-19 — awaiting confirmation to execute*
