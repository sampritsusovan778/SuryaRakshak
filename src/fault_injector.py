"""Isolated stress-test Fault Injector with strictly separated GroundTruthLog.

CRITICAL ZERO-LEAKAGE GUARANTEE:
- apply_to_tick() and apply_to_dataframe() return ONLY raw corrupted telemetry
  with the exact same column schema as the input DataFrame.
- True fault types, target inverter IDs, and timestamps are written exclusively
  to GroundTruthLog, which NO detector, sensor guard, twin state, or RUL module
  ever imports or reads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

FAULT_CLOUD_PASS = "cloud_pass"
FAULT_PANEL_SOILING = "panel_soiling"
FAULT_INVERTER_OVERHEAT = "inverter_overheat"
FAULT_BREAK_TEMP_SENSOR = "break_temp_sensor"

FAULT_LABELS: dict[str, str] = {
    FAULT_CLOUD_PASS: "Cloud Pass",
    FAULT_PANEL_SOILING: "Panel Soiling",
    FAULT_INVERTER_OVERHEAT: "Inverter Overheat",
    FAULT_BREAK_TEMP_SENSOR: "Break Temp Sensor",
}


@dataclass(frozen=True)
class GroundTruthEvent:
    """Isolated ground-truth record stored exclusively inside GroundTruthLog."""

    event_id: int
    fault_type: str
    inverter_id: str | None  # None means fleet-wide (e.g., cloud_pass)
    start_tick: int
    end_tick: int  # inclusive
    start_ts: pd.Timestamp | None
    end_ts: pd.Timestamp | None
    expected_root_cause: str
    expected_sensor_status: str
    severity_params: dict[str, Any] = field(default_factory=dict)


@dataclass
class GroundTruthLog:
    """Audit-only log of injected fault events (NEVER exposed to ML/twin modules)."""

    events: list[GroundTruthEvent] = field(default_factory=list)

    def clear(self) -> None:
        self.events.clear()

    def append(self, event: GroundTruthEvent) -> None:
        self.events.append(event)

    def active_events_at(self, tick_idx: int) -> list[GroundTruthEvent]:
        return [ev for ev in self.events if ev.start_tick <= tick_idx <= ev.end_tick]

    def to_dataframe(self) -> pd.DataFrame:
        if not self.events:
            return pd.DataFrame(
                columns=[
                    "event_id",
                    "fault_type",
                    "inverter_id",
                    "start_tick",
                    "end_tick",
                    "start_ts",
                    "end_ts",
                    "expected_root_cause",
                    "expected_sensor_status",
                ]
            )
        return pd.DataFrame(
            [
                {
                    "event_id": ev.event_id,
                    "fault_type": ev.fault_type,
                    "inverter_id": ev.inverter_id or "ALL_FLEET",
                    "start_tick": ev.start_tick,
                    "end_tick": ev.end_tick,
                    "start_ts": ev.start_ts,
                    "end_ts": ev.end_ts,
                    "expected_root_cause": ev.expected_root_cause,
                    "expected_sensor_status": ev.expected_sensor_status,
                }
                for ev in self.events
            ]
        )


class FaultInjector:
    """Mutates raw telemetry streams on demand while isolating ground truth."""

    def __init__(self) -> None:
        self.ground_truth_log = GroundTruthLog()
        self._next_event_id = 1

    def reset(self) -> None:
        self.ground_truth_log.clear()
        self._next_event_id = 1

    def schedule_fault(
        self,
        fault_type: str,
        start_tick: int,
        duration_ticks: int,
        inverter_id: str | None = None,
        start_ts: pd.Timestamp | None = None,
        end_ts: pd.Timestamp | None = None,
        **severity_params: Any,
    ) -> GroundTruthEvent:
        """Schedule a stress-test fault and log its true metadata ONLY in GroundTruthLog."""
        if fault_type not in FAULT_LABELS:
            raise ValueError(
                f"Unknown fault_type='{fault_type}'. Expected one of {list(FAULT_LABELS)}."
            )
        if duration_ticks < 1:
            raise ValueError("duration_ticks must be >= 1.")

        end_tick = int(start_tick) + int(duration_ticks) - 1
        if fault_type == FAULT_CLOUD_PASS:
            expected_cause = "NONE"
            expected_sensor = "OK"
            target = None
            params = {
                "irrad_multiplier": float(severity_params.get("irrad_multiplier", 0.35)),
                "temp_drop_c": float(severity_params.get("temp_drop_c", 4.0)),
            }
        elif fault_type == FAULT_PANEL_SOILING:
            if not inverter_id:
                raise ValueError("panel_soiling requires a target inverter_id.")
            expected_cause = "PV_Strings"
            expected_sensor = "OK"
            target = str(inverter_id)
            params = {
                "dc_multiplier": float(severity_params.get("dc_multiplier", 0.62)),
            }
        elif fault_type == FAULT_INVERTER_OVERHEAT:
            if not inverter_id:
                raise ValueError("inverter_overheat requires a target inverter_id.")
            expected_cause = "Inverter_Core"
            expected_sensor = "OK"
            target = str(inverter_id)
            params = {
                "temp_rise_c": float(severity_params.get("temp_rise_c", 16.0)),
                "ac_eff_drop": float(severity_params.get("ac_eff_drop", 0.09)),
            }
        else:  # FAULT_BREAK_TEMP_SENSOR
            if not inverter_id:
                raise ValueError("break_temp_sensor requires a target inverter_id.")
            expected_cause = "NONE"
            expected_sensor = "SENSOR_FAULT"
            target = str(inverter_id)
            params = {
                "mode": str(severity_params.get("mode", "spike")),
                "spike_value_c": float(severity_params.get("spike_value_c", 132.0)),
            }

        event = GroundTruthEvent(
            event_id=self._next_event_id,
            fault_type=fault_type,
            inverter_id=target,
            start_tick=int(start_tick),
            end_tick=end_tick,
            start_ts=start_ts,
            end_ts=end_ts,
            expected_root_cause=expected_cause,
            expected_sensor_status=expected_sensor,
            severity_params=params,
        )
        self._next_event_id += 1
        self.ground_truth_log.append(event)
        return event

    def _mutate_row_mask(
        self,
        out: pd.DataFrame,
        ev: GroundTruthEvent,
        tick_idx: int,
    ) -> None:
        mask = (out["tick_idx"] == tick_idx)
        if ev.inverter_id is not None:
            mask = mask & (out["SOURCE_KEY"] == ev.inverter_id)
        if not bool(mask.any()):
            return

        frac = (tick_idx - ev.start_tick + 1) / max(ev.end_tick - ev.start_tick + 1, 1)

        if ev.fault_type == FAULT_CLOUD_PASS:
            mult = ev.severity_params["irrad_multiplier"]
            t_drop = ev.severity_params["temp_drop_c"]
            # Fleet-wide proportional irradiance, DC, AC dip (preserves nominal conv_eff & peer_ratio).
            if "IRRADIATION" in out.columns:
                out.loc[mask, "IRRADIATION"] = out.loc[mask, "IRRADIATION"] * mult
            if "DC_POWER" in out.columns:
                out.loc[mask, "DC_POWER"] = out.loc[mask, "DC_POWER"] * mult
            if "AC_POWER" in out.columns:
                out.loc[mask, "AC_POWER"] = out.loc[mask, "AC_POWER"] * mult
            if "MODULE_TEMPERATURE" in out.columns:
                out.loc[mask, "MODULE_TEMPERATURE"] = (
                    out.loc[mask, "MODULE_TEMPERATURE"] - t_drop
                ).clip(lower=15.0)
            if "INVERTER_MODULE_TEMP" in out.columns:
                out.loc[mask, "INVERTER_MODULE_TEMP"] = (
                    out.loc[mask, "INVERTER_MODULE_TEMP"] - t_drop
                ).clip(lower=15.0)

        elif ev.fault_type == FAULT_PANEL_SOILING:
            dc_mult = ev.severity_params["dc_multiplier"]
            if "DC_POWER" in out.columns:
                out.loc[mask, "DC_POWER"] = out.loc[mask, "DC_POWER"] * dc_mult
            if "AC_POWER" in out.columns:
                out.loc[mask, "AC_POWER"] = out.loc[mask, "AC_POWER"] * dc_mult
            # conv_eff remains nominal (AC drops proportionally with DC -> PV_Strings signature).

        elif ev.fault_type == FAULT_INVERTER_OVERHEAT:
            rise = ev.severity_params["temp_rise_c"]
            eff_drop = ev.severity_params["ac_eff_drop"]
            # Physically bounded ramp (stays < 95°C so Sensor Guard passes it to Anomaly Engine).
            ramp = 0.65 + 0.35 * frac
            if "INVERTER_MODULE_TEMP" in out.columns:
                out.loc[mask, "INVERTER_MODULE_TEMP"] = (
                    out.loc[mask, "INVERTER_MODULE_TEMP"] + rise * ramp
                ).clip(upper=94.0)
            if "AC_POWER" in out.columns and "DC_POWER" in out.columns:
                out.loc[mask, "AC_POWER"] = (
                    out.loc[mask, "AC_POWER"] * max(0.5, 1.0 - eff_drop * ramp)
                )
            if "conv_eff" in out.columns and "DC_POWER" in out.columns:
                dc_vals = out.loc[mask, "DC_POWER"].to_numpy(dtype=float)
                ac_vals = out.loc[mask, "AC_POWER"].to_numpy(dtype=float)
                out.loc[mask, "conv_eff"] = np.where(
                    dc_vals > 0.0, np.clip(ac_vals / np.maximum(dc_vals, 1e-6), 0.0, 1.0), 0.0
                )

        elif ev.fault_type == FAULT_BREAK_TEMP_SENSOR:
            mode = ev.severity_params["mode"]
            if "INVERTER_MODULE_TEMP" in out.columns:
                if mode == "flatline":
                    out.loc[mask, "INVERTER_MODULE_TEMP"] = 51.1234
                else:
                    # Out-of-range / spike value caught immediately by SensorIntegrityGuard.
                    out.loc[mask, "INVERTER_MODULE_TEMP"] = ev.severity_params["spike_value_c"]

        # Refresh strictly per-tick raw peer medians so downstream raw stats remain self-consistent.
        if ev.fault_type in (FAULT_CLOUD_PASS, FAULT_PANEL_SOILING, FAULT_INVERTER_OVERHEAT):
            t_mask = out["tick_idx"] == tick_idx
            if "peer_dc_median" in out.columns and "DC_POWER" in out.columns:
                out.loc[t_mask, "peer_dc_median"] = out.loc[t_mask, "DC_POWER"].median()
            if "peer_ac_median" in out.columns and "AC_POWER" in out.columns:
                med_ac = float(out.loc[t_mask, "AC_POWER"].median())
                out.loc[t_mask, "peer_ac_median"] = med_ac
                if "peer_ratio_ac" in out.columns:
                    out.loc[t_mask, "peer_ratio_ac"] = np.where(
                        (med_ac > 10.0) & (~out.loc[t_mask, "is_gen_missing"].astype(bool)),
                        out.loc[t_mask, "AC_POWER"] / med_ac,
                        np.nan,
                    )

    def apply_to_tick(self, raw_tick_df: pd.DataFrame) -> pd.DataFrame:
        """Apply active scheduled faults to one tick, returning ONLY raw telemetry columns."""
        if raw_tick_df.empty:
            return raw_tick_df.copy()
        out = raw_tick_df.copy()
        tick_idx = int(out["tick_idx"].iloc[0])
        active = self.ground_truth_log.active_events_at(tick_idx)
        for ev in active:
            self._mutate_row_mask(out, ev, tick_idx)
        # Strict invariant: exact same columns as input (zero leaked labels).
        return out[list(raw_tick_df.columns)]

    def apply_to_dataframe(self, raw_df: pd.DataFrame) -> pd.DataFrame:
        """Apply all scheduled faults to a DataFrame, returning ONLY raw telemetry columns."""
        if raw_df.empty or not self.ground_truth_log.events:
            return raw_df.copy()
        out = raw_df.copy()
        orig_cols = list(raw_df.columns)
        for ev in self.ground_truth_log.events:
            for tick_idx in range(ev.start_tick, ev.end_tick + 1):
                self._mutate_row_mask(out, ev, tick_idx)
        return out[orig_cols]
