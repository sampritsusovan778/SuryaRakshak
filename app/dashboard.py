r"""InfraRakshak-Solar: Non-Blocking 4-Tab Digital Twin & Predictive Maintenance Control Room.

Launch: .\.venv\Scripts\streamlit.exe run app/dashboard.py --server.port 8501
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.charts import (
    STATUS_COLORS,
    build_alarm_comparison_figure,
    build_causal_dag_figure,
    build_dc_tracking_figure,
    build_rul_band_figure,
    build_what_if_figure,
)
from src.agent_pipeline import (
    HITL_APPROVED,
    HITL_REJECTED,
    approve_trace,
    reject_trace,
    run_four_agent_pipeline,
)
from src.anomaly_engine import HybridAnomalyEngine
from src.config import (
    HEALTH_STATUS_COMM_DROPOUT,
    HEALTH_STATUS_HEALTHY,
    HEALTH_STATUS_SENSOR_FAULT,
    LIVE_START_TICK,
    PLANT_SPECS,
    PRIMARY_PLANT_ID,
    STRESS_PLANT_ID,
    TICKS_PER_DAY,
    TRAIN_TICK_COUNT,
    UNDERPERFORMER_INVERTERS,
)
from src.crew_scheduler import CrewScheduler
from src.data_loader import PlantDataset, load_plant_data
from src.evaluator import BenchmarkReport, run_chronological_benchmark
from src.exporters import (
    benchmark_to_markdown,
    scenarios_to_csv_bytes,
    schedule_to_csv_bytes,
    work_order_to_markdown,
)
from src.fault_injector import (
    FAULT_BREAK_TEMP_SENSOR,
    FAULT_CLOUD_PASS,
    FAULT_INVERTER_OVERHEAT,
    FAULT_LABELS,
    FAULT_PANEL_SOILING,
    FaultInjector,
)
from src.naive_scada import NaiveSCADACounter
from src.replayer import ChronologicalReplayer
from src.rul_forecaster import BootstrapRULForecaster
from src.sensor_guard import SensorIntegrityGuard
from src.twin_state import PlantTwinState
from src.what_if_simulator import ScenarioPinBoard, WhatIfParams, WhatIfSimulator

st.set_page_config(
    page_title="InfraRakshak-Solar Control Room",
    page_icon="☀️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Dark-slate control room styling.
st.markdown(
    """
    <style>
    .stApp { background-color: #0b1120; color: #e2e8f0; }
    .inv-tile {
        border-radius: 10px;
        padding: 10px 8px;
        margin-bottom: 8px;
        text-align: center;
        border: 1px solid rgba(255,255,255,0.12);
        font-family: 'Segoe UI', sans-serif;
    }
    .inv-tile-selected { border: 2px solid #fef08a !important; box-shadow: 0 0 12px rgba(254,240,138,0.45); }
    .inv-id { font-size: 0.72rem; font-weight: 700; color: #f8fafc; letter-spacing: 0.02em; }
    .inv-health { font-size: 1.05rem; font-weight: 800; color: #ffffff; margin: 2px 0; }
    .inv-sub { font-size: 0.65rem; color: #f1f5f9; opacity: 0.92; }
    .badge-box {
        display: inline-block;
        padding: 4px 10px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 700;
        margin-right: 6px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(show_spinner="Loading real Kaggle solar plant telemetry…")
def get_cached_dataset(plant_id: int) -> PlantDataset:
    return load_plant_data(plant_id)


@st.cache_data(show_spinner="Training Days 1–10 baseline Ridge + Ross NOCT + IsolationForest…")
def get_cached_trained_engine(plant_id: int) -> HybridAnomalyEngine:
    ds = get_cached_dataset(plant_id)
    guard = SensorIntegrityGuard()
    train_raw = ds.df[ds.df["tick_idx"] < TRAIN_TICK_COUNT]
    train_clean = guard.evaluate_dataframe(train_raw, reset_state=True)
    return HybridAnomalyEngine().fit(train_clean)


def _fresh_engine_copy(plant_id: int) -> HybridAnomalyEngine:
    import copy

    base = get_cached_trained_engine(plant_id)
    eng = copy.deepcopy(base)
    eng.reset_runtime_state()
    return eng


def _find_midday_live_tick(ds: PlantDataset, target_day: int = 13) -> int:
    live = ds.df[(ds.df["day_idx"] >= target_day) & (~ds.df["is_gen_missing"]) & (~ds.df["is_weather_missing"])]
    stats = live.groupby("tick_idx")["IRRADIATION"].first()
    bright = stats[stats >= 0.55]
    if not bright.empty:
        return int(bright.index[0])
    return int(LIVE_START_TICK + 48)


def _init_plant_runtime(plant_id: int, reset_pins: bool = False) -> None:
    ds = get_cached_dataset(plant_id)
    twin = PlantTwinState(ds.plant_id, ds.inverters)
    replayer = ChronologicalReplayer(ds, twin_state=twin, start_at_live=True)
    guard = SensorIntegrityGuard()
    engine = _fresh_engine_copy(plant_id)
    naive = NaiveSCADACounter()
    injector = FaultInjector()
    rul = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)

    st.session_state["active_plant_id"] = plant_id
    st.session_state["twin"] = twin
    st.session_state["replayer"] = replayer
    st.session_state["guard"] = guard
    st.session_state["engine"] = engine
    st.session_state["naive"] = naive
    st.session_state["injector"] = injector
    st.session_state["rul"] = rul
    st.session_state["is_playing"] = False
    st.session_state["history_rows"] = []
    st.session_state["ir_cloud_alerts"] = 0
    st.session_state["last_scored"] = pd.DataFrame()
    st.session_state["selected_inv"] = ds.inverters[0]
    st.session_state["last_preset_note"] = "Live replay ready at Day 11 (00:00)."
    st.session_state["hitl_trace"] = None
    if "scheduler" not in st.session_state or reset_pins:
        st.session_state["scheduler"] = CrewScheduler(daily_bay_cap=2)
    if "pin_board" not in st.session_state or reset_pins:
        st.session_state["pin_board"] = ScenarioPinBoard(max_pins=3)

    # Process initial current tick cleanly so dashboard starts populated.
    _process_current_tick(record_history=True)


def _process_current_tick(record_history: bool = True) -> pd.DataFrame:
    replayer: ChronologicalReplayer = st.session_state["replayer"]
    injector: FaultInjector = st.session_state["injector"]
    guard: SensorIntegrityGuard = st.session_state["guard"]
    engine: HybridAnomalyEngine = st.session_state["engine"]
    twin: PlantTwinState = st.session_state["twin"]
    naive: NaiveSCADACounter = st.session_state["naive"]
    rul: BootstrapRULForecaster = st.session_state["rul"]

    # Zero-leakage flow: FaultInjector returns ONLY raw telemetry columns.
    raw_tick = replayer.get_current_frame()
    corrupted_raw = injector.apply_to_tick(raw_tick)
    clean_tick = guard.evaluate_tick(corrupted_raw)
    scored_tick = engine.score_tick(clean_tick)
    twin.update_from_tick(corrupted_raw)
    engine.apply_to_twin(twin, scored_tick)
    is_cloud = bool(scored_tick["is_cloud_event"].iloc[0]) if not scored_tick.empty else False
    naive.evaluate_tick(scored_tick, is_cloud_event=is_cloud)
    if is_cloud:
        st.session_state["ir_cloud_alerts"] += int(scored_tick["anomaly_alert"].sum())
    rul.record_tick(twin, scored_tick)

    st.session_state["last_scored"] = scored_tick
    if record_history and not scored_tick.empty:
        hist: list[pd.DataFrame] = st.session_state["history_rows"]
        keep_cols = [
            c
            for c in [
                "DATE_TIME",
                "tick_idx",
                "SOURCE_KEY",
                "DC_POWER_CLEAN",
                "AC_POWER_CLEAN",
                "expected_dc",
                "thermal_residual",
                "conv_eff_clean",
                "peer_ratio_dc_clean",
                "iforest_score",
                "is_cloud_event",
                "sensor_status",
                "sensor_fault_reason",
                "anomaly_alert",
                "root_cause",
                "diagnostic_evidence",
                "rul_frozen",
            ]
            if c in scored_tick.columns
        ]
        hist.append(scored_tick[keep_cols].copy())
        if len(hist) > 120:
            del hist[:-120]
    return scored_tick


def _advance_ticks(n: int) -> None:
    replayer: ChronologicalReplayer = st.session_state["replayer"]
    for _ in range(int(n)):
        if replayer.is_at_end:
            replayer.pause()
            st.session_state["is_playing"] = False
            break
        replayer.step(1)
        _process_current_tick(record_history=True)


def _jump_and_sync(tick_idx: int, warmup_ticks: int = 4) -> None:
    replayer: ChronologicalReplayer = st.session_state["replayer"]
    replayer.pause()
    st.session_state["is_playing"] = False
    st.session_state["guard"].reset()
    st.session_state["engine"].reset_runtime_state()
    st.session_state["naive"].reset()
    st.session_state["rul"].reset()
    st.session_state["history_rows"] = []
    st.session_state["ir_cloud_alerts"] = 0

    start = max(LIVE_START_TICK, int(tick_idx) - warmup_ticks)
    replayer.jump_to_tick(start)
    _process_current_tick(record_history=True)
    while replayer.current_tick < int(tick_idx) and not replayer.is_at_end:
        replayer.step(1)
        _process_current_tick(record_history=True)


def _apply_stage_preset(preset_id: str) -> None:
    plant_id = int(st.session_state["active_plant_id"])
    ds = get_cached_dataset(plant_id)
    injector: FaultInjector = st.session_state["injector"]
    injector.reset()
    target_inv = st.session_state.get("selected_inv", ds.inverters[0])
    st.session_state["hitl_trace"] = None

    if preset_id == "peak_sun":
        ev = ds.time_machine_events.get("live_peak_sun")
        tk = int(ev["tick_idx"]) if ev else _find_midday_live_tick(ds, 14)
        _jump_and_sync(tk, warmup_ticks=6)
        st.session_state["last_preset_note"] = "Preset 1 active: Normal Peak Sun (22 healthy peers)."

    elif preset_id == "cloud_pass":
        base_tk = _find_midday_live_tick(ds, 13)
        injector.schedule_fault(FAULT_CLOUD_PASS, base_tk, 8, irrad_multiplier=0.35, temp_drop_c=4.0)
        _jump_and_sync(base_tk + 5, warmup_ticks=8)
        st.session_state["last_preset_note"] = (
            "Preset 2 active: Fleet-wide Cloud Pass injected — compare 0 InfraRakshak false alarms vs. Naive SCADA!"
        )

    elif preset_id == "panel_soiling":
        base_tk = _find_midday_live_tick(ds, 14)
        injector.schedule_fault(FAULT_PANEL_SOILING, base_tk, 8, inverter_id=target_inv, dc_multiplier=0.60)
        _jump_and_sync(base_tk + 6, warmup_ticks=8)
        st.session_state["last_preset_note"] = (
            f"Preset 3 active: Panel Soiling on {target_inv} → PV_Strings root cause highlighted."
        )

    elif preset_id == "inverter_overheat":
        base_tk = _find_midday_live_tick(ds, 15)
        injector.schedule_fault(
            FAULT_INVERTER_OVERHEAT,
            base_tk,
            8,
            inverter_id=target_inv,
            temp_rise_c=16.0,
            ac_eff_drop=0.09,
        )
        _jump_and_sync(base_tk + 6, warmup_ticks=8)
        st.session_state["last_preset_note"] = (
            f"Preset 4 active: Inverter Overheat on {target_inv} → Inverter_Core fault + RUL risk rising."
        )

    elif preset_id == "break_temp_sensor":
        base_tk = _find_midday_live_tick(ds, 16)
        injector.schedule_fault(
            FAULT_BREAK_TEMP_SENSOR,
            base_tk,
            6,
            inverter_id=target_inv,
            mode="spike",
            spike_value_c=132.0,
        )
        _jump_and_sync(base_tk + 2, warmup_ticks=6)
        st.session_state["last_preset_note"] = (
            f"Preset 5 active: Broken Temp Sensor (132°C) on {target_inv} → SENSOR_FAULT flagged, RUL frozen!"
        )

    elif preset_id == "historical_underperformer":
        if plant_id == PRIMARY_PLANT_ID:
            key = f"underperformer_{UNDERPERFORMER_INVERTERS[0]}"
            ev = ds.time_machine_events.get(key)
            if ev:
                st.session_state["selected_inv"] = UNDERPERFORMER_INVERTERS[0]
                _jump_and_sync(int(ev["tick_idx"]), warmup_ticks=8)
                st.session_state["last_preset_note"] = (
                    f"Preset 6 active: Real Plant 1 dip on {UNDERPERFORMER_INVERTERS[0]} "
                    f"({ev['timestamp']}, AC={ev['ac_power']} W vs peer {ev['peer_ac_median']} W)."
                )
                return
        # Fallback for Plant 2
        ev = next((v for k, v in ds.time_machine_events.items() if k.startswith("underperformer_")), None)
        if ev:
            st.session_state["selected_inv"] = ev["inverter_id"]
            _jump_and_sync(int(ev["tick_idx"]), warmup_ticks=8)
            st.session_state["last_preset_note"] = (
                f"Preset 6 active: Historical dip on {ev['inverter_id']} ({ev['timestamp']})."
            )


def _get_history_df() -> pd.DataFrame:
    rows: list[pd.DataFrame] = st.session_state.get("history_rows", [])
    if not rows:
        return pd.DataFrame()
    return pd.concat(rows, ignore_index=True)


# Bootstrap session state on first load.
if "active_plant_id" not in st.session_state:
    _init_plant_runtime(PRIMARY_PLANT_ID, reset_pins=True)


# ========================== SIDEBAR ==========================
with st.sidebar:
    st.markdown("## ☀️ InfraRakshak-Solar")
    st.caption("CHAKRAVYUH 2.0 · `GITACVPS002` · Digital Twin Control Room")

    plant_choice = st.selectbox(
        "Solar Plant Fleet",
        options=[PRIMARY_PLANT_ID, STRESS_PLANT_ID],
        format_func=lambda pid: PLANT_SPECS[pid].name,
        index=0 if st.session_state["active_plant_id"] == PRIMARY_PLANT_ID else 1,
    )
    if plant_choice != st.session_state["active_plant_id"]:
        _init_plant_runtime(plant_choice, reset_pins=False)
        st.rerun()

    ds = get_cached_dataset(st.session_state["active_plant_id"])
    replayer: ChronologicalReplayer = st.session_state["replayer"]
    twin: PlantTwinState = st.session_state["twin"]
    engine: HybridAnomalyEngine = st.session_state["engine"]
    naive: NaiveSCADACounter = st.session_state["naive"]
    injector: FaultInjector = st.session_state["injector"]
    rul: BootstrapRULForecaster = st.session_state["rul"]

    sel_idx = ds.inverters.index(st.session_state["selected_inv"]) if st.session_state["selected_inv"] in ds.inverters else 0
    selected_inv = st.selectbox("Selected Inverter", options=ds.inverters, index=sel_idx)
    st.session_state["selected_inv"] = selected_inv

    st.divider()
    st.markdown("### 🎬 Stage Demo Presets")
    p_col1, p_col2 = st.columns(2)
    with p_col1:
        if st.button("1. Peak Sun", width="stretch"):
            _apply_stage_preset("peak_sun")
            st.rerun()
        if st.button("3. Soiling", width="stretch"):
            _apply_stage_preset("panel_soiling")
            st.rerun()
        if st.button("5. Break Sensor", width="stretch"):
            _apply_stage_preset("break_temp_sensor")
            st.rerun()
    with p_col2:
        if st.button("2. Cloud Pass", width="stretch"):
            _apply_stage_preset("cloud_pass")
            st.rerun()
        if st.button("4. Overheat", width="stretch"):
            _apply_stage_preset("inverter_overheat")
            st.rerun()
        if st.button("6. Time Machine", width="stretch"):
            _apply_stage_preset("historical_underperformer")
            st.rerun()

    st.divider()
    st.markdown("### ⏱️ Chronological Replay")
    c_play, c_step = st.columns(2)
    with c_play:
        play_label = "⏸ Pause" if st.session_state["is_playing"] else "▶ Play"
        if st.button(play_label, width="stretch"):
            st.session_state["is_playing"] = not st.session_state["is_playing"]
            if st.session_state["is_playing"]:
                replayer.play()
            else:
                replayer.pause()
            st.rerun()
    with c_step:
        if st.button("Step +15m", width="stretch"):
            st.session_state["is_playing"] = False
            replayer.pause()
            _advance_ticks(1)
            st.rerun()

    ff1, ff2, ff3 = st.columns(3)
    if ff1.button("+6h", width="stretch"):
        _advance_ticks(24)
        st.rerun()
    if ff2.button("+1d", width="stretch"):
        _advance_ticks(TICKS_PER_DAY)
        st.rerun()
    if ff3.button("+5d", width="stretch"):
        _advance_ticks(5 * TICKS_PER_DAY)
        st.rerun()

    if st.button("↺ Reset (Day 11 Start)", width="stretch"):
        _init_plant_runtime(st.session_state["active_plant_id"], reset_pins=False)
        st.rerun()

    st.divider()
    st.markdown("### 🕰️ Time Machine")
    for ev_key, ev_info in ds.time_machine_events.items():
        if st.button(ev_info["label"], key=f"tm_{ev_key}", width="stretch"):
            if ev_info.get("inverter_id"):
                st.session_state["selected_inv"] = ev_info["inverter_id"]
            _jump_and_sync(int(ev_info["tick_idx"]), warmup_ticks=6)
            st.session_state["last_preset_note"] = f"Jumped to {ev_info['label']} ({ev_info['timestamp']})."
            st.rerun()

    st.divider()
    st.markdown("### ⚡ Inject Stress Fault (Isolated)")
    inj_type = st.selectbox(
        "Fault Type",
        options=list(FAULT_LABELS.keys()),
        format_func=lambda k: FAULT_LABELS[k],
    )
    inj_dur = st.slider("Duration (15-min ticks)", min_value=3, max_value=16, value=8)
    if st.button("Inject From Current Tick", width="stretch"):
        tk = replayer.current_tick
        kwargs: dict[str, Any] = {} if inj_type == FAULT_CLOUD_PASS else {"inverter_id": selected_inv}
        injector.schedule_fault(inj_type, tk, inj_dur, start_ts=replayer.current_timestamp, **kwargs)
        _advance_ticks(min(3, inj_dur))
        st.session_state["last_preset_note"] = (
            f"Injected `{FAULT_LABELS[inj_type]}` (raw telemetry only — GroundTruthLog isolated)."
        )
        st.rerun()


# Scoped non-blocking auto-playback fragment (runs ONLY when Play is active).
if st.session_state["is_playing"]:
    @st.fragment(run_every=0.8)
    def _live_playback_ticker() -> None:
        rep: ChronologicalReplayer = st.session_state["replayer"]
        if st.session_state["is_playing"] and not rep.is_at_end:
            _advance_ticks(1)
            st.caption(
                f"🟢 Auto-playing · Day {rep.current_day} · {rep.current_timestamp} "
                f"({rep.progress_fraction * 100:.1f}%)"
            )
        else:
            st.session_state["is_playing"] = False
            rep.pause()

    _live_playback_ticker()


# Header bar.
hdr_l, hdr_r = st.columns([3, 1.3])
with hdr_l:
    st.markdown(f"# ☀️ InfraRakshak-Solar — {PLANT_SPECS[ds.plant_id].name}")
    st.caption(st.session_state["last_preset_note"])
with hdr_r:
    st.markdown(
        f"**Day {replayer.current_day} / 34** · `{replayer.current_timestamp}`  \n"
        f"Data: `{ds.metadata['source']}` · Scale: `÷{ds.metadata['dc_scale_factor']:.0f}` · "
        f"Train R²: `{engine.fit_metrics['baseline_r2_train']}`"
    )

# Live KPI strip.
snap_df = twin.get_fleet_snapshot_df()
last_scored: pd.DataFrame = st.session_state.get("last_scored", pd.DataFrame())
active_alerts = int(last_scored["anomaly_alert"].sum()) if not last_scored.empty and "anomaly_alert" in last_scored.columns else 0
sensor_faults = int((last_scored["sensor_status"] == HEALTH_STATUS_SENSOR_FAULT).sum()) if not last_scored.empty and "sensor_status" in last_scored.columns else 0
dropouts = int((last_scored["sensor_status"] == HEALTH_STATUS_COMM_DROPOUT).sum()) if not last_scored.empty and "sensor_status" in last_scored.columns else 0
cloud_now = bool(last_scored["is_cloud_event"].iloc[0]) if not last_scored.empty and "is_cloud_event" in last_scored.columns else False

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Fleet Avg Health", f"{snap_df['health_index'].mean():.1f} / 100")
k2.metric("Active Alerts (Tick)", active_alerts, delta=f"Cum: {engine.cumulative_alerts}", delta_color="inverse")
k3.metric("Naive SCADA Alarms", naive.cumulative_alarms, delta=f"Cloud: {naive.cumulative_cloud_alarms}", delta_color="inverse")
k4.metric("Sensor Faults / Dropouts", f"{sensor_faults} / {dropouts}")
k5.metric("Cloud Suppression", "ACTIVE (0 FA)" if cloud_now else "STANDBY", delta=f"IR Cloud FA: {st.session_state['ir_cloud_alerts']}")

# ========================== 4 TABS ==========================
tab1, tab2, tab3, tab4 = st.tabs(
    [
        "🏭 Fleet Digital Twin",
        "🔬 Diagnostics & RUL",
        "🎛️ What-If, Crew & Agents",
        "📊 Zero-Leakage Evaluator",
    ]
)

# ---------- TAB 1: FLEET DIGITAL TWIN ----------
with tab1:
    st.markdown("### 22-Inverter Fleet Health Grid")
    cols_per_row = 6
    for r_start in range(0, len(ds.inverters), cols_per_row):
        row_cols = st.columns(cols_per_row)
        for offset, inv_id in enumerate(ds.inverters[r_start : r_start + cols_per_row]):
            inv_obj = twin.get_inverter(inv_id)
            color = STATUS_COLORS.get(inv_obj.overall_status, "#64748b")
            sel_cls = "inv-tile-selected" if inv_id == selected_inv else ""
            sub_txt = inv_obj.root_cause if inv_obj.root_cause != "NONE" else inv_obj.overall_status
            with row_cols[offset]:
                st.markdown(
                    f"""
                    <div class="inv-tile {sel_cls}" style="background: linear-gradient(145deg, {color}cc, {color}66);">
                        <div class="inv-id">{inv_id[:10]}</div>
                        <div class="inv-health">{inv_obj.health_index:.1f}</div>
                        <div class="inv-sub">{sub_txt}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    g_col, t_col = st.columns([1.15, 1.0])
    inv_twin = twin.get_inverter(selected_inv)
    with g_col:
        st.plotly_chart(build_causal_dag_figure(inv_twin), width="stretch")
    with t_col:
        hist_df = _get_history_df()
        st.plotly_chart(build_dc_tracking_figure(hist_df, selected_inv), width="stretch")

    with st.expander("View Full 22-Inverter Twin Snapshot Table"):
        st.dataframe(snap_df, width="stretch", hide_index=True)

# ---------- TAB 2: DIAGNOSTICS & RUL ----------
with tab2:
    inv_twin = twin.get_inverter(selected_inv)
    fc = rul.forecast(selected_inv, rul_frozen=inv_twin.rul_frozen)

    d_top1, d_top2, d_top3, d_top4 = st.columns(4)
    d_top1.metric("Selected Inverter", selected_inv)
    d_top2.metric("Health Index", f"{fc.health_index:.1f}", delta=f"{fc.slope_per_day:+.2f}/day")
    d_top3.metric("RUL to H_crit=80", f"{fc.rul_days_point:.1f} d", delta=f"90% CI [{fc.rul_ci_low_90:.1f}–{fc.rul_ci_high_90:.1f}d]")
    d_top4.metric("7-Day Failure Prob", f"{fc.p_fail_7d * 100:.1f}%", delta="FROZEN" if fc.rul_frozen else fc.status_note)

    if fc.rul_frozen:
        st.warning(
            f"🛡️ **Sensor Guard Active (`{inv_twin.overall_status}`):** RUL decay is frozen and imputed safe values are routed downstream so broken sensors cannot corrupt maintenance forecasts."
        )

    c_rul, c_alarm = st.columns([1.3, 1.0])
    with c_rul:
        st.plotly_chart(build_rul_band_figure(fc), width="stretch")
    with c_alarm:
        st.plotly_chart(
            build_alarm_comparison_figure(
                naive.cumulative_alarms,
                naive.cumulative_cloud_alarms,
                engine.cumulative_alerts,
                int(st.session_state["ir_cloud_alerts"]),
            ),
            width="stretch",
        )

    st.markdown("### Subsystem Health Breakdown")
    sub_cols = st.columns(4)
    for col, (sub_name, sub_state) in zip(sub_cols, inv_twin.subsystems.items()):
        with col:
            st.markdown(f"**{sub_name}**")
            st.progress(int(max(0, min(100, round(sub_state.health_score)))))
            st.caption(f"{sub_state.health_score:.1f}% · `{sub_state.status}`")
            if sub_state.evidence and sub_state.evidence != "OK":
                st.caption(f"Evidence: `{sub_state.evidence}`")

    st.markdown("### Recent Scored Telemetry (Sensor Guard + Residuals)")
    hist_df = _get_history_df()
    if not hist_df.empty:
        inv_hist = hist_df[hist_df["SOURCE_KEY"] == selected_inv].sort_values("tick_idx", ascending=False).head(12)
        st.dataframe(inv_hist, width="stretch", hide_index=True)

# ---------- TAB 3: WHAT-IF, CREW & AGENTS ----------
with tab3:
    inv_twin = twin.get_inverter(selected_inv)
    fleet_forecasts = rul.forecast_fleet(twin)
    fc_sel = fleet_forecasts[selected_inv]

    st.markdown("### 14-Day Cloned-State What-If Sandbox")
    s1, s2, s3, s4, s5 = st.columns(5)
    amb_delta = s1.slider("Ambient Temp (+°C)", 0.0, 10.0, 4.0, 0.5)
    soil_mult = s2.slider("Soiling Multiplier (×)", 1.0, 3.0, 1.4, 0.1)
    cool_pct = s3.slider("Cooling Efficiency (%)", 50.0, 100.0, 85.0, 5.0)
    delay_d = s4.slider("Maint. Delay (days)", 0, 14, 2, 1)
    tariff = s5.number_input("Tariff (₹/kWh)", min_value=1.0, max_value=20.0, value=4.0, step=0.5)

    sim_params = WhatIfParams(
        ambient_temp_delta_c=amb_delta,
        soiling_multiplier=soil_mult,
        cooling_efficiency_pct=cool_pct,
        maintenance_delay_days=delay_d,
        tariff_inr_per_kwh=tariff,
        label=f"+{amb_delta:.0f}°C / {soil_mult:.1f}x / {cool_pct:.0f}% cool",
    )
    sim_res = WhatIfSimulator().simulate(twin, selected_inv, rul_forecast=fc_sel, params=sim_params)

    w_l, w_r = st.columns([1.25, 1.0])
    with w_l:
        st.plotly_chart(build_what_if_figure(sim_res), width="stretch")
    with w_r:
        st.success(f"**Recommended:** {sim_res.recommended_strategy}  \n{sim_res.recommended_reason}")
        st.dataframe(sim_res.to_comparison_df(), width="stretch", hide_index=True)
        pin_board: ScenarioPinBoard = st.session_state["pin_board"]
        pb1, pb2 = st.columns(2)
        if pb1.button("📌 Pin Scenario (max 3)", width="stretch"):
            pin_board.pin(sim_res)
            st.rerun()
        if pb2.button("🗑️ Clear Pins", width="stretch"):
            pin_board.clear()
            st.rerun()

    pin_board = st.session_state["pin_board"]
    pinned_df = pin_board.to_comparison_df()
    if not pinned_df.empty:
        st.markdown("#### Pinned Scenarios Side-by-Side (up to 3)")
        st.dataframe(pinned_df, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ Download Pinned Scenarios CSV",
            data=scenarios_to_csv_bytes(pinned_df),
            file_name="infrarakshak_pinned_scenarios.csv",
            mime="text/csv",
        )

    st.divider()
    st.markdown("### Bay-Constrained Crew Maintenance Scheduler (22 Inverters)")
    scheduler: CrewScheduler = st.session_state["scheduler"]
    bay_cap = st.slider("Daily Technician Bay Cap", min_value=1, max_value=4, value=scheduler.daily_bay_cap)
    scheduler.daily_bay_cap = bay_cap
    orders = scheduler.build_schedule(twin, fleet_forecasts, daily_bay_cap=bay_cap)
    sched_df = scheduler.to_dataframe(twin, fleet_forecasts, daily_bay_cap=bay_cap)
    st.dataframe(sched_df, width="stretch", hide_index=True, height=280)
    st.download_button(
        "⬇️ Download Crew Schedule CSV",
        data=schedule_to_csv_bytes(sched_df),
        file_name=f"infrarakshak_crew_schedule_plant{ds.plant_id}.csv",
        mime="text/csv",
    )

    st.divider()
    st.markdown("### 🤖 4-Agent Reasoning Trace & Human-in-the-Loop Sign-Off")
    target_order = next((o for o in orders if o.inverter_id == selected_inv), orders[0] if orders else None)
    trace = st.session_state.get("hitl_trace")
    if trace is None or trace.inverter_id != selected_inv:
        trace = run_four_agent_pipeline(twin, selected_inv, fc_sel, sim_res, work_order=target_order)
        st.session_state["hitl_trace"] = trace

    ag_cols = st.columns(4)
    for col, step in zip(ag_cols, trace.steps):
        with col:
            st.markdown(f"**{step.agent_name}** (`{step.status}`)")
            st.caption(step.role)
            st.write(step.summary)
            if step.evidence:
                with st.expander("Evidence"):
                    for ev in step.evidence:
                        st.markdown(f"- {ev}")

    h1, h2, h3 = st.columns([1.2, 1.2, 1.6])
    op_name = h1.text_input("Operator Name", value="O&M Lead")
    op_notes = h2.text_input("Sign-Off Notes", value="Verified causal trace & bay availability.")
    with h3:
        b_app, b_rej = st.columns(2)
        if b_app.button("✅ Approve Work Order", width="stretch"):
            approve_trace(trace, op_name, op_notes)
            scheduler.approve(selected_inv)
            st.rerun()
        if b_rej.button("⏸ Defer Work Order", width="stretch"):
            reject_trace(trace, op_name, op_notes)
            scheduler.defer(selected_inv)
            st.rerun()

    status_icon = "✅" if trace.hitl_status == HITL_APPROVED else ("⏸" if trace.hitl_status == HITL_REJECTED else "⏳")
    st.info(f"{status_icon} **HITL Status:** `{trace.hitl_status}`" + (f" · Reviewed by **{trace.reviewed_by}** at `{trace.reviewed_at}`" if trace.reviewed_by else ""))
    st.download_button(
        "⬇️ Download Work-Order Report (Markdown)",
        data=work_order_to_markdown(trace, what_if_result=sim_res, schedule_df=sched_df),
        file_name=f"work_order_{selected_inv}.md",
        mime="text/markdown",
    )

# ---------- TAB 4: ZERO-LEAKAGE EVALUATOR ----------
with tab4:
    st.markdown("### Zero-Leakage Chronological Benchmark Scoreboard")
    st.caption(
        "Fits strictly on Days 1–10 (`tick_idx < 960`), injects stress tests with ONLY raw telemetry "
        "exposed to detectors, and opens `GroundTruthLog` exclusively AFTER inference completes."
    )
    if st.button("🚀 Run Full Chronological Benchmark (Plant 1 + Plant 2 Smoke Check)", type="primary"):
        with st.spinner("Running blind chronological benchmark across Plant 1 & Plant 2…"):
            p1 = get_cached_dataset(PRIMARY_PLANT_ID)
            p2 = get_cached_dataset(STRESS_PLANT_ID)
            st.session_state["benchmark_report"] = run_chronological_benchmark(p1, p2)

    report: BenchmarkReport | None = st.session_state.get("benchmark_report")
    if report is not None:
        m1, m2, m3, m4, m5, m6 = st.columns(6)
        m1.metric("F1 Score", f"{report.f1:.2f}", delta=f"P={report.precision:.2f} / R={report.recall:.2f}")
        m2.metric("Cloud FA Rate", f"{report.cloud_fa_rate:.2f}", delta=f"Naive: {report.naive_scada_cloud_alarms}")
        m3.metric("Rain-Drop Spikes", f"{report.rain_drop_false_spikes_p1} / {report.rain_drop_false_spikes_p2}", delta="P1 / P2")
        m4.metric("Root-Cause Acc.", f"{report.root_cause_accuracy * 100:.0f}%")
        m5.metric("RUL MAE", f"{report.rul_mae_days:.2f} d", delta=f"Lead: {report.lead_time_days:.2f} d")
        m6.metric("Plant 2 Smoke", "PASS" if report.plant2_smoke_check.get("passed") else "FAIL")

        flat_rows = [{"Metric": k, "Value": str(v)} for k, v in report.to_flat_dict().items()]
        st.dataframe(pd.DataFrame(flat_rows), width="stretch", hide_index=True)

        if report.event_summary:
            st.markdown("#### Per-Event Stress Results")
            st.dataframe(pd.DataFrame(report.event_summary), width="stretch", hide_index=True)

        st.download_button(
            "⬇️ Download Benchmark Report (Markdown)",
            data=benchmark_to_markdown(report),
            file_name="infrarakshak_benchmark_report.md",
            mime="text/markdown",
        )
    else:
        st.info("Click **Run Full Chronological Benchmark** above to execute the live blind evaluation.")

    st.divider()
    with st.expander("🔍 Audit-Only GroundTruthLog (Never Exposed to ML / Detectors)"):
        st.dataframe(injector.ground_truth_log.to_dataframe(), width="stretch", hide_index=True)
