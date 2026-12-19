# InfraRakshak-Solar

## What This Is

A pure-software Digital Twin & Predictive Failure Detection platform built for the **CHAKRAVYUH 2.0** hackathon (Problem Statement ID: `GITACVPS002`). It models a utility-scale, 22-inverter Indian solar power plant from real Kaggle telemetry—with Plant 1 (`4135001`) as the primary plant and Plant 2 (`4136001`) as the cross-plant stress fleet—running locally as an interactive Streamlit control room on `http://localhost:8501`.

## Core Value

Eliminate false alarms from weather transients and broken sensors while surfacing real early-stage inverter/string degradation with causal root-cause attribution, uncertainty-aware Remaining Useful Life (RUL), and zero-leakage counterfactual maintenance planning.

## Target Users

1. **Solar Plant O&M Engineers / Operators** — Live monitoring across 22 inverters, root-cause diagnosis (`PV_Strings` vs. `Inverter_Core`), crew scheduling under daily bay caps, and Human-in-the-Loop work-order sign-off.
2. **Hackathon Judges** — One-click stage demo presets, isolated fault injection stress tests, what-if heatwave/delay sliders, and a transparent zero-leakage chronological benchmark scoreboard.

## Problem Being Solved

Conventional SCADA monitoring uses static thresholds that fail under shifting weather and load:
- Passing clouds trigger false alarms across the fleet.
- Broken sensors (flatlines, spikes, night ghost power, comm dropouts) masquerade as equipment failures and corrupt health/RUL decay.
- Early multivariate degradation goes unnoticed until unplanned breakdowns occur.
- Operators lack a safe sandbox to test what-if heatwave, soiling, cooling loss, and maintenance-delay scenarios before committing scarce technician bays.

## Staged Data & Known Real-World Quirks

Four real Kaggle CSVs are staged locally in `data/raw/` (gitignored):
- `Plant_1_Generation_Data.csv` (4,839,076 bytes) — Plant `4135001`, timestamp format `DD-MM-YYYY HH:MM`, ~10× DC power scaling quirk (`median DC/AC > 5`).
- `Plant_1_Weather_Sensor_Data.csv` (287,847 bytes) — Plant `4135001`, timestamp format `YYYY-MM-DD HH:MM:SS`, single sensor `HmiyD2TTLFNqkNe`, real rain-drop temperature excursion (`-20.57°C`).
- `Plant_2_Generation_Data.csv` (5,805,157 bytes) — Plant `4136001`, timestamp format `YYYY-MM-DD HH:MM:SS`, ~4,000 missing inverter-ticks.
- `Plant_2_Weather_Sensor_Data.csv` (301,443 bytes) — Plant `4136001`, timestamp format `YYYY-MM-DD HH:MM:SS`, single sensor `iq8k7ZNt4Mwm3w0`, real rain-drop temperature excursion (`-21.72°C`).

Additional verified dataset quirks to handle explicitly:
- Both real plants have 18 ramp rows with raw `conv_eff > 1.0` — clip `conv_eff` to `[0, 1]`.
- Real Plant 1 historical underperformers for Time Machine jumps: `1BY6WEcLGh8j5v7` and `bvBOhCH3iADSZry`.
- Synthetic fallback generator (`scripts/generate_sample_data.py`) must run only if `data/raw/` is empty.

## Constraints & Architecture Boundaries

- **Local Offline-First Runtime:** Windows PC, Python 3.14.7 virtual environment at `.venv` (`.\.venv\Scripts\python.exe`), Streamlit served on `http://localhost:8501`.
- **No External Dependencies:** No cloud deployment/hosting, no Docker, no auth/login, no external database, no paid API keys.
- **Approved Stack:** `pandas`, `numpy`, `scikit-learn`, `scipy`, `networkx`, `streamlit>=1.37`, `plotly`, `pytest`.
- **Repo Hygiene:** `data/raw/*.csv`, `.venv/`, `__pycache__/`, logs, and generated exports stay in `.gitignore`. Local git commits only — **never `git push`**.
- **Clean Rebuild:** `D:\InfraRakshakNew` is a clean rebuild from scratch; only the 4 Kaggle CSVs were copied from sibling `D:\InfraRakshak\data\raw\`. No `MASTER_BLUEPRINT.md` is present in the repo; user prompt requirements serve as the blueprint source of truth.
- **Strict Temporal Hygiene:** Days 1–10 train / Days 11–34 live chronological replay; deltas and flatlines computed strictly on consecutive 15-minute ticks; zero ground-truth leakage enforced by `tests/test_no_leakage.py`.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Clean rebuild in `D:\InfraRakshakNew` | Avoid carrying over stale artifacts; copy only the 4 real Kaggle CSVs | Confirmed |
| Standard interactive GSD workflow | Confirm each phase plan, local commits, no push, verification gates | Confirmed |
| Open-source local stack (Python + Streamlit + Plotly + NetworkX + scikit-learn) | Offline hackathon reliability and zero external API failures | Confirmed |
| Strict `GroundTruthLog` isolation | Guarantee honest, auditable zero-leakage metrics for judges | Confirmed |

---
*Last updated: 2026-12-19 after project initialization*
