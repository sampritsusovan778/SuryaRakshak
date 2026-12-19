"""Dual-plant real Kaggle solar data ingestion, normalization, and gap alignment."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from scripts.generate_sample_data import generate_sample_data, has_any_csv
from src.config import (
    DATA_RAW_DIR,
    DAYLIGHT_IRRAD_THRESHOLD,
    DC_SCALE_MIN_AC_POWER,
    DC_SCALE_RATIO_THRESHOLD,
    EFF_CLIP_MAX,
    EFF_CLIP_MIN,
    FREQ,
    LIVE_START_TICK,
    PLANT_SPECS,
    TICKS_PER_DAY,
    TRAIN_TICK_COUNT,
    UNDERPERFORMER_INVERTERS,
    PlantSpec,
)


@dataclass
class PlantDataset:
    """Normalized uniform 15-minute plant dataset with metadata and replay targets."""

    plant_id: int
    name: str
    role: str
    df: pd.DataFrame
    inverters: list[str]
    timestamps: pd.DatetimeIndex
    train_end_ts: pd.Timestamp
    live_start_ts: pd.Timestamp
    metadata: dict[str, Any] = field(default_factory=dict)
    time_machine_events: dict[str, dict[str, Any]] = field(default_factory=dict)


def ensure_data_available(data_dir: Path | str = DATA_RAW_DIR) -> bool:
    """Ensure CSV files exist in data_dir.

    Triggers synthetic fallback ONLY when data_dir contains no CSV files.
    Returns True if synthetic data was generated, False if existing CSVs were used.
    """
    target = Path(data_dir)
    if has_any_csv(target):
        return False
    generate_sample_data(target, force=False)
    return True


def _detect_and_fix_dc_scale(gen_df: pd.DataFrame) -> tuple[float, float, float]:
    """Detect Plant 1's ~10x DC power scaling quirk and return (scale_factor, med_before, med_after)."""
    valid = (gen_df["AC_POWER"] > DC_SCALE_MIN_AC_POWER) & (gen_df["DC_POWER"] > 0.0)
    if valid.any():
        med_before = float((gen_df.loc[valid, "DC_POWER"] / gen_df.loc[valid, "AC_POWER"]).median())
    else:
        med_before = 1.0
    scale_factor = 10.0 if med_before > DC_SCALE_RATIO_THRESHOLD else 1.0
    gen_df["DC_POWER_RAW"] = gen_df["DC_POWER"].astype(float)
    gen_df["DC_POWER"] = gen_df["DC_POWER"].astype(float) / scale_factor
    if valid.any():
        med_after = float((gen_df.loc[valid, "DC_POWER"] / gen_df.loc[valid, "AC_POWER"]).median())
    else:
        med_after = med_before / scale_factor
    return scale_factor, med_before, med_after


def _synthesize_inverter_module_temp(
    merged: pd.DataFrame, inverters: list[str]
) -> pd.Series:
    """Synthesize deterministic per-inverter INVERTER_MODULE_TEMP from the single weather sensor.

    Uses weather MODULE_TEMPERATURE + small deterministic inverter-specific offset
    plus load-dependent self-heating so each inverter exhibits a distinct physical thermal signature.
    """
    inv_offsets = {
        inv_id: -0.6 + (idx / max(len(inverters) - 1, 1)) * 1.4
        for idx, inv_id in enumerate(inverters)
    }
    offset_series = merged["SOURCE_KEY"].map(inv_offsets).astype(float)

    ac_pos = merged["AC_POWER"].clip(lower=0.0)
    max_ac = float(np.nanpercentile(ac_pos[ac_pos > 0], 98)) if (ac_pos > 0).any() else 1200.0
    load_ratio = (ac_pos / max(max_ac, 1.0)).clip(0.0, 1.2).fillna(0.0)

    # Active load self-heating (up to ~3.6°C under full rated load) plus mild static offset.
    synth_temp = merged["MODULE_TEMPERATURE"] + offset_series + 3.0 * load_ratio
    # Keep NaN wherever weather MODULE_TEMPERATURE is missing (no fabricated values on gaps).
    return synth_temp.where(merged["MODULE_TEMPERATURE"].notna(), np.nan)


def _discover_time_machine_events(
    df: pd.DataFrame, plant_id: int, inverters: list[str]
) -> dict[str, dict[str, Any]]:
    """Find compelling Days 11-34 jump timestamps for historical underperformers."""
    events: dict[str, dict[str, Any]] = {}
    live_daylight = df[
        (~df["is_train"])
        & (~df["is_gen_missing"])
        & (df["IRRADIATION"] > 0.35)
        & (df["peer_ac_median"] > 200.0)
    ].copy()

    targets = [inv for inv in UNDERPERFORMER_INVERTERS if inv in inverters]
    if not targets and not live_daylight.empty:
        # Fallback for Plant 2 or synthetic fleets: pick lowest-yield inverter in live window.
        totals = (
            df[~df["is_train"]]
            .groupby("SOURCE_KEY", observed=True)["AC_POWER"]
            .sum()
            .sort_values()
        )
        targets = list(totals.index[:2])

    for inv_id in targets:
        inv_rows = live_daylight[live_daylight["SOURCE_KEY"] == inv_id]
        if inv_rows.empty:
            continue
        # Pick the clearest daytime underperformance vs. peers (smoothed rolling ratio).
        ratio = (inv_rows["AC_POWER"] / inv_rows["peer_ac_median"].replace(0, np.nan)).clip(0.0, 1.5)
        smooth_ratio = ratio.rolling(4, min_periods=2).mean()
        worst_idx = smooth_ratio.idxmin()
        row = inv_rows.loc[worst_idx]
        key = f"underperformer_{inv_id}"
        events[key] = {
            "key": key,
            "label": f"Historical Dip — {inv_id}",
            "plant_id": plant_id,
            "inverter_id": inv_id,
            "tick_idx": int(row["tick_idx"]),
            "timestamp": row["DATE_TIME"],
            "day_idx": int(row["day_idx"]),
            "peer_ratio": round(float(ratio.loc[worst_idx]), 3),
            "ac_power": round(float(row["AC_POWER"]), 2),
            "peer_ac_median": round(float(row["peer_ac_median"]), 2),
        }

    # Add a convenient high-irradiance midday event in the live window.
    if not live_daylight.empty:
        peak_idx = live_daylight.groupby("tick_idx")["IRRADIATION"].first().idxmax()
        peak_ts = live_daylight.loc[live_daylight["tick_idx"] == peak_idx, "DATE_TIME"].iloc[0]
        events["live_peak_sun"] = {
            "key": "live_peak_sun",
            "label": "Live Peak Irradiance",
            "plant_id": plant_id,
            "inverter_id": None,
            "tick_idx": int(peak_idx),
            "timestamp": peak_ts,
            "day_idx": int(peak_idx // TICKS_PER_DAY) + 1,
        }

    return events


def load_plant_data(
    plant_id: int = 4135001,
    data_dir: Path | str = DATA_RAW_DIR,
    auto_generate_if_empty: bool = True,
) -> PlantDataset:
    """Load, normalize, grid-align, and annotate telemetry for Plant 1 or Plant 2."""
    if plant_id not in PLANT_SPECS:
        raise ValueError(f"Unsupported plant_id={plant_id}. Expected one of {list(PLANT_SPECS)}.")
    spec: PlantSpec = PLANT_SPECS[plant_id]
    target_dir = Path(data_dir)

    used_synthetic = False
    if auto_generate_if_empty:
        used_synthetic = ensure_data_available(target_dir)

    gen_path = target_dir / spec.gen_file
    weather_path = target_dir / spec.weather_file
    if not gen_path.exists() or not weather_path.exists():
        raise FileNotFoundError(
            f"Missing required CSV(s) for {spec.name}: {gen_path}, {weather_path}"
        )

    # Explicit timestamp parsing (no format guessing).
    gen_raw = pd.read_csv(gen_path)
    gen_raw["DATE_TIME"] = pd.to_datetime(gen_raw["DATE_TIME"], format=spec.gen_dt_format)
    weather_raw = pd.read_csv(weather_path)
    weather_raw["DATE_TIME"] = pd.to_datetime(weather_raw["DATE_TIME"], format=spec.weather_dt_format)

    # Deduplicate defensively on primary key.
    gen_dup_count = int(gen_raw.duplicated(subset=["DATE_TIME", "SOURCE_KEY"]).sum())
    if gen_dup_count:
        gen_raw = gen_raw.drop_duplicates(subset=["DATE_TIME", "SOURCE_KEY"], keep="first")
    weather_dup_count = int(weather_raw.duplicated(subset=["DATE_TIME"]).sum())
    if weather_dup_count:
        weather_raw = weather_raw.drop_duplicates(subset=["DATE_TIME"], keep="first")

    # Auto-detect & correct Plant 1's ~10x DC scaling quirk.
    dc_scale_factor, med_dc_ac_before, med_dc_ac_after = _detect_and_fix_dc_scale(gen_raw)

    # Compute raw & clipped conversion efficiency (handles the 18 ramp rows > 1.0 in both plants).
    dc_pos_mask = gen_raw["DC_POWER"] > 0.0
    conv_eff_raw = pd.Series(0.0, index=gen_raw.index, dtype=float)
    conv_eff_raw.loc[dc_pos_mask] = (
        gen_raw.loc[dc_pos_mask, "AC_POWER"].astype(float)
        / gen_raw.loc[dc_pos_mask, "DC_POWER"].astype(float)
    )
    conv_eff_clipped_count = int((conv_eff_raw > EFF_CLIP_MAX).sum() + (conv_eff_raw < EFF_CLIP_MIN).sum())
    gen_raw["conv_eff_raw"] = conv_eff_raw
    gen_raw["conv_eff"] = conv_eff_raw.clip(EFF_CLIP_MIN, EFF_CLIP_MAX)

    # Build uniform 15-minute master time grid covering full plant span.
    ts_min = min(gen_raw["DATE_TIME"].min(), weather_raw["DATE_TIME"].min())
    ts_max = max(gen_raw["DATE_TIME"].max(), weather_raw["DATE_TIME"].max())
    master_ts = pd.date_range(start=ts_min, end=ts_max, freq=FREQ, name="DATE_TIME")
    inverters = sorted(gen_raw["SOURCE_KEY"].astype(str).unique().tolist())

    # Mark observed rows before reindexing onto uniform grid.
    gen_raw["is_gen_missing"] = False
    weather_raw["is_weather_missing"] = False
    weather_sensor_ids = sorted(weather_raw["SOURCE_KEY"].astype(str).unique().tolist())

    # Reindex weather onto uniform master grid (preserving NaN on missing weather ticks).
    weather_cols = ["AMBIENT_TEMPERATURE", "MODULE_TEMPERATURE", "IRRADIATION", "is_weather_missing"]
    weather_grid = (
        weather_raw.set_index("DATE_TIME")[weather_cols]
        .reindex(master_ts)
        .reset_index()
    )
    weather_grid["is_weather_missing"] = weather_grid["is_weather_missing"].fillna(True).astype(bool)
    weather_grid["is_consecutive_weather"] = (
        (~weather_grid["is_weather_missing"])
        & (~weather_grid["is_weather_missing"].shift(1, fill_value=True))
    )

    # Reindex generation onto full (SOURCE_KEY x master_ts) grid (preserving NaN on missing rows).
    full_index = pd.MultiIndex.from_product(
        [inverters, master_ts], names=["SOURCE_KEY", "DATE_TIME"]
    )
    gen_cols = [
        "PLANT_ID",
        "DC_POWER",
        "DC_POWER_RAW",
        "AC_POWER",
        "DAILY_YIELD",
        "TOTAL_YIELD",
        "conv_eff_raw",
        "conv_eff",
        "is_gen_missing",
    ]
    gen_grid = (
        gen_raw.set_index(["SOURCE_KEY", "DATE_TIME"])[gen_cols]
        .reindex(full_index)
        .reset_index()
    )
    gen_grid["PLANT_ID"] = gen_grid["PLANT_ID"].fillna(float(plant_id)).astype(int)
    gen_grid["is_gen_missing"] = gen_grid["is_gen_missing"].fillna(True).astype(bool)

    # Merge weather onto uniform generation grid by exact timestamp.
    merged = gen_grid.merge(weather_grid, on="DATE_TIME", how="left")
    merged = merged.sort_values(["DATE_TIME", "SOURCE_KEY"]).reset_index(drop=True)

    # Explicit consecutive-tick flag per inverter (False across any missing row or gap).
    prev_missing = merged.groupby("SOURCE_KEY", observed=True)["is_gen_missing"].shift(1, fill_value=True)
    merged["is_consecutive_gen"] = (~merged["is_gen_missing"]) & (~prev_missing.astype(bool))

    # Synthesize per-inverter INVERTER_MODULE_TEMP proxy from single plant weather sensor.
    merged["INVERTER_MODULE_TEMP"] = _synthesize_inverter_module_temp(merged, inverters)

    # Tick/day indices and strict chronological train/live split flags.
    ts_to_idx = {ts: idx for idx, ts in enumerate(master_ts)}
    merged["tick_idx"] = merged["DATE_TIME"].map(ts_to_idx).astype(int)
    merged["day_idx"] = (merged["tick_idx"] // TICKS_PER_DAY) + 1
    merged["is_train"] = merged["tick_idx"] < TRAIN_TICK_COUNT
    merged["is_daylight"] = (
        merged["IRRADIATION"].fillna(0.0) >= DAYLIGHT_IRRAD_THRESHOLD
    )

    # Strictly per-tick peer medians (zero cross-tick lookahead).
    merged["peer_ac_median"] = merged.groupby("tick_idx")["AC_POWER"].transform("median")
    merged["peer_dc_median"] = merged.groupby("tick_idx")["DC_POWER"].transform("median")
    merged["peer_ratio_ac"] = np.where(
        (merged["peer_ac_median"].fillna(0.0) > 10.0) & (~merged["is_gen_missing"]),
        merged["AC_POWER"] / merged["peer_ac_median"],
        np.nan,
    )

    train_end_ts = master_ts[min(TRAIN_TICK_COUNT - 1, len(master_ts) - 1)]
    live_start_ts = master_ts[min(LIVE_START_TICK, len(master_ts) - 1)]

    missing_inv_ticks = int(merged["is_gen_missing"].sum())
    missing_weather_ticks = int(weather_grid["is_weather_missing"].sum())
    raw_actual_gen_ticks = int(gen_raw["DATE_TIME"].nunique())

    time_machine_events = _discover_time_machine_events(merged, plant_id, inverters)

    metadata: dict[str, Any] = {
        "plant_id": plant_id,
        "name": spec.name,
        "role": spec.role,
        "source": "synthetic_fallback" if used_synthetic else "real_kaggle_csv",
        "gen_rows_raw": int(len(gen_raw)),
        "weather_rows_raw": int(len(weather_raw)),
        "weather_sensors": weather_sensor_ids,
        "gen_dup_count": gen_dup_count,
        "weather_dup_count": weather_dup_count,
        "n_inverters": len(inverters),
        "expected_ticks": int(len(master_ts)),
        "actual_gen_ticks": raw_actual_gen_ticks,
        "missing_inverter_ticks": missing_inv_ticks,
        "missing_weather_ticks": missing_weather_ticks,
        "dc_scale_factor": dc_scale_factor,
        "median_dc_ac_before": round(med_dc_ac_before, 4),
        "median_dc_ac_after": round(med_dc_ac_after, 4),
        "conv_eff_clipped_count": conv_eff_clipped_count,
        "train_ticks": int(min(TRAIN_TICK_COUNT, len(master_ts))),
        "live_ticks": int(max(0, len(master_ts) - LIVE_START_TICK)),
        "ts_start": str(master_ts[0]),
        "ts_end": str(master_ts[-1]),
    }

    return PlantDataset(
        plant_id=plant_id,
        name=spec.name,
        role=spec.role,
        df=merged,
        inverters=inverters,
        timestamps=master_ts,
        train_end_ts=train_end_ts,
        live_start_ts=live_start_ts,
        metadata=metadata,
        time_machine_events=time_machine_events,
    )
