# Phase 1 Summary: Data Loader, Twin State, NetworkX Graph & Replayer

**Status:** Complete & Verified
**Date:** 2026-12-19
**Tests:** `12 passed in 9.10s` (`tests/test_phase1_data_twin.py`)

## Delivered Artifacts

- `requirements.txt`, `pytest.ini` — Offline open-source stack & pytest config.
- `.venv` — Fresh Python `3.14.7` virtual environment (prebuilt wheels: `pandas 3.1.2`, `numpy 2.5.5`, `scikit-learn 1.10.0`, `scipy 1.18.1`, `networkx 3.7`, `streamlit 1.68.0`, `plotly 7.2.0`, `pytest 9.2.0`).
- `src/config.py` — Central plant specs, explicit timestamp formats, Days 1–10 / Days 11–34 split constants, physics thresholds, 4 subsystem names, and underperformer targets.
- `scripts/generate_sample_data.py` — Deterministic synthetic Kaggle-format CSV generator (runs ONLY when `data/raw/` has no CSVs; never overwrites existing files).
- `src/data_loader.py` — Dual-plant loader (`PlantDataset`) handling explicit timestamp parsing, auto 10× DC scaling fix, `conv_eff` clipping to `[0, 1]`, full uniform 3,264-tick 15-min grid reindexing with raw `NaN` preservation, consecutive-tick gap flags (`is_consecutive_gen`, `is_consecutive_weather`), deterministic per-inverter `INVERTER_MODULE_TEMP` synthesis, strictly per-tick peer medians, and dynamic Time Machine event discovery.
- `src/twin_state.py` — `SubsystemState`, `InverterTwinState` (4 subsystems + `NetworkX` causal DAG), and `PlantTwinState` (22 inverters, snapshot DF, mutation-isolated `clone()`).
- `src/replayer.py` — `ChronologicalReplayer` with strict Days 1–10 (`0..959`) train / Days 11–34 (`960..3263`) live split, Play/Pause, Step, Fast-Forward (`+6h`, `+1d`, `+5d`), Reset, Time Machine jumps, and zero-lookahead `get_history_df()`.
- `tests/test_phase1_data_twin.py` — 12 unit & real-data integration tests.

## Verified Real-Data Numbers

- **Plant 1 (`4135001`):** `68,778` raw gen rows, `22` inverters, `3,264` ticks, `3,030` missing inv-ticks, `82` missing weather ticks, `dc_scale_factor=10.0` (`10.2174 → 1.0217`), `conv_eff_clipped_count=18`.
- **Plant 2 (`4136001`):** `67,698` raw gen rows, `22` inverters, `3,264` ticks, `4,110` missing inv-ticks, `5` missing weather ticks, `dc_scale_factor=1.0` (`1.0216`), `conv_eff_clipped_count=18`.
- **Time Machine events (Plant 1):**
  - `underperformer_1BY6WEcLGh8j5v7`: `2020-06-07 13:15:00` (Day 24, tick `2261`, `AC=0.0` vs. peer median `1231.89`)
  - `underperformer_bvBOhCH3iADSZry`: `2020-06-07 13:00:00` (Day 24, tick `2260`, `AC=0.0` vs. peer median `1227.11`)
  - `live_peak_sun`: `2020-06-14 14:00:00` (Day 31, tick `2936`)
