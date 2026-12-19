"""Gap-aware pre-ML Sensor Integrity Guard.

Detects communication dropouts, night ghost power, out-of-range temperatures,
unphysical single-tick temperature spikes, and consecutive non-zero flatlines
BEFORE any ML model runs. Safe imputed *_CLEAN values are emitted without
mutating raw telemetry, and rul_frozen=True halts RUL decay on corrupted sensors.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from src.config import HEALTH_STATUS_COMM_DROPOUT, HEALTH_STATUS_SENSOR_FAULT

SENSOR_STATUS_OK = "OK"


@dataclass(frozen=True)
class SensorGuardConfig:
    """Calibrated thresholds verified against Plant 1 (-20.57°C) & Plant 2 (-21.72°C) rain drops."""

    flatline_ticks: int = 4
    flatline_tol: float = 1e-4
    flatline_min_dc_w: float = 10.0  # Exclude DC==0 outages (equipment fault, not stuck sensor).
    night_irrad_max: float = 0.001
    night_ghost_dc_w: float = 50.0
    temp_min_c: float = -5.0
    temp_max_c: float = 110.0
    temp_max_step_delta_c: float = 25.0  # Clears real rain drops (-20.57 / -21.72) & sun rebounds (+15.82).
    irrad_min: float = 0.0
    irrad_max: float = 1.6
    dc_min_w: float = -10.0
    dc_max_w: float = 2500.0
    ac_min_w: float = -10.0
    ac_max_w: float = 2500.0


@dataclass
class _InverterGuardMemory:
    last_valid_dc: float | None = None
    last_valid_ac: float | None = None
    last_valid_temp: float | None = None
    last_observed_tick: int | None = None
    last_observed_temp: float | None = None
    recent_dc: deque[float] = field(default_factory=lambda: deque(maxlen=4))
    recent_temp: deque[float] = field(default_factory=lambda: deque(maxlen=4))


class SensorIntegrityGuard:
    """Stateful gap-aware pre-ML telemetry validator and safe imputer."""

    def __init__(self, config: SensorGuardConfig | None = None) -> None:
        self.config = config or SensorGuardConfig()
        self._mem: dict[str, _InverterGuardMemory] = {}
        self._last_valid_weather: dict[str, float] = {
            "AMBIENT_TEMPERATURE": 28.0,
            "MODULE_TEMPERATURE": 35.0,
            "IRRADIATION": 0.0,
        }
        self._last_weather_tick: int | None = None
        self._last_weather_mod_temp: float | None = None

    def reset(self) -> None:
        self._mem.clear()
        self._last_valid_weather = {
            "AMBIENT_TEMPERATURE": 28.0,
            "MODULE_TEMPERATURE": 35.0,
            "IRRADIATION": 0.0,
        }
        self._last_weather_tick = None
        self._last_weather_mod_temp = None

    def _get_mem(self, inv_id: str) -> _InverterGuardMemory:
        mem = self._mem.get(inv_id)
        if mem is None:
            mem = _InverterGuardMemory(
                recent_dc=deque(maxlen=self.config.flatline_ticks),
                recent_temp=deque(maxlen=self.config.flatline_ticks),
            )
            self._mem[inv_id] = mem
        return mem

    @staticmethod
    def _is_flatline(values: deque[float], min_len: int, tol: float) -> bool:
        if len(values) < min_len:
            return False
        arr = np.asarray(values, dtype=float)
        if np.any(~np.isfinite(arr)):
            return False
        return float(np.max(arr) - np.min(arr)) <= tol

    def evaluate_tick(self, tick_df: pd.DataFrame) -> pd.DataFrame:
        """Validate and safely impute one chronological tick across all inverters."""
        if tick_df.empty:
            return tick_df.copy()

        out = tick_df.copy()
        cfg = self.config
        n = len(out)

        tick_idx = int(out["tick_idx"].iloc[0]) if "tick_idx" in out.columns else -1

        # Weather sensor check (plant-wide at this tick).
        raw_amb = _opt_float(out["AMBIENT_TEMPERATURE"].iloc[0]) if "AMBIENT_TEMPERATURE" in out.columns else None
        raw_mod = _opt_float(out["MODULE_TEMPERATURE"].iloc[0]) if "MODULE_TEMPERATURE" in out.columns else None
        raw_irr = _opt_float(out["IRRADIATION"].iloc[0]) if "IRRADIATION" in out.columns else None
        w_missing = bool(out["is_weather_missing"].iloc[0]) if "is_weather_missing" in out.columns else (
            raw_amb is None or raw_mod is None or raw_irr is None
        )
        w_reason = ""
        w_is_fault = False
        if w_missing or raw_amb is None or raw_mod is None or raw_irr is None:
            w_reason = "WEATHER_MISSING"
        else:
            if not (cfg.temp_min_c <= raw_amb <= cfg.temp_max_c) or not (cfg.temp_min_c <= raw_mod <= cfg.temp_max_c):
                w_is_fault = True
                w_reason = "WEATHER_TEMP_OUT_OF_RANGE"
            elif not (cfg.irrad_min <= raw_irr <= cfg.irrad_max):
                w_is_fault = True
                w_reason = "WEATHER_IRRAD_OUT_OF_RANGE"
            elif (
                self._last_weather_tick is not None
                and tick_idx == self._last_weather_tick + 1
                and self._last_weather_mod_temp is not None
                and abs(raw_mod - self._last_weather_mod_temp) > cfg.temp_max_step_delta_c
            ):
                w_is_fault = True
                w_reason = "WEATHER_TEMP_SPIKE"

        if not w_missing and not w_is_fault and raw_amb is not None and raw_mod is not None and raw_irr is not None:
            self._last_valid_weather = {
                "AMBIENT_TEMPERATURE": raw_amb,
                "MODULE_TEMPERATURE": raw_mod,
                "IRRADIATION": raw_irr,
            }
            self._last_weather_tick = tick_idx
            self._last_weather_mod_temp = raw_mod
        elif not w_missing and raw_mod is not None and cfg.temp_min_c <= raw_mod <= cfg.temp_max_c:
            # Advance tracker only on valid physical readings so spikes don't poison next tick.
            self._last_weather_tick = tick_idx
            self._last_weather_mod_temp = raw_mod

        clean_amb = self._last_valid_weather["AMBIENT_TEMPERATURE"] if (w_missing or w_is_fault) else float(raw_amb)  # type: ignore[arg-type]
        clean_mod = self._last_valid_weather["MODULE_TEMPERATURE"] if (w_missing or w_is_fault) else float(raw_mod)  # type: ignore[arg-type]
        clean_irr = self._last_valid_weather["IRRADIATION"] if (w_missing or w_is_fault) else float(raw_irr)  # type: ignore[arg-type]

        # Peer medians for fallback imputation (computed strictly from finite readings this tick).
        peer_dc_med = _finite_median(out["DC_POWER"]) if "DC_POWER" in out.columns else 0.0
        peer_ac_med = _finite_median(out["AC_POWER"]) if "AC_POWER" in out.columns else 0.0
        peer_temp_med = _finite_median(out["INVERTER_MODULE_TEMP"], default=clean_mod) if "INVERTER_MODULE_TEMP" in out.columns else clean_mod

        statuses: list[str] = []
        reasons: list[str] = []
        rul_frozen: list[bool] = []
        dc_clean_vals: list[float] = []
        ac_clean_vals: list[float] = []
        temp_clean_vals: list[float] = []
        conv_eff_clean_vals: list[float] = []

        for row in out.itertuples(index=False):
            inv_id = str(row.SOURCE_KEY)
            mem = self._get_mem(inv_id)
            row_tick = int(getattr(row, "tick_idx", tick_idx))
            is_gen_missing = bool(getattr(row, "is_gen_missing", False))
            dc = _opt_float(getattr(row, "DC_POWER", None))
            ac = _opt_float(getattr(row, "AC_POWER", None))
            temp = _opt_float(getattr(row, "INVERTER_MODULE_TEMP", None))

            status = SENSOR_STATUS_OK
            reason = ""

            # Break flatline/delta history strictly across missing ticks or gaps.
            is_consecutive = (
                mem.last_observed_tick is not None and row_tick == mem.last_observed_tick + 1
            )
            if not is_consecutive:
                mem.recent_dc.clear()
                mem.recent_temp.clear()

            if is_gen_missing or dc is None or ac is None:
                status = HEALTH_STATUS_COMM_DROPOUT
                reason = "COMM_DROPOUT"
                mem.recent_dc.clear()
                mem.recent_temp.clear()
                mem.last_observed_tick = None
                mem.last_observed_temp = None
                dc_c = mem.last_valid_dc if mem.last_valid_dc is not None else peer_dc_med
                ac_c = mem.last_valid_ac if mem.last_valid_ac is not None else peer_ac_med
                t_c = mem.last_valid_temp if mem.last_valid_temp is not None else peer_temp_med
            else:
                # 1) Range checks on power
                if not (cfg.dc_min_w <= dc <= cfg.dc_max_w) or not (cfg.ac_min_w <= ac <= cfg.ac_max_w):
                    status = HEALTH_STATUS_SENSOR_FAULT
                    reason = "POWER_OUT_OF_RANGE"
                # 2) Night ghost power (DC > 50 W when I <= 0.001)
                elif clean_irr <= cfg.night_irrad_max and dc > cfg.night_ghost_dc_w:
                    status = HEALTH_STATUS_SENSOR_FAULT
                    reason = "NIGHT_GHOST_POWER"
                # 3) Temperature checks (out of range -> spike -> flatline)
                elif temp is not None and not (cfg.temp_min_c <= temp <= cfg.temp_max_c):
                    status = HEALTH_STATUS_SENSOR_FAULT
                    reason = "TEMP_OUT_OF_RANGE"
                elif (
                    temp is not None
                    and is_consecutive
                    and mem.last_observed_temp is not None
                    and abs(temp - mem.last_observed_temp) > cfg.temp_max_step_delta_c
                ):
                    status = HEALTH_STATUS_SENSOR_FAULT
                    reason = "TEMP_SPIKE"
                else:
                    # Append finite values for consecutive flatline detection.
                    if temp is not None:
                        mem.recent_temp.append(temp)
                    else:
                        mem.recent_temp.clear()

                    if dc > cfg.flatline_min_dc_w:
                        mem.recent_dc.append(dc)
                    else:
                        mem.recent_dc.clear()

                    if self._is_flatline(mem.recent_temp, cfg.flatline_ticks, cfg.flatline_tol):
                        status = HEALTH_STATUS_SENSOR_FAULT
                        reason = "FLATLINE_TEMP"
                    elif self._is_flatline(mem.recent_dc, cfg.flatline_ticks, cfg.flatline_tol):
                        status = HEALTH_STATUS_SENSOR_FAULT
                        reason = "FLATLINE_DC"
                    elif w_is_fault:
                        status = HEALTH_STATUS_SENSOR_FAULT
                        reason = w_reason
                    elif w_missing:
                        status = HEALTH_STATUS_COMM_DROPOUT
                        reason = w_reason

                # Update observation continuity trackers.
                mem.last_observed_tick = row_tick
                if temp is not None and reason not in ("TEMP_OUT_OF_RANGE", "TEMP_SPIKE", "FLATLINE_TEMP"):
                    mem.last_observed_temp = temp

                # Safe imputation without mutating raw columns.
                if reason in ("POWER_OUT_OF_RANGE", "NIGHT_GHOST_POWER", "FLATLINE_DC"):
                    dc_c = 0.0 if reason == "NIGHT_GHOST_POWER" else (mem.last_valid_dc if mem.last_valid_dc is not None else peer_dc_med)
                    ac_c = 0.0 if reason == "NIGHT_GHOST_POWER" else (mem.last_valid_ac if mem.last_valid_ac is not None else peer_ac_med)
                else:
                    dc_c = max(0.0, dc)
                    ac_c = max(0.0, ac)
                    mem.last_valid_dc = dc_c
                    mem.last_valid_ac = ac_c

                if temp is None or reason in ("TEMP_OUT_OF_RANGE", "TEMP_SPIKE", "FLATLINE_TEMP"):
                    t_c = mem.last_valid_temp if mem.last_valid_temp is not None else peer_temp_med
                else:
                    t_c = temp
                    mem.last_valid_temp = t_c

            eff_c = float(np.clip(ac_c / dc_c, 0.0, 1.0)) if dc_c > 0.0 else 0.0
            statuses.append(status)
            reasons.append(reason)
            rul_frozen.append(status != SENSOR_STATUS_OK)
            dc_clean_vals.append(float(dc_c))
            ac_clean_vals.append(float(ac_c))
            temp_clean_vals.append(float(t_c))
            conv_eff_clean_vals.append(eff_c)

        out["sensor_status"] = statuses
        out["sensor_fault_reason"] = reasons
        out["rul_frozen"] = rul_frozen
        out["DC_POWER_CLEAN"] = dc_clean_vals
        out["AC_POWER_CLEAN"] = ac_clean_vals
        out["INVERTER_MODULE_TEMP_CLEAN"] = temp_clean_vals
        out["AMBIENT_TEMPERATURE_CLEAN"] = [clean_amb] * n
        out["MODULE_TEMPERATURE_CLEAN"] = [clean_mod] * n
        out["IRRADIATION_CLEAN"] = [clean_irr] * n
        out["conv_eff_clean"] = conv_eff_clean_vals

        # Clean per-tick peer medians for downstream anomaly detection.
        clean_peer_dc = float(np.median(dc_clean_vals)) if n else 0.0
        clean_peer_ac = float(np.median(ac_clean_vals)) if n else 0.0
        out["peer_dc_median_clean"] = clean_peer_dc
        out["peer_ac_median_clean"] = clean_peer_ac
        out["peer_ratio_dc_clean"] = (
            np.asarray(dc_clean_vals) / clean_peer_dc if clean_peer_dc > 10.0 else np.ones(n)
        )
        out["peer_ratio_ac_clean"] = (
            np.asarray(ac_clean_vals) / clean_peer_ac if clean_peer_ac > 10.0 else np.ones(n)
        )
        return out

    def evaluate_dataframe(self, df: pd.DataFrame, reset_state: bool = True) -> pd.DataFrame:
        """Process a chronological multi-tick DataFrame strictly tick-by-tick."""
        if reset_state:
            self.reset()
        if df.empty:
            return df.copy()
        ordered = df.sort_values(["tick_idx", "SOURCE_KEY"], kind="mergesort")
        frames = [self.evaluate_tick(grp) for _, grp in ordered.groupby("tick_idx", sort=True)]
        return pd.concat(frames, ignore_index=True)


def _opt_float(val: Any) -> float | None:
    if val is None:
        return None
    f = float(val)
    return None if not np.isfinite(f) else f


def _finite_median(series: pd.Series, default: float = 0.0) -> float:
    vals = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if len(vals) else float(default)
