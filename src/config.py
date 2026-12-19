"""Central configuration and domain constants for InfraRakshak-Solar."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_RAW_DIR = PROJECT_ROOT / "data" / "raw"

FREQ = "15min"
TICK_SECONDS = 900
TICKS_PER_HOUR = 4
TICKS_PER_DAY = 96

# Strict chronological split: Days 1-10 train, Days 11-34 live replay.
TRAIN_DAYS = 10
TRAIN_TICK_COUNT = TRAIN_DAYS * TICKS_PER_DAY  # 960 ticks (0..959)
LIVE_START_TICK = TRAIN_TICK_COUNT  # tick 960 = Day 11 00:00

# Data normalization & physics constants.
DC_SCALE_RATIO_THRESHOLD = 5.0
DC_SCALE_MIN_AC_POWER = 50.0
DAYLIGHT_IRRAD_THRESHOLD = 0.05
EFF_CLIP_MIN = 0.0
EFF_CLIP_MAX = 1.0
NOCT_DEFAULT_C = 45.0

# Digital twin subsystem topology (4 subsystems per inverter).
SUBSYSTEM_NAMES: tuple[str, ...] = (
    "PV_Strings",
    "DC_Bus_MPPT",
    "Inverter_Core",
    "Cooling_Thermal",
)

HEALTH_STATUS_HEALTHY = "HEALTHY"
HEALTH_STATUS_WARNING = "WARNING"
HEALTH_STATUS_DEGRADED = "DEGRADED"
HEALTH_STATUS_CRITICAL = "CRITICAL"
HEALTH_STATUS_SENSOR_FAULT = "SENSOR_FAULT"
HEALTH_STATUS_COMM_DROPOUT = "COMM_DROPOUT"

# Known Plant 1 historical underperformers for Time Machine jumps.
UNDERPERFORMER_INVERTERS: tuple[str, ...] = (
    "1BY6WEcLGh8j5v7",
    "bvBOhCH3iADSZry",
)

# Replay fast-forward presets (in ticks).
FF_PRESETS_TICKS: dict[str, int] = {
    "+6h": 6 * TICKS_PER_HOUR,
    "+1d": TICKS_PER_DAY,
    "+5d": 5 * TICKS_PER_DAY,
}


@dataclass(frozen=True)
class PlantSpec:
    """File and timestamp format specification for one solar plant."""

    plant_id: int
    name: str
    gen_file: str
    weather_file: str
    gen_dt_format: str
    weather_dt_format: str
    role: str


PLANT_SPECS: dict[int, PlantSpec] = {
    4135001: PlantSpec(
        plant_id=4135001,
        name="Plant 1 (Primary)",
        gen_file="Plant_1_Generation_Data.csv",
        weather_file="Plant_1_Weather_Sensor_Data.csv",
        gen_dt_format="%d-%m-%Y %H:%M",
        weather_dt_format="%Y-%m-%d %H:%M:%S",
        role="primary",
    ),
    4136001: PlantSpec(
        plant_id=4136001,
        name="Plant 2 (Cross-Plant Stress Fleet)",
        gen_file="Plant_2_Generation_Data.csv",
        weather_file="Plant_2_Weather_Sensor_Data.csv",
        gen_dt_format="%Y-%m-%d %H:%M:%S",
        weather_dt_format="%Y-%m-%d %H:%M:%S",
        role="stress",
    ),
}

PRIMARY_PLANT_ID = 4135001
STRESS_PLANT_ID = 4136001
