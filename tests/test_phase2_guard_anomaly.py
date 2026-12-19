"""Phase 2 verification suite: Sensor Guard, Hybrid Anomaly Engine & Naive SCADA."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.anomaly_engine import HybridAnomalyEngine
from src.config import (
    HEALTH_STATUS_COMM_DROPOUT,
    HEALTH_STATUS_SENSOR_FAULT,
    LIVE_START_TICK,
    PRIMARY_PLANT_ID,
    STRESS_PLANT_ID,
    TRAIN_TICK_COUNT,
)
from src.data_loader import load_plant_data
from src.naive_scada import NaiveSCADACounter
from src.sensor_guard import SENSOR_STATUS_OK, SensorIntegrityGuard
from src.twin_state import PlantTwinState


@pytest.fixture(scope="module")
def plant1_ds():
    return load_plant_data(PRIMARY_PLANT_ID)


@pytest.fixture(scope="module")
def plant2_ds():
    return load_plant_data(STRESS_PLANT_ID)


@pytest.fixture(scope="module")
def plant1_guard_and_engine(plant1_ds):
    guard = SensorIntegrityGuard()
    train_raw = plant1_ds.df[plant1_ds.df["tick_idx"] < TRAIN_TICK_COUNT]
    train_clean = guard.evaluate_dataframe(train_raw, reset_state=True)
    engine = HybridAnomalyEngine().fit(train_clean)
    return guard, engine, train_clean


def _make_tick_from_base(
    base_tick: pd.DataFrame, tick_idx: int, ts: str = "2020-05-26 12:00:00"
) -> pd.DataFrame:
    t = base_tick.copy()
    t["tick_idx"] = tick_idx
    t["DATE_TIME"] = pd.Timestamp(ts)
    t["day_idx"] = (tick_idx // 96) + 1
    t["is_train"] = False
    t["is_gen_missing"] = False
    t["is_weather_missing"] = False
    t["is_consecutive_gen"] = True
    t["is_consecutive_weather"] = True
    t["IRRADIATION"] = 0.85
    t["AMBIENT_TEMPERATURE"] = 30.0
    t["MODULE_TEMPERATURE"] = 50.0
    t["INVERTER_MODULE_TEMP"] = 52.0
    t["DC_POWER"] = 1000.0
    t["AC_POWER"] = 975.0
    t["conv_eff"] = 0.975
    t["peer_dc_median"] = 1000.0
    t["peer_ac_median"] = 975.0
    t["peer_ratio_ac"] = 1.0
    return t


class TestSensorIntegrityGuard:
    def test_real_rain_drops_do_not_false_fire_on_both_plants(self, plant1_ds, plant2_ds):
        for ds in (plant1_ds, plant2_ds):
            guard = SensorIntegrityGuard()
            cleaned = guard.evaluate_dataframe(ds.df, reset_state=True)
            temp_spikes = cleaned[
                cleaned["sensor_fault_reason"].isin(["TEMP_SPIKE", "WEATHER_TEMP_SPIKE"])
            ]
            assert len(temp_spikes) == 0, (
                f"Plant {ds.plant_id} triggered false rain-drop spikes:\n"
                f"{temp_spikes[['DATE_TIME','SOURCE_KEY','sensor_fault_reason']].head()}"
            )

    def test_catches_ghost_power_spike_oob_and_comm_dropout(self, plant1_ds):
        base = plant1_ds.df[plant1_ds.df["tick_idx"] == LIVE_START_TICK].copy()
        guard = SensorIntegrityGuard()
        inv0, inv1, inv2, inv3 = plant1_ds.inverters[:4]

        # Tick 1000: night ghost power + temp out of range + comm dropout
        t0 = _make_tick_from_base(base, 1000, "2020-05-25 10:00:00")
        t0["IRRADIATION"] = 0.0
        t0["DC_POWER"] = 0.0
        t0["AC_POWER"] = 0.0
        t0.loc[t0["SOURCE_KEY"] == inv0, "DC_POWER"] = 120.0
        t0.loc[t0["SOURCE_KEY"] == inv1, "INVERTER_MODULE_TEMP"] = 135.0
        t0.loc[t0["SOURCE_KEY"] == inv2, "is_gen_missing"] = True
        t0.loc[t0["SOURCE_KEY"] == inv2, ["DC_POWER", "AC_POWER"]] = np.nan
        r0 = guard.evaluate_tick(t0).set_index("SOURCE_KEY")

        assert r0.loc[inv0, "sensor_status"] == HEALTH_STATUS_SENSOR_FAULT
        assert r0.loc[inv0, "sensor_fault_reason"] == "NIGHT_GHOST_POWER"
        assert bool(r0.loc[inv0, "rul_frozen"]) is True
        assert r0.loc[inv0, "DC_POWER_CLEAN"] == 0.0
        assert r0.loc[inv0, "DC_POWER"] == 120.0  # raw telemetry unmutated!

        assert r0.loc[inv1, "sensor_status"] == HEALTH_STATUS_SENSOR_FAULT
        assert r0.loc[inv1, "sensor_fault_reason"] == "TEMP_OUT_OF_RANGE"
        assert np.isfinite(r0.loc[inv1, "INVERTER_MODULE_TEMP_CLEAN"])

        assert r0.loc[inv2, "sensor_status"] == HEALTH_STATUS_COMM_DROPOUT
        assert bool(r0.loc[inv2, "rul_frozen"]) is True
        assert np.isfinite(r0.loc[inv2, "DC_POWER_CLEAN"])

        # Tick 1001: sudden >25°C single-tick spike on inv3 (52 -> 85 = +33°C)
        t1 = _make_tick_from_base(base, 1001, "2020-05-25 10:15:00")
        t1.loc[t1["SOURCE_KEY"] == inv3, "INVERTER_MODULE_TEMP"] = 85.0
        r1 = guard.evaluate_tick(t1).set_index("SOURCE_KEY")
        assert r1.loc[inv3, "sensor_status"] == HEALTH_STATUS_SENSOR_FAULT
        assert r1.loc[inv3, "sensor_fault_reason"] == "TEMP_SPIKE"
        assert r1.loc[inv3, "INVERTER_MODULE_TEMP_CLEAN"] == pytest.approx(52.0, abs=0.5)

    def test_flatline_detection_respects_gaps_and_ignores_zero_outages(self, plant1_ds):
        base = plant1_ds.df[plant1_ds.df["tick_idx"] == LIVE_START_TICK].copy()
        guard = SensorIntegrityGuard()
        inv_temp, inv_dc, inv_zero, inv_gap = plant1_ds.inverters[:4]

        results = []
        for i in range(5):
            t = _make_tick_from_base(base, 1100 + i, f"2020-05-26 11:{15*i if i < 4 else 0:02d}:00")
            # Vary healthy temp slightly so other inverters aren't flatlined.
            t["INVERTER_MODULE_TEMP"] = 50.0 + i * 0.4
            t["DC_POWER"] = 980.0 + i * 12.0
            t["AC_POWER"] = t["DC_POWER"] * 0.975
            # inv_temp: stuck exact temp across consecutive ticks
            t.loc[t["SOURCE_KEY"] == inv_temp, "INVERTER_MODULE_TEMP"] = 51.2345
            # inv_dc: stuck non-zero DC across consecutive ticks
            t.loc[t["SOURCE_KEY"] == inv_dc, "DC_POWER"] = 777.0
            # inv_zero: real inverter outage (DC==0, AC==0) -> must NOT be a sensor flatline
            t.loc[t["SOURCE_KEY"] == inv_zero, ["DC_POWER", "AC_POWER"]] = 0.0
            # inv_gap: same temp but gap at i==2 resets flatline counter
            t.loc[t["SOURCE_KEY"] == inv_gap, "INVERTER_MODULE_TEMP"] = 52.0
            if i == 2:
                t.loc[t["SOURCE_KEY"] == inv_gap, "is_gen_missing"] = True
                t.loc[t["SOURCE_KEY"] == inv_gap, ["DC_POWER", "AC_POWER", "INVERTER_MODULE_TEMP"]] = np.nan
            results.append(guard.evaluate_tick(t).set_index("SOURCE_KEY"))

        # At 4th consecutive tick (i==3), flatlines MUST trigger.
        assert results[3].loc[inv_temp, "sensor_fault_reason"] == "FLATLINE_TEMP"
        assert results[3].loc[inv_dc, "sensor_fault_reason"] == "FLATLINE_DC"
        assert results[3].loc[inv_zero, "sensor_status"] == SENSOR_STATUS_OK
        # inv_gap had only 2 consecutive ticks after gap at i==4 -> still OK!
        assert results[4].loc[inv_gap, "sensor_status"] == SENSOR_STATUS_OK


class TestHybridAnomalyAndNaiveSCADA:
    def test_temporal_leakage_blocked_in_fit(self, plant1_ds):
        guard = SensorIntegrityGuard()
        bad_slice = plant1_ds.df[plant1_ds.df["tick_idx"] <= TRAIN_TICK_COUNT + 5]
        clean_bad = guard.evaluate_dataframe(bad_slice, reset_state=True)
        with pytest.raises(ValueError, match="Temporal leakage blocked"):
            HybridAnomalyEngine().fit(clean_bad)

    def test_plant1_days1_10_ridge_quality(self, plant1_guard_and_engine):
        _, engine, _ = plant1_guard_and_engine
        assert engine.fit_metrics["baseline_r2_train"] > 0.90
        assert engine.fit_metrics["baseline_rmse_train"] < 120.0
        assert 38.0 <= engine.fit_metrics["calibrated_noct_c"] <= 52.0

    def test_cloud_pass_suppressed_while_naive_scada_alarms(
        self, plant1_ds, plant1_guard_and_engine
    ):
        _, engine, _ = plant1_guard_and_engine
        guard = SensorIntegrityGuard()
        naive = NaiveSCADACounter()
        engine.reset_runtime_state()

        base = plant1_ds.df[plant1_ds.df["tick_idx"] == LIVE_START_TICK].copy()
        cloud_alerts = 0
        for i in range(6):
            t = _make_tick_from_base(base, 1200 + i, f"2020-05-27 12:{15*i if i < 4 else 0:02d}:00")
            # Uniform fleet-wide cloud dip: all 22 inverters drop to ~150 W together.
            t["IRRADIATION"] = 0.14 if i < 4 else 0.85
            t["DC_POWER"] = (155.0 + i * 2.0) if i < 4 else 1000.0
            t["AC_POWER"] = t["DC_POWER"] * 0.975
            t["MODULE_TEMPERATURE"] = 36.0 + i * 0.2
            t["INVERTER_MODULE_TEMP"] = 37.0 + i * 0.3
            clean = guard.evaluate_tick(t)
            scored = engine.score_tick(clean)
            naive.evaluate_tick(scored, is_cloud_event=bool(scored["is_cloud_event"].iloc[0]))
            cloud_alerts += int(scored["anomaly_alert"].sum())

        assert cloud_alerts == 0
        assert naive.cumulative_alarms > 20
        assert naive.cumulative_cloud_alarms > 0

    def test_three_tick_persistence_filter_and_root_cause_dag(
        self, plant1_ds, plant1_guard_and_engine
    ):
        _, engine, _ = plant1_guard_and_engine
        guard = SensorIntegrityGuard()
        twin = PlantTwinState(plant1_ds.plant_id, plant1_ds.inverters)
        engine.reset_runtime_state()

        base = plant1_ds.df[plant1_ds.df["tick_idx"] == LIVE_START_TICK].copy()
        inv_soil, inv_core, inv_glitch, inv_outage = plant1_ds.inverters[:4]

        tick_scores = []
        for i in range(4):
            t = _make_tick_from_base(base, 1300 + i, f"2020-05-28 13:{15*i:02d}:00")
            t["INVERTER_MODULE_TEMP"] = 51.0 + i * 0.3
            t["DC_POWER"] = 990.0 + i * 5.0
            t["AC_POWER"] = t["DC_POWER"] * 0.975

            # inv_soil: DC drops 40% with nominal conv_eff & normal temp -> PV_Strings
            t.loc[t["SOURCE_KEY"] == inv_soil, "DC_POWER"] = 580.0 + i * 3.0
            t.loc[t["SOURCE_KEY"] == inv_soil, "AC_POWER"] = (580.0 + i * 3.0) * 0.975

            # inv_core: DC nominal, AC lags badly + elevated thermal residual -> Inverter_Core
            t.loc[t["SOURCE_KEY"] == inv_core, "AC_POWER"] = 780.0 + i * 2.0
            t.loc[t["SOURCE_KEY"] == inv_core, "INVERTER_MODULE_TEMP"] = 67.0 + i * 0.5

            # inv_outage: hard zero output -> DC_Bus_MPPT
            t.loc[t["SOURCE_KEY"] == inv_outage, ["DC_POWER", "AC_POWER"]] = 0.0

            # inv_glitch: only 2 ticks of dip -> must NOT raise alert!
            if i < 2:
                t.loc[t["SOURCE_KEY"] == inv_glitch, "DC_POWER"] = 550.0
                t.loc[t["SOURCE_KEY"] == inv_glitch, "AC_POWER"] = 536.0

            clean = guard.evaluate_tick(t)
            scored = engine.score_tick(clean)
            twin.update_from_tick(t)
            engine.apply_to_twin(twin, scored)
            tick_scores.append(scored.set_index("SOURCE_KEY"))

        # Ticks 1 & 2 suppressed by 3-tick persistence filter.
        assert bool(tick_scores[0].loc[inv_soil, "anomaly_alert"]) is False
        assert bool(tick_scores[1].loc[inv_soil, "anomaly_alert"]) is False
        # Tick 3 triggers with accurate root causes!
        assert bool(tick_scores[2].loc[inv_soil, "anomaly_alert"]) is True
        assert tick_scores[2].loc[inv_soil, "root_cause"] == "PV_Strings"

        assert bool(tick_scores[2].loc[inv_core, "anomaly_alert"]) is True
        assert tick_scores[2].loc[inv_core, "root_cause"] == "Inverter_Core"

        assert bool(tick_scores[2].loc[inv_outage, "anomaly_alert"]) is True
        assert tick_scores[2].loc[inv_outage, "root_cause"] == "DC_Bus_MPPT"

        # 2-tick glitch never alerts!
        assert all(not bool(ts.loc[inv_glitch, "anomaly_alert"]) for ts in tick_scores)

        # Twin causal DAG updated with root causes & lowered subsystem health.
        soil_twin = twin.get_inverter(inv_soil)
        core_twin = twin.get_inverter(inv_core)
        assert soil_twin.root_cause == "PV_Strings"
        assert soil_twin.subsystems["PV_Strings"].health_score < 100.0
        assert soil_twin.causal_graph.nodes["PV_Strings"]["health_score"] < 100.0
        assert core_twin.root_cause == "Inverter_Core"
        assert core_twin.subsystems["Inverter_Core"].health_score < 100.0
        assert core_twin.causal_graph.nodes["Inverter_Core"]["health_score"] < 100.0
