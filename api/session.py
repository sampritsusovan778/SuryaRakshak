"""Thread-safe EngineSession wrapping the untouched src/ Digital Twin engine."""

from __future__ import annotations

import copy
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any

from api.serializers import to_json_safe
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
from src.what_if_simulator import (
    ScenarioPinBoard,
    WhatIfParams,
    WhatIfScenarioResult,
    WhatIfSimulator,
)

# Fixed clean horizontal layout coordinates for React Flow (@xyflow/react).
_CAUSAL_NODE_POSITIONS: dict[str, dict[str, float]] = {
    "Weather_Irradiance": {"x": 20, "y": 40},
    "Weather_AmbientTemp": {"x": 20, "y": 230},
    "Sensor_Layer": {"x": 220, "y": 310},
    "PV_Strings": {"x": 240, "y": 60},
    "Cooling_Thermal": {"x": 450, "y": 230},
    "DC_Bus_MPPT": {"x": 460, "y": 60},
    "Inverter_Core": {"x": 680, "y": 130},
    "Grid_AC_Output": {"x": 900, "y": 130},
}


class EngineSession:
    """Thread-safe stateful orchestrator for FastAPI & WebSocket playback."""

    def __init__(self, default_plant_id: int = PRIMARY_PLANT_ID) -> None:
        self._lock = threading.RLock()
        self._datasets: dict[int, PlantDataset] = {}
        self._base_engines: dict[int, HybridAnomalyEngine] = {}

        self.active_plant_id: int = default_plant_id
        self.playing: bool = False
        self.speed_ms: int = 800
        self.last_sync_latency_ms: float = 0.0
        self.ir_cloud_alerts: int = 0
        self.selected_inverter_id: str = ""
        self.last_stage_cue: str = "System online at Day 11 (00:00). Ready for replay or preset injection."

        self.dataset: PlantDataset | None = None
        self.twin_state: PlantTwinState | None = None
        self.replayer: ChronologicalReplayer | None = None
        self.guard: SensorIntegrityGuard = SensorIntegrityGuard()
        self.engine: HybridAnomalyEngine | None = None
        self.naive: NaiveSCADACounter = NaiveSCADACounter()
        self.injector: FaultInjector = FaultInjector()
        self.rul: BootstrapRULForecaster = BootstrapRULForecaster(
            h_crit=80.0, n_bootstrap=200, random_state=42
        )
        self.simulator: WhatIfSimulator = WhatIfSimulator()
        self.scheduler: CrewScheduler = CrewScheduler(daily_bay_cap=2)
        self.pin_board: ScenarioPinBoard = ScenarioPinBoard(max_pins=3)
        self._pin_ids: list[str] = []

        self._history_ticks: deque[Any] = deque(maxlen=96)
        self._health_sparklines: dict[str, deque[float]] = {}
        self._alert_feed: deque[dict[str, Any]] = deque(maxlen=40)
        self._last_scored_df: Any = None
        self.hitl_log: list[dict[str, Any]] = []
        self.latest_benchmark: BenchmarkReport | None = None
        self._latest_what_if: dict[str, WhatIfScenarioResult] = {}

        self.ensure_initialized(default_plant_id)

    def _get_or_load_plant(self, plant_id: int) -> tuple[PlantDataset, HybridAnomalyEngine]:
        if plant_id not in PLANT_SPECS:
            raise ValueError(f"Unsupported plant_id={plant_id}. Expected {list(PLANT_SPECS)}.")
        if plant_id not in self._datasets:
            ds = load_plant_data(plant_id)
            self._datasets[plant_id] = ds
        if plant_id not in self._base_engines:
            ds = self._datasets[plant_id]
            train_raw = ds.df[ds.df["tick_idx"] < TRAIN_TICK_COUNT]
            g = SensorIntegrityGuard()
            train_clean = g.evaluate_dataframe(train_raw, reset_state=True)
            self._base_engines[plant_id] = HybridAnomalyEngine().fit(train_clean)
        return self._datasets[plant_id], self._base_engines[plant_id]

    def ensure_initialized(self, plant_id: int | None = None) -> None:
        with self._lock:
            pid = self.active_plant_id if plant_id is None else int(plant_id)
            ds, base_eng = self._get_or_load_plant(pid)
            self.active_plant_id = pid
            self.dataset = ds
            self.twin_state = PlantTwinState(ds.plant_id, ds.inverters)
            self.replayer = ChronologicalReplayer(ds, twin_state=self.twin_state, start_at_live=True)
            self.guard = SensorIntegrityGuard()
            self.engine = copy.deepcopy(base_eng)
            self.engine.reset_runtime_state()
            self.naive = NaiveSCADACounter()
            self.injector = FaultInjector()
            self.rul = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)
            self.playing = False
            self.ir_cloud_alerts = 0
            self.selected_inverter_id = ds.inverters[0]
            self.last_stage_cue = f"{PLANT_SPECS[pid].name} initialized at Day 11 (00:00)."
            self._history_ticks.clear()
            self._health_sparklines = {inv_id: deque(maxlen=20) for inv_id in ds.inverters}
            self._alert_feed.clear()
            self._latest_what_if.clear()
            self._process_current_tick()

    def _find_midday_live_tick(self, target_day: int = 13) -> int:
        assert self.dataset is not None
        live = self.dataset.df[
            (self.dataset.df["day_idx"] >= target_day)
            & (~self.dataset.df["is_gen_missing"])
            & (~self.dataset.df["is_weather_missing"])
        ]
        stats = live.groupby("tick_idx")["IRRADIATION"].first()
        bright = stats[stats >= 0.55]
        if not bright.empty:
            return int(bright.index[0])
        return int(LIVE_START_TICK + 48)

    def _process_current_tick(self) -> None:
        assert (
            self.replayer is not None
            and self.twin_state is not None
            and self.engine is not None
        )
        t0 = time.perf_counter()
        raw_tick = self.replayer.get_current_frame()
        # Strict zero-leakage: FaultInjector returns ONLY raw telemetry columns.
        corrupted_raw = self.injector.apply_to_tick(raw_tick)
        clean_tick = self.guard.evaluate_tick(corrupted_raw)
        scored_tick = self.engine.score_tick(clean_tick)
        self.twin_state.update_from_tick(corrupted_raw)
        self.engine.apply_to_twin(self.twin_state, scored_tick)
        is_cloud = bool(scored_tick["is_cloud_event"].iloc[0]) if not scored_tick.empty else False
        self.naive.evaluate_tick(scored_tick, is_cloud_event=is_cloud)
        if is_cloud and not scored_tick.empty:
            self.ir_cloud_alerts += int(scored_tick["anomaly_alert"].sum())
        self.rul.record_tick(self.twin_state, scored_tick)
        self.last_sync_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        self._last_scored_df = scored_tick
        if not scored_tick.empty:
            keep = [
                c
                for c in [
                    "DATE_TIME",
                    "tick_idx",
                    "SOURCE_KEY",
                    "DC_POWER_CLEAN",
                    "AC_POWER_CLEAN",
                    "expected_dc",
                    "expected_temp_noct",
                    "thermal_residual",
                    "conv_eff_clean",
                    "peer_ratio_dc_clean",
                    "peer_ratio_ac_clean",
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
            self._history_ticks.append(scored_tick[keep].copy())
            ts_str = str(self.replayer.current_timestamp)
            for row in scored_tick.itertuples(index=False):
                inv_id = str(row.SOURCE_KEY)
                inv_obj = self.twin_state.inverters.get(inv_id)
                if inv_obj is not None and inv_id in self._health_sparklines:
                    self._health_sparklines[inv_id].append(round(inv_obj.health_index, 2))
                if bool(row.anomaly_alert):
                    self._alert_feed.appendleft(
                        {
                            "timestamp": ts_str,
                            "tick_idx": int(row.tick_idx),
                            "inverter_id": inv_id,
                            "severity": "CRITICAL" if (inv_obj and inv_obj.health_index < 80) else "WARNING",
                            "kind": "EQUIPMENT_ALERT",
                            "root_cause": str(row.root_cause),
                            "evidence": str(row.diagnostic_evidence),
                        }
                    )
                elif str(row.sensor_status) == HEALTH_STATUS_SENSOR_FAULT:
                    self._alert_feed.appendleft(
                        {
                            "timestamp": ts_str,
                            "tick_idx": int(row.tick_idx),
                            "inverter_id": inv_id,
                            "severity": "SENSOR_FAULT",
                            "kind": "SENSOR_GUARD",
                            "root_cause": str(row.sensor_fault_reason),
                            "evidence": "RUL frozen; safe imputed telemetry active.",
                        }
                    )

    def _jump_and_sync(self, tick_idx: int, warmup_ticks: int = 6) -> None:
        assert self.replayer is not None and self.engine is not None and self.twin_state is not None
        self.playing = False
        self.replayer.pause()
        self.guard.reset()
        self.engine.reset_runtime_state()
        self.naive.reset()
        self.rul.reset()
        self.twin_state.reset()
        self._history_ticks.clear()
        self._health_sparklines = {inv_id: deque(maxlen=20) for inv_id in self.twin_state.inverter_ids}
        self._alert_feed.clear()
        self.ir_cloud_alerts = 0

        start = max(LIVE_START_TICK, int(tick_idx) - warmup_ticks)
        self.replayer.jump_to_tick(start)
        self._process_current_tick()
        while self.replayer.current_tick < int(tick_idx) and not self.replayer.is_at_end:
            self.replayer.step(1)
            self._process_current_tick()

    def get_health(self) -> dict[str, Any]:
        with self._lock:
            assert self.dataset is not None and self.replayer is not None
            src_mode = (
                "real_csv"
                if self.dataset.metadata.get("source") == "real_kaggle_csv"
                else "fallback"
            )
            return to_json_safe(
                {
                    "status": "ok",
                    "engine_ready": True,
                    "active_plant_id": self.active_plant_id,
                    "active_plant_name": PLANT_SPECS[self.active_plant_id].name,
                    "dataset_mode": src_mode,
                    "dc_scale_factor": self.dataset.metadata.get("dc_scale_factor", 1.0),
                    "current_tick": self.replayer.current_tick,
                    "current_day": self.replayer.current_day,
                    "playing": self.playing,
                }
            )

    def list_plants(self) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            for pid, spec in PLANT_SPECS.items():
                loaded = pid in self._datasets
                meta = self._datasets[pid].metadata if loaded else {}
                items.append(
                    {
                        "plant_id": pid,
                        "name": spec.name,
                        "role": spec.role,
                        "loaded": loaded,
                        "active": pid == self.active_plant_id,
                        "n_inverters": meta.get("n_inverters", 22),
                        "dc_scale_factor": meta.get("dc_scale_factor", 10.0 if pid == PRIMARY_PLANT_ID else 1.0),
                        "missing_inverter_ticks": meta.get("missing_inverter_ticks"),
                    }
                )
            return to_json_safe(items)

    def select_plant(self, plant_id: int) -> dict[str, Any]:
        with self._lock:
            self.ensure_initialized(plant_id)
            return self.get_state()

    def replay_play(self) -> dict[str, Any]:
        with self._lock:
            assert self.replayer is not None
            self.playing = True
            self.replayer.play()
            return self.get_state()

    def replay_pause(self) -> dict[str, Any]:
        with self._lock:
            assert self.replayer is not None
            self.playing = False
            self.replayer.pause()
            return self.get_state()

    def replay_step(self, n: int = 1) -> dict[str, Any]:
        with self._lock:
            assert self.replayer is not None
            for _ in range(max(1, int(n))):
                if self.replayer.is_at_end:
                    self.playing = False
                    self.replayer.pause()
                    break
                self.replayer.step(1)
                self._process_current_tick()
            return self.get_state()

    def replay_ff(self, ticks: int) -> dict[str, Any]:
        with self._lock:
            allowed = max(1, min(int(ticks), 5 * TICKS_PER_DAY))
            return self.replay_step(allowed)

    def replay_reset(self) -> dict[str, Any]:
        with self._lock:
            self.ensure_initialized(self.active_plant_id)
            return self.get_state()

    def replay_jump(self, event_id: str) -> dict[str, Any]:
        with self._lock:
            assert self.dataset is not None
            events = self.dataset.time_machine_events
            matched = events.get(event_id)
            if matched is None:
                # Allow short inverter-id alias e.g. "1BY6WEcLGh8j5v7"
                matched = events.get(f"underperformer_{event_id}")
            if matched is None:
                raise KeyError(
                    f"Unknown event_id='{event_id}'. Available: {list(events.keys())}"
                )
            if matched.get("inverter_id"):
                self.selected_inverter_id = str(matched["inverter_id"])
            self._jump_and_sync(int(matched["tick_idx"]), warmup_ticks=8)
            self.last_stage_cue = (
                f"Time Machine jumped to {matched['label']} ({matched['timestamp']})."
            )
            return self.get_state()

    def schedule_fault(
        self,
        fault_type: str,
        target_inverter: str | None = None,
        duration_ticks: int = 8,
        mode: str = "spike",
        spike_value_c: float = 132.0,
    ) -> dict[str, Any]:
        """Inject fault into raw telemetry stream; NEVER returns GroundTruthLog internals."""
        with self._lock:
            assert self.replayer is not None and self.dataset is not None
            inv_id = None if fault_type == FAULT_CLOUD_PASS else (
                target_inverter or self.selected_inverter_id or self.dataset.inverters[0]
            )
            kwargs: dict[str, Any] = {}
            if fault_type == FAULT_BREAK_TEMP_SENSOR:
                if mode == "flatline":
                    kwargs["mode"] = "flatline"
                else:
                    kwargs["mode"] = "spike"
                    kwargs["spike_value_c"] = float(spike_value_c)
            ev = self.injector.schedule_fault(
                fault_type=fault_type,
                start_tick=self.replayer.current_tick,
                duration_ticks=max(1, min(int(duration_ticks), 32)),
                inverter_id=inv_id,
                start_ts=self.replayer.current_timestamp,
                **kwargs,
            )
            # Advance 3 ticks for equipment faults or 1 tick for instant sensor faults so UI reflects immediately.
            if fault_type == FAULT_BREAK_TEMP_SENSOR and mode == "flatline":
                self.replay_step(4)
            elif fault_type == FAULT_BREAK_TEMP_SENSOR:
                self._process_current_tick()
            else:
                self.replay_step(min(3, max(1, int(duration_ticks))))
            self.last_stage_cue = (
                f"Injected {FAULT_LABELS.get(fault_type, fault_type)} on "
                f"{inv_id or 'ALL_FLEET'} (raw telemetry only — truth isolated)."
            )
            # Strict minimal acknowledgement ONLY.
            return to_json_safe(
                {
                    "status": "scheduled",
                    "scheduled_for": f"tick {ev.start_tick}..{ev.end_tick}",
                    "fault_type": fault_type,
                    "target_inverter": inv_id or "ALL_FLEET",
                }
            )

    def apply_preset(self, preset_id: int) -> dict[str, Any]:
        with self._lock:
            assert self.dataset is not None
            self.injector.reset()
            target_inv = self.selected_inverter_id or self.dataset.inverters[0]

            if preset_id == 1:
                ev = self.dataset.time_machine_events.get("live_peak_sun")
                tk = int(ev["tick_idx"]) if ev else self._find_midday_live_tick(14)
                self._jump_and_sync(tk, warmup_ticks=6)
                cue = "Preset 1 — Normal Peak Sun: 22 inverters aligned with Ridge baseline."
                tab = "fleet"

            elif preset_id == 2:
                base_tk = self._find_midday_live_tick(13)
                self.injector.schedule_fault(
                    FAULT_CLOUD_PASS, base_tk, 8, irrad_multiplier=0.35, temp_drop_c=4.0
                )
                self._jump_and_sync(base_tk + 5, warmup_ticks=8)
                cue = "Preset 2 — Cloud Pass: Fleet-wide dip suppressed (0 InfraRakshak FA vs. Naive SCADA spike)."
                tab = "fleet"

            elif preset_id == 3:
                base_tk = self._find_midday_live_tick(14)
                self.injector.schedule_fault(
                    FAULT_PANEL_SOILING, base_tk, 8, inverter_id=target_inv, dc_multiplier=0.60
                )
                self._jump_and_sync(base_tk + 6, warmup_ticks=8)
                cue = f"Preset 3 — Panel Soiling on {target_inv}: PV_Strings root cause highlighted on causal DAG."
                tab = "fleet"

            elif preset_id == 4:
                base_tk = self._find_midday_live_tick(15)
                self.injector.schedule_fault(
                    FAULT_INVERTER_OVERHEAT,
                    base_tk,
                    8,
                    inverter_id=target_inv,
                    temp_rise_c=16.0,
                    ac_eff_drop=0.09,
                )
                self._jump_and_sync(base_tk + 6, warmup_ticks=8)
                cue = f"Preset 4 — Inverter Overheat on {target_inv}: Inverter_Core fault + RUL confidence band shifting."
                tab = "diagnostics"

            elif preset_id == 5:
                base_tk = self._find_midday_live_tick(16)
                self.injector.schedule_fault(
                    FAULT_BREAK_TEMP_SENSOR,
                    base_tk,
                    6,
                    inverter_id=target_inv,
                    mode="spike",
                    spike_value_c=132.0,
                )
                self._jump_and_sync(base_tk + 2, warmup_ticks=6)
                cue = f"Preset 5 — Broken Temp Sensor (132°C) on {target_inv}: Sensor Guard active, RUL FROZEN."
                tab = "diagnostics"

            elif preset_id == 6:
                if self.active_plant_id == PRIMARY_PLANT_ID:
                    key = f"underperformer_{UNDERPERFORMER_INVERTERS[0]}"
                    ev = self.dataset.time_machine_events.get(key)
                    if ev:
                        target_inv = UNDERPERFORMER_INVERTERS[0]
                        self.selected_inverter_id = target_inv
                        self._jump_and_sync(int(ev["tick_idx"]), warmup_ticks=8)
                        cue = (
                            f"Preset 6 — Historical Time Machine: Real Plant 1 outage on {target_inv} "
                            f"({ev['timestamp']}, AC={ev['ac_power']} W vs peer {ev['peer_ac_median']} W)."
                        )
                        tab = "fleet"
                        self.last_stage_cue = cue
                        return to_json_safe(
                            {
                                "preset_id": preset_id,
                                "stage_cue": cue,
                                "recommended_tab": tab,
                                "target_inverter": target_inv,
                                "state": self.get_state(),
                            }
                        )
                ev = next(
                    (v for k, v in self.dataset.time_machine_events.items() if k.startswith("underperformer_")),
                    None,
                )
                if ev:
                    target_inv = str(ev["inverter_id"])
                    self.selected_inverter_id = target_inv
                    self._jump_and_sync(int(ev["tick_idx"]), warmup_ticks=8)
                    cue = f"Preset 6 — Historical Dip on {target_inv} ({ev['timestamp']})."
                else:
                    cue = "Preset 6 — Historical event unavailable for current fleet."
                tab = "fleet"

            else:
                raise ValueError("preset_id must be between 1 and 6.")

            self.last_stage_cue = cue
            return to_json_safe(
                {
                    "preset_id": preset_id,
                    "stage_cue": cue,
                    "recommended_tab": tab,
                    "target_inverter": target_inv,
                    "state": self.get_state(),
                }
            )

    def get_state(self) -> dict[str, Any]:
        """Return live telemetry snapshot WITHOUT any GroundTruthLog exposure."""
        with self._lock:
            assert (
                self.dataset is not None
                and self.replayer is not None
                and self.twin_state is not None
                and self.engine is not None
            )
            last_df = self._last_scored_df
            scored_by_inv: dict[str, dict[str, Any]] = {}
            if last_df is not None and not last_df.empty:
                for rec in last_df.to_dict(orient="records"):
                    scored_by_inv[str(rec["SOURCE_KEY"])] = rec

            is_cloud = (
                bool(last_df["is_cloud_event"].iloc[0])
                if last_df is not None and not last_df.empty and "is_cloud_event" in last_df.columns
                else False
            )
            active_alerts = (
                int(last_df["anomaly_alert"].sum())
                if last_df is not None and not last_df.empty and "anomaly_alert" in last_df.columns
                else 0
            )
            sensor_faults = (
                int((last_df["sensor_status"] == HEALTH_STATUS_SENSOR_FAULT).sum())
                if last_df is not None and not last_df.empty and "sensor_status" in last_df.columns
                else 0
            )
            comm_dropouts = (
                int((last_df["sensor_status"] == HEALTH_STATUS_COMM_DROPOUT).sum())
                if last_df is not None and not last_df.empty and "sensor_status" in last_df.columns
                else 0
            )

            fleet: list[dict[str, Any]] = []
            health_vals: list[float] = []
            for inv_id in self.twin_state.inverter_ids:
                inv = self.twin_state.inverters[inv_id]
                sc = scored_by_inv.get(inv_id, {})
                health_vals.append(inv.health_index)
                fleet.append(
                    {
                        "inverter_id": inv_id,
                        "health_index": round(inv.health_index, 2),
                        "overall_status": inv.overall_status,
                        "root_cause": inv.root_cause,
                        "rul_frozen": inv.rul_frozen,
                        "sensor_status": sc.get("sensor_status", "OK"),
                        "sensor_fault_reason": sc.get("sensor_fault_reason", ""),
                        "dc_actual": sc.get("DC_POWER_CLEAN"),
                        "dc_expected": sc.get("expected_dc"),
                        "ac_actual": sc.get("AC_POWER_CLEAN"),
                        "peer_ratio": sc.get("peer_ratio_ac_clean"),
                        "conv_eff": sc.get("conv_eff_clean"),
                        "temp_residual": sc.get("thermal_residual"),
                        "inv_temp": sc.get("INVERTER_MODULE_TEMP_CLEAN"),
                        "iforest_score": sc.get("iforest_score"),
                        "anomaly_alert": bool(sc.get("anomaly_alert", False)),
                        "sparkline": list(self._health_sparklines.get(inv_id, [])),
                    }
                )

            avg_health = round(sum(health_vals) / max(len(health_vals), 1), 2)
            cloud_prevented = max(0, self.naive.cumulative_cloud_alarms - self.ir_cloud_alerts)

            return to_json_safe(
                {
                    "plant_id": self.active_plant_id,
                    "plant_name": PLANT_SPECS[self.active_plant_id].name,
                    "dc_scale_factor": self.dataset.metadata.get("dc_scale_factor", 1.0),
                    "dataset_mode": (
                        "real_csv"
                        if self.dataset.metadata.get("source") == "real_kaggle_csv"
                        else "fallback"
                    ),
                    "tick_idx": self.replayer.current_tick,
                    "day_idx": self.replayer.current_day,
                    "total_days": 34,
                    "timestamp": self.replayer.current_timestamp,
                    "progress_fraction": round(self.replayer.progress_fraction, 4),
                    "playing": self.playing,
                    "speed_ms": self.speed_ms,
                    "is_cloud_event": is_cloud,
                    "stage_cue": self.last_stage_cue,
                    "selected_inverter": self.selected_inverter_id,
                    "train_r2": self.engine.fit_metrics.get("baseline_r2_train"),
                    "train_rmse": self.engine.fit_metrics.get("baseline_rmse_train"),
                    "time_machine_events": [
                        {
                            "event_id": k,
                            "label": v["label"],
                            "inverter_id": v.get("inverter_id"),
                            "timestamp": v.get("timestamp"),
                            "day_idx": v.get("day_idx"),
                        }
                        for k, v in self.dataset.time_machine_events.items()
                    ],
                    "kpis": {
                        "fleet_avg_health": avg_health,
                        "active_alerts": active_alerts,
                        "cumulative_alerts": self.engine.cumulative_alerts,
                        "naive_scada_alarms": self.naive.cumulative_alarms,
                        "naive_scada_cloud_alarms": self.naive.cumulative_cloud_alarms,
                        "ir_cloud_alerts": self.ir_cloud_alerts,
                        "cloud_false_alarms_prevented": cloud_prevented,
                        "sensor_faults": sensor_faults,
                        "comm_dropouts": comm_dropouts,
                        "twin_sync_latency_ms": self.last_sync_latency_ms,
                    },
                    "fleet": fleet,
                    "alert_feed": list(self._alert_feed),
                }
            )

    def get_inverter_diagnostics(self, inverter_id: str) -> dict[str, Any]:
        """Return subsystem scores, causal DAG JSON, telemetry time series & RUL forecast."""
        with self._lock:
            assert self.twin_state is not None and self.engine is not None
            inv = self.twin_state.get_inverter(inverter_id)
            self.selected_inverter_id = inverter_id
            fc = self.rul.forecast(inverter_id, rul_frozen=inv.rul_frozen)

            # Build React Flow ready causal graph (nodes + animated propagating edges).
            nodes: list[dict[str, Any]] = []
            edges: list[dict[str, Any]] = []
            last_row: dict[str, Any] = {}
            if self._last_scored_df is not None and not self._last_scored_df.empty:
                m = self._last_scored_df[self._last_scored_df["SOURCE_KEY"] == inverter_id]
                if not m.empty:
                    last_row = m.iloc[0].to_dict()

            sensor_status = str(last_row.get("sensor_status", "OK"))
            sensor_reason = str(last_row.get("sensor_fault_reason", ""))

            for node_id, attrs in inv.causal_graph.nodes(data=True):
                pos = _CAUSAL_NODE_POSITIONS.get(node_id, {"x": 100, "y": 100})
                metric_txt = str(attrs.get("evidence", ""))
                if node_id == "PV_Strings" and last_row.get("DC_POWER_CLEAN") is not None:
                    metric_txt = f"{float(last_row['DC_POWER_CLEAN']):.0f} W DC"
                elif node_id == "Inverter_Core" and last_row.get("conv_eff_clean") is not None:
                    metric_txt = f"η {float(last_row['conv_eff_clean']) * 100:.1f}%"
                elif node_id == "Cooling_Thermal" and last_row.get("thermal_residual") is not None:
                    metric_txt = f"ΔT {float(last_row['thermal_residual']):+.1f}°C"
                elif node_id == "Grid_AC_Output" and last_row.get("AC_POWER_CLEAN") is not None:
                    metric_txt = f"{float(last_row['AC_POWER_CLEAN']):.0f} W AC"

                nodes.append(
                    {
                        "id": node_id,
                        "position": pos,
                        "data": {
                            "label": attrs.get("label", node_id),
                            "kind": attrs.get("kind", "subsystem"),
                            "status": attrs.get("status", HEALTH_STATUS_HEALTHY),
                            "health_score": attrs.get("health_score", 100.0),
                            "metric": metric_txt,
                            "evidence": attrs.get("evidence", ""),
                            "is_root_cause": node_id == inv.root_cause,
                        },
                    }
                )

            # Virtual Sensor Guard node wired cleanly to Inverter_Core for visual clarity.
            nodes.append(
                {
                    "id": "Sensor_Layer",
                    "position": _CAUSAL_NODE_POSITIONS["Sensor_Layer"],
                    "data": {
                        "label": "Sensor Guard",
                        "kind": "guard",
                        "status": sensor_status if sensor_status != "OK" else HEALTH_STATUS_HEALTHY,
                        "health_score": 100.0 if sensor_status == "OK" else 20.0,
                        "metric": "RUL FROZEN" if inv.rul_frozen else "GUARD OK",
                        "evidence": sensor_reason or "Nominal physical checks passed",
                        "is_root_cause": False,
                    },
                }
            )

            for u, v, data in inv.causal_graph.edges(data=True):
                propagating = inv.root_cause != "NONE" and (
                    u == inv.root_cause or v == inv.root_cause
                )
                edges.append(
                    {
                        "id": f"{u}->{v}",
                        "source": u,
                        "target": v,
                        "mechanism": data.get("mechanism", ""),
                        "propagating": propagating,
                        "fault_kind": "sensor" if sensor_status == HEALTH_STATUS_SENSOR_FAULT else "equipment",
                    }
                )
            edges.append(
                {
                    "id": "Sensor_Layer->Inverter_Core",
                    "source": "Sensor_Layer",
                    "target": "Inverter_Core",
                    "mechanism": "integrity_gate",
                    "propagating": sensor_status != "OK",
                    "fault_kind": "sensor",
                }
            )

            # Rolling telemetry time series for ECharts.
            timeseries: list[dict[str, Any]] = []
            for frame in self._history_ticks:
                sub = frame[frame["SOURCE_KEY"] == inverter_id]
                if not sub.empty:
                    rec = sub.iloc[0].to_dict()
                    timeseries.append(
                        {
                            "timestamp": rec.get("DATE_TIME"),
                            "tick_idx": rec.get("tick_idx"),
                            "dc_actual": rec.get("DC_POWER_CLEAN"),
                            "dc_expected": rec.get("expected_dc"),
                            "ac_actual": rec.get("AC_POWER_CLEAN"),
                            "thermal_residual": rec.get("thermal_residual"),
                            "conv_eff": rec.get("conv_eff_clean"),
                            "peer_ratio": rec.get("peer_ratio_ac_clean"),
                            "iforest_score": rec.get("iforest_score"),
                            "is_cloud_event": bool(rec.get("is_cloud_event", False)),
                            "sensor_status": rec.get("sensor_status", "OK"),
                            "anomaly_alert": bool(rec.get("anomaly_alert", False)),
                            "root_cause": rec.get("root_cause", "NONE"),
                        }
                    )

            subsystems = [
                {
                    "name": s.name,
                    "health_score": round(s.health_score, 2),
                    "status": s.status,
                    "anomaly_score": round(s.anomaly_score, 4),
                    "evidence": s.evidence,
                }
                for s in inv.subsystems.values()
            ]

            return to_json_safe(
                {
                    "inverter_id": inverter_id,
                    "overall_status": inv.overall_status,
                    "health_index": round(inv.health_index, 2),
                    "root_cause": inv.root_cause,
                    "sensor_guard": {
                        "sensor_status": sensor_status,
                        "sensor_fault_reason": sensor_reason,
                        "rul_frozen": inv.rul_frozen,
                        "active_flags": [sensor_reason] if sensor_reason else [],
                    },
                    "subsystems": subsystems,
                    "causal_graph": {"nodes": nodes, "edges": edges},
                    "timeseries": timeseries,
                    "rul": {
                        "health_index": fc.health_index,
                        "slope_per_day": fc.slope_per_day,
                        "rul_median_days": fc.rul_days_point,
                        "rul_p5_days": fc.rul_ci_low_90,
                        "rul_p95_days": fc.rul_ci_high_90,
                        "p_fail_7d": fc.p_fail_7d,
                        "rul_frozen": fc.rul_frozen,
                        "h_crit": fc.h_crit,
                        "status_note": fc.status_note,
                        "n_samples": fc.n_samples,
                        "trajectory_days": fc.trajectory_days,
                        "trajectory_median": fc.trajectory_median,
                        "trajectory_p5": fc.trajectory_p5,
                        "trajectory_p95": fc.trajectory_p95,
                    },
                    "alarm_comparison": {
                        "naive_total": self.naive.cumulative_alarms,
                        "naive_cloud": self.naive.cumulative_cloud_alarms,
                        "infrarakshak_total": self.engine.cumulative_alerts,
                        "infrarakshak_cloud": self.ir_cloud_alerts,
                    },
                }
            )

    def run_what_if(
        self,
        inverter_id: str,
        ambient_temp_delta_c: float = 0.0,
        soiling_rate_multiplier: float = 1.0,
        cooling_efficiency_pct: float = 100.0,
        maintenance_delay_days: int = 0,
        tariff_inr_per_kwh: float = 4.0,
        label: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            assert self.twin_state is not None
            inv = self.twin_state.get_inverter(inverter_id)
            fc = self.rul.forecast(inverter_id, rul_frozen=inv.rul_frozen)
            params = WhatIfParams(
                ambient_temp_delta_c=float(ambient_temp_delta_c),
                soiling_multiplier=float(soiling_rate_multiplier),
                cooling_efficiency_pct=float(cooling_efficiency_pct),
                maintenance_delay_days=int(maintenance_delay_days),
                tariff_inr_per_kwh=float(tariff_inr_per_kwh),
                label=label or f"+{ambient_temp_delta_c:.0f}°C / {soiling_rate_multiplier:.1f}× / {cooling_efficiency_pct:.0f}%",
            )
            res = self.simulator.simulate(self.twin_state, inverter_id, rul_forecast=fc, params=params)
            self._latest_what_if[inverter_id] = res

            drivers = []
            if ambient_temp_delta_c > 0:
                drivers.append(f"Ambient heatwave +{ambient_temp_delta_c:.1f}°C")
            if soiling_rate_multiplier > 1.0:
                drivers.append(f"Soiling {soiling_rate_multiplier:.1f}× yield drag")
            if cooling_efficiency_pct < 100.0:
                drivers.append(f"Cooling reduced to {cooling_efficiency_pct:.0f}%")
            if maintenance_delay_days > 0:
                drivers.append(f"Maintenance delayed {maintenance_delay_days}d")
            if not drivers:
                drivers.append("Nominal baseline climate & maintenance")

            best_out = res.strategies[res.recommended_strategy]
            downtime_avoided = 14 if (res.strategies["Continue"].crossed_h_crit and not best_out.crossed_h_crit) else 0

            return to_json_safe(
                {
                    "inverter_id": res.inverter_id,
                    "root_cause": res.root_cause,
                    "starting_health": res.starting_health,
                    "starting_slope_per_day": res.starting_slope_per_day,
                    "service_action": res.service_action,
                    "service_cost_inr": res.service_cost_inr,
                    "recommended_strategy": res.recommended_strategy,
                    "recommended_reason": res.recommended_reason,
                    "net_saved_inr": best_out.net_savings_vs_continue_inr,
                    "downtime_avoided_days": downtime_avoided,
                    "top_drivers": drivers,
                    "params": {
                        "ambient_temp_delta_c": params.ambient_temp_delta_c,
                        "soiling_rate_multiplier": params.soiling_multiplier,
                        "cooling_efficiency_pct": params.cooling_efficiency_pct,
                        "maintenance_delay_days": params.maintenance_delay_days,
                        "tariff_inr_per_kwh": params.tariff_inr_per_kwh,
                        "h_crit": params.h_crit,
                        "horizon_days": params.horizon_days,
                        "cleaning_cost_inr": params.cleaning_cost_inr,
                        "inverter_service_cost_inr": params.inverter_service_cost_inr,
                        "emergency_breakdown_cost_inr": params.emergency_breakdown_cost_inr,
                        "label": params.label,
                    },
                    "strategies": [
                        {
                            "strategy_name": s.strategy_name,
                            "final_health": s.final_health,
                            "days_to_h_crit": s.days_to_h_crit,
                            "crossed_h_crit": s.crossed_h_crit,
                            "energy_lost_kwh": s.energy_lost_kwh,
                            "energy_loss_inr": s.energy_loss_inr,
                            "service_cost_inr": s.service_cost_inr,
                            "emergency_risk_cost_inr": s.emergency_risk_cost_inr,
                            "total_cost_inr": s.total_cost_inr,
                            "net_savings_vs_continue_inr": s.net_savings_vs_continue_inr,
                            "daily_health_curve": s.daily_health_curve,
                            "daily_thermal_stress": s.daily_thermal_stress,
                        }
                        for s in res.strategies.values()
                    ],
                }
            )

    def get_pins(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for pid, res in zip(self._pin_ids, self.pin_board.pinned):
                rec = res.strategies[res.recommended_strategy]
                cont = res.strategies["Continue"]
                out.append(
                    {
                        "pin_id": pid,
                        "label": res.params.label,
                        "inverter_id": res.inverter_id,
                        "ambient_temp_delta_c": res.params.ambient_temp_delta_c,
                        "soiling_rate_multiplier": res.params.soiling_multiplier,
                        "cooling_efficiency_pct": res.params.cooling_efficiency_pct,
                        "maintenance_delay_days": res.params.maintenance_delay_days,
                        "tariff_inr_per_kwh": res.params.tariff_inr_per_kwh,
                        "recommended_strategy": res.recommended_strategy,
                        "continue_cost_inr": cont.total_cost_inr,
                        "best_total_cost_inr": rec.total_cost_inr,
                        "net_savings_inr": rec.net_savings_vs_continue_inr,
                        "best_final_health": rec.final_health,
                    }
                )
            return to_json_safe(out)

    def pin_what_if(
        self,
        inverter_id: str,
        ambient_temp_delta_c: float = 0.0,
        soiling_rate_multiplier: float = 1.0,
        cooling_efficiency_pct: float = 100.0,
        maintenance_delay_days: int = 0,
        tariff_inr_per_kwh: float = 4.0,
        label: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            # Compute fresh scenario on cloned twin & store in PinBoard (max 3).
            self.run_what_if(
                inverter_id=inverter_id,
                ambient_temp_delta_c=ambient_temp_delta_c,
                soiling_rate_multiplier=soiling_rate_multiplier,
                cooling_efficiency_pct=cooling_efficiency_pct,
                maintenance_delay_days=maintenance_delay_days,
                tariff_inr_per_kwh=tariff_inr_per_kwh,
                label=label,
            )
            res = self._latest_what_if[inverter_id]
            pin_id = uuid.uuid4().hex[:8]
            if len(self.pin_board.pinned) >= self.pin_board.max_pins:
                self._pin_ids.pop(0)
            self.pin_board.pin(res)
            self._pin_ids.append(pin_id)
            return self.get_pins()

    def delete_pins(self, pin_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if not pin_id:
                self.pin_board.clear()
                self._pin_ids.clear()
            elif pin_id in self._pin_ids:
                idx = self._pin_ids.index(pin_id)
                self._pin_ids.pop(idx)
                self.pin_board.pinned.pop(idx)
            return self.get_pins()

    def get_schedule_and_agents(
        self,
        bay_cap: int = 2,
        tariff_inr: float = 4.0,
        inverter_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            assert self.twin_state is not None
            cap = max(1, min(int(bay_cap), 4))
            self.scheduler.daily_bay_cap = cap
            forecasts = self.rul.forecast_fleet(self.twin_state)
            orders = self.scheduler.build_schedule(self.twin_state, forecasts, daily_bay_cap=cap)
            target_inv = inverter_id or self.selected_inverter_id or self.twin_state.inverter_ids[0]
            if target_inv not in self.twin_state.inverters:
                target_inv = self.twin_state.inverter_ids[0]
            sim_res = self._latest_what_if.get(target_inv)
            if sim_res is None:
                sim_res = self.simulator.simulate(
                    self.twin_state,
                    target_inv,
                    rul_forecast=forecasts[target_inv],
                    params=WhatIfParams(tariff_inr_per_kwh=float(tariff_inr)),
                )
                self._latest_what_if[target_inv] = sim_res
            target_order = next((o for o in orders if o.inverter_id == target_inv), None)
            trace = run_four_agent_pipeline(
                self.twin_state,
                target_inv,
                forecasts[target_inv],
                sim_res,
                work_order=target_order,
            )
            return to_json_safe(
                {
                    "bay_cap": cap,
                    "tariff_inr": float(tariff_inr),
                    "schedule": orders,
                    "agent_trace": {
                        "plant_id": trace.plant_id,
                        "inverter_id": trace.inverter_id,
                        "recommended_strategy": trace.recommended_strategy,
                        "hitl_status": trace.hitl_status,
                        "steps": trace.steps,
                    },
                    "hitl_log": self.hitl_log[-20:],
                }
            )

    def record_hitl_decision(
        self,
        inverter_id: str,
        decision: str,
        operator_name: str = "O&M Engineer",
        notes: str = "",
        action: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            assert self.twin_state is not None
            inv = self.twin_state.get_inverter(inverter_id)
            fc = self.rul.forecast(inverter_id, rul_frozen=inv.rul_frozen)
            sim_res = self._latest_what_if.get(inverter_id) or self.simulator.simulate(
                self.twin_state, inverter_id, rul_forecast=fc
            )
            orders = self.scheduler.build_schedule(
                self.twin_state, self.rul.forecast_fleet(self.twin_state)
            )
            order = next((o for o in orders if o.inverter_id == inverter_id), None)
            trace = run_four_agent_pipeline(self.twin_state, inverter_id, fc, sim_res, work_order=order)
            if decision.upper() == HITL_APPROVED:
                approve_trace(trace, operator_name=operator_name, notes=notes)
                self.scheduler.approve(inverter_id)
                final_status = HITL_APPROVED
            else:
                reject_trace(trace, operator_name=operator_name, notes=notes)
                self.scheduler.defer(inverter_id)
                final_status = HITL_REJECTED

            entry = {
                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "inverter_id": inverter_id,
                "operator_name": operator_name.strip() or "O&M Engineer",
                "action": action or (order.recommended_action if order else sim_res.service_action),
                "decision": final_status,
                "notes": notes.strip(),
            }
            self.hitl_log.insert(0, entry)
            return to_json_safe({"entry": entry, "hitl_log": self.hitl_log[:20]})

    def run_benchmark(self) -> dict[str, Any]:
        # Heavy CPU work — caller invokes inside starlette run_in_threadpool.
        p1, _ = self._get_or_load_plant(PRIMARY_PLANT_ID)
        p2, _ = self._get_or_load_plant(STRESS_PLANT_ID)
        report = run_chronological_benchmark(p1, p2)
        with self._lock:
            self.latest_benchmark = report
        return to_json_safe(
            {
                "report": report,
                "flat_metrics": report.to_flat_dict(),
                "event_summary": report.event_summary,
                "plant2_smoke_check": report.plant2_smoke_check,
            }
        )

    def get_audit_ground_truth(self) -> dict[str, Any]:
        """Explicitly isolated Audit-Only endpoint — NEVER called by ML pipeline."""
        with self._lock:
            df = self.injector.ground_truth_log.to_dataframe()
            return to_json_safe(
                {
                    "audit_only": True,
                    "exposed_to_ml": False,
                    "warning": "AUDIT-ONLY — NEVER EXPOSED TO ML PIPELINE",
                    "records": df,
                }
            )
