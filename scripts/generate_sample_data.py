"""Deterministic synthetic Kaggle-format solar CSV fallback generator.

ONLY writes files when target directory has no matching real CSVs (never overwrites
existing files unless explicitly called with force=True).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from src.config import DATA_RAW_DIR, PLANT_SPECS, TICKS_PER_DAY, UNDERPERFORMER_INVERTERS

SYNTH_START = datetime(2020, 5, 15, 0, 0, 0)
SYNTH_DAYS = 34
N_INVERTERS = 22


def _make_inverter_ids(plant_id: int) -> list[str]:
    if plant_id == 4135001:
        ids = list(UNDERPERFORMER_INVERTERS)
        while len(ids) < N_INVERTERS:
            ids.append(f"SYN1INV{len(ids):02d}X00000")
        return ids
    return [f"SYN2INV{i:02d}X00000" for i in range(N_INVERTERS)]


def _generate_plant_frames(plant_id: int, seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    n_ticks = SYNTH_DAYS * TICKS_PER_DAY
    timestamps = [SYNTH_START + timedelta(minutes=15 * i) for i in range(n_ticks)]
    hours = np.array([ts.hour + ts.minute / 60.0 for ts in timestamps])
    days = np.arange(n_ticks) / TICKS_PER_DAY

    # Bell-shaped diurnal solar irradiance with slight day-to-day weather variance.
    day_cloud = 0.85 + 0.15 * np.sin(2 * np.pi * days / 7.0)
    solar_curve = np.clip(np.sin((hours - 6.0) * np.pi / 12.0), 0.0, 1.0)
    irrad = np.clip(solar_curve**1.2 * day_cloud * 1.05 + rng.normal(0, 0.015, n_ticks), 0.0, 1.2)
    irrad[solar_curve <= 0.0] = 0.0

    ambient = 24.0 + 9.0 * np.clip(np.sin((hours - 8.5) * np.pi / 14.0), -0.4, 1.0) + rng.normal(0, 0.3, n_ticks)
    module_temp = ambient + irrad * 28.0 + rng.normal(0, 0.4, n_ticks)

    # Inject one realistic afternoon rain-drop cooling event (not a sensor fault).
    rain_idx = 18 * TICKS_PER_DAY + 54  # Day 19 13:30
    module_temp[rain_idx] = max(ambient[rain_idx] - 1.0, module_temp[rain_idx] - 18.0)

    weather_sensor_id = "HmiyD2TTLFNqkNe" if plant_id == 4135001 else "iq8k7ZNt4Mwm3w0"
    spec = PLANT_SPECS[plant_id]
    weather_df = pd.DataFrame(
        {
            "DATE_TIME": [ts.strftime(spec.weather_dt_format) for ts in timestamps],
            "PLANT_ID": plant_id,
            "SOURCE_KEY": weather_sensor_id,
            "AMBIENT_TEMPERATURE": np.round(ambient, 6),
            "MODULE_TEMPERATURE": np.round(module_temp, 6),
            "IRRADIATION": np.round(irrad, 6),
        }
    )

    inverters = _make_inverter_ids(plant_id)
    dc_scale = 10.0 if plant_id == 4135001 else 1.0
    gen_rows: list[pd.DataFrame] = []

    for idx, inv_id in enumerate(inverters):
        base_gain = rng.uniform(1180.0, 1280.0)
        eff = rng.uniform(0.965, 0.985)
        # Gradual degradation on known underperformers starting after Day 10.
        degrad = np.ones(n_ticks)
        if inv_id == UNDERPERFORMER_INVERTERS[0]:
            mask = days >= 12
            degrad[mask] = np.clip(1.0 - 0.012 * (days[mask] - 12), 0.72, 1.0)
        elif inv_id == UNDERPERFORMER_INVERTERS[1]:
            mask = days >= 16
            degrad[mask] = np.clip(1.0 - 0.016 * (days[mask] - 16), 0.68, 1.0)

        thermal_factor = 1.0 - 0.0038 * np.maximum(module_temp - 25.0, 0.0)
        dc_true = np.maximum(0.0, irrad * base_gain * thermal_factor * degrad + rng.normal(0, 6.0, n_ticks))
        dc_true[irrad <= 0.0] = 0.0
        ac_true = np.maximum(0.0, dc_true * eff + rng.normal(0, 2.0, n_ticks))
        ac_true[dc_true <= 0.0] = 0.0

        # Small synthetic ramp spikes where raw AC slightly exceeds DC to mirror real data.
        ramp_idx = np.where((irrad > 0.01) & (irrad < 0.08))[0][:1]
        if len(ramp_idx) and idx < 2:
            ac_true[ramp_idx[0]] = dc_true[ramp_idx[0]] * 1.05

        day_bucket = np.arange(n_ticks) // TICKS_PER_DAY
        tick_kwh = ac_true * 0.25
        daily_yield = pd.Series(tick_kwh).groupby(day_bucket).cumsum().to_numpy()
        total_yield = (1_500_000.0 + idx * 100_000.0) + np.cumsum(tick_kwh)

        inv_df = pd.DataFrame(
            {
                "DATE_TIME": [ts.strftime(spec.gen_dt_format) for ts in timestamps],
                "PLANT_ID": plant_id,
                "SOURCE_KEY": inv_id,
                "DC_POWER": np.round(dc_true * dc_scale, 4),
                "AC_POWER": np.round(ac_true, 4),
                "DAILY_YIELD": np.round(daily_yield, 4),
                "TOTAL_YIELD": np.round(total_yield, 4),
            }
        )
        gen_rows.append(inv_df)

    gen_df = pd.concat(gen_rows, ignore_index=True)

    # Plant 2 stress fleet includes realistic missing inverter-ticks.
    if plant_id == 4136001:
        drop_mask = rng.random(len(gen_df)) < 0.04
        gen_df = gen_df.loc[~drop_mask].reset_index(drop=True)

    return gen_df, weather_df


def generate_sample_data(output_dir: Path | str = DATA_RAW_DIR, force: bool = False) -> list[Path]:
    """Generate synthetic Plant 1 and Plant 2 CSVs when missing or force=True."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for offset, spec in enumerate(PLANT_SPECS.values()):
        gen_path = out_path / spec.gen_file
        weather_path = out_path / spec.weather_file
        if not force and gen_path.exists() and weather_path.exists():
            continue
        gen_df, weather_df = _generate_plant_frames(spec.plant_id, seed=42 + offset)
        gen_df.to_csv(gen_path, index=False)
        weather_df.to_csv(weather_path, index=False)
        written.extend([gen_path, weather_path])

    return written


def has_any_csv(data_dir: Path | str = DATA_RAW_DIR) -> bool:
    """Return True if data_dir contains at least one CSV file."""
    path = Path(data_dir)
    return path.exists() and any(path.glob("*.csv"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic Kaggle-format solar CSVs.")
    parser.add_argument("--output-dir", type=Path, default=DATA_RAW_DIR)
    parser.add_argument("--force", action="store_true", help="Overwrite existing CSV files.")
    args = parser.parse_args()

    if not args.force and has_any_csv(args.output_dir):
        print(f"Skipping generation: CSV files already exist in {args.output_dir}.")
        return

    written = generate_sample_data(args.output_dir, force=args.force)
    print(f"Generated {len(written)} synthetic CSV file(s) in {args.output_dir}:")
    for p in written:
        print(f"  - {p.name}")


if __name__ == "__main__":
    main()
