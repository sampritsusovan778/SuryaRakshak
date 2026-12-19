"""Naive static-threshold SCADA alarm counter for live false-alarm comparison."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class NaiveSCADAConfig:
    """Conventional static SCADA thresholds (no weather, peer, or sensor awareness)."""

    day_start_hour: int = 8
    day_end_hour: int = 17
    low_ac_threshold_w: float = 200.0
    high_temp_threshold_c: float = 60.0
    low_eff_threshold: float = 0.90


@dataclass
class NaiveSCADACounter:
    """Counts static-threshold SCADA alarms alongside InfraRakshak alerts."""

    config: NaiveSCADAConfig = field(default_factory=NaiveSCADAConfig)
    cumulative_alarms: int = 0
    cumulative_cloud_alarms: int = 0
    cumulative_low_power_alarms: int = 0
    cumulative_high_temp_alarms: int = 0
    cumulative_low_eff_alarms: int = 0
    tick_history: list[dict[str, int | float | str]] = field(default_factory=list)

    def reset(self) -> None:
        self.cumulative_alarms = 0
        self.cumulative_cloud_alarms = 0
        self.cumulative_low_power_alarms = 0
        self.cumulative_high_temp_alarms = 0
        self.cumulative_low_eff_alarms = 0
        self.tick_history.clear()

    def evaluate_tick(
        self,
        tick_df: pd.DataFrame,
        is_cloud_event: bool = False,
    ) -> pd.DataFrame:
        """Flag naive static alarms for one tick and update cumulative counters."""
        out = tick_df.copy()
        if out.empty:
            out["naive_alarm"] = False
            out["naive_alarm_reason"] = ""
            return out

        cfg = self.config
        ts = pd.Timestamp(out["DATE_TIME"].iloc[0])
        in_op_hours = cfg.day_start_hour <= ts.hour < cfg.day_end_hour

        ac = pd.to_numeric(out["AC_POWER"], errors="coerce")
        mod_temp = pd.to_numeric(out["MODULE_TEMPERATURE"], errors="coerce")
        eff = pd.to_numeric(out["conv_eff"], errors="coerce")

        # Static SCADA has no gap/sensor/cloud awareness: NaN or low AC in daytime alarms immediately.
        low_power = in_op_hours & (ac.isna() | (ac < cfg.low_ac_threshold_w))
        high_temp = mod_temp > cfg.high_temp_threshold_c
        low_eff = (ac > 10.0) & (eff < cfg.low_eff_threshold)

        alarm = (low_power | high_temp | low_eff).fillna(False).to_numpy(dtype=bool)
        reasons = []
        for lp, ht, le in zip(low_power, high_temp, low_eff):
            tags = []
            if bool(lp):
                tags.append("LOW_AC")
            if bool(ht):
                tags.append("HIGH_TEMP")
            if bool(le):
                tags.append("LOW_EFF")
            reasons.append("|".join(tags))

        out["naive_alarm"] = alarm
        out["naive_alarm_reason"] = reasons

        n_alarms = int(np.sum(alarm))
        self.cumulative_alarms += n_alarms
        self.cumulative_low_power_alarms += int(low_power.sum())
        self.cumulative_high_temp_alarms += int(high_temp.sum())
        self.cumulative_low_eff_alarms += int(low_eff.sum())
        if is_cloud_event:
            self.cumulative_cloud_alarms += n_alarms

        self.tick_history.append(
            {
                "DATE_TIME": str(ts),
                "tick_idx": int(out["tick_idx"].iloc[0]) if "tick_idx" in out.columns else -1,
                "tick_alarms": n_alarms,
                "cumulative_alarms": self.cumulative_alarms,
                "is_cloud_event": int(is_cloud_event),
            }
        )
        return out

    def evaluate_dataframe(self, df: pd.DataFrame, reset_state: bool = True) -> pd.DataFrame:
        if reset_state:
            self.reset()
        if df.empty:
            return df.copy()
        ordered = df.sort_values(["tick_idx", "SOURCE_KEY"], kind="mergesort")
        frames = []
        for _, grp in ordered.groupby("tick_idx", sort=True):
            cloud = bool(grp["is_cloud_event"].iloc[0]) if "is_cloud_event" in grp.columns else False
            frames.append(self.evaluate_tick(grp, is_cloud_event=cloud))
        return pd.concat(frames, ignore_index=True)
