"""Phase 3 verification suite: Fault Injector, Bootstrap RUL & Evaluator."""

from __future__ import annotations

import numpy as np
import pytest

from src.config import PRIMARY_PLANT_ID, STRESS_PLANT_ID, TRAIN_TICK_COUNT
from src.data_loader import load_plant_data
from src.evaluator import run_chronological_benchmark
from src.fault_injector import (
    FAULT_BREAK_TEMP_SENSOR,
    FAULT_CLOUD_PASS,
    FAULT_INVERTER_OVERHEAT,
    FAULT_PANEL_SOILING,
    FaultInjector,
)
from src.rul_forecaster import BootstrapRULForecaster


@pytest.fixture(scope="module")
def plant1_ds():
    return load_plant_data(PRIMARY_PLANT_ID)


@pytest.fixture(scope="module")
def plant2_ds():
    return load_plant_data(STRESS_PLANT_ID)


class TestFaultInjector:
    def test_four_fault_modes_mutate_physics_and_isolate_ground_truth(self, plant1_ds):
        base = plant1_ds.df[plant1_ds.df["tick_idx"] == TRAIN_TICK_COUNT + 60].copy()
        base["IRRADIATION"] = 0.85
        base["DC_POWER"] = 1000.0
        base["AC_POWER"] = 975.0
        base["conv_eff"] = 0.975
        base["INVERTER_MODULE_TEMP"] = 50.0
        base["MODULE_TEMPERATURE"] = 48.0
        inv = plant1_ds.inverters[0]
        tk = int(base["tick_idx"].iloc[0])

        # Cloud Pass: fleet-wide proportional drop
        inj_c = FaultInjector()
        inj_c.schedule_fault(FAULT_CLOUD_PASS, tk, 4, irrad_multiplier=0.4)
        out_c = inj_c.apply_to_tick(base)
        assert np.allclose(out_c["IRRADIATION"], 0.34)
        assert np.allclose(out_c["DC_POWER"], 400.0)
        assert inj_c.ground_truth_log.events[0].expected_root_cause == "NONE"

        # Panel Soiling: DC & AC drop proportionally (nominal conv_eff)
        inj_s = FaultInjector()
        inj_s.schedule_fault(FAULT_PANEL_SOILING, tk, 4, inverter_id=inv, dc_multiplier=0.6)
        out_s = inj_s.apply_to_tick(base).set_index("SOURCE_KEY")
        assert out_s.loc[inv, "DC_POWER"] == pytest.approx(600.0)
        assert out_s.loc[inv, "AC_POWER"] == pytest.approx(585.0)
        assert inj_s.ground_truth_log.events[0].expected_root_cause == "PV_Strings"

        # Inverter Overheat: bounded temp rise (< 95°C) + conv_eff drop
        inj_h = FaultInjector()
        inj_h.schedule_fault(FAULT_INVERTER_OVERHEAT, tk, 4, inverter_id=inv, temp_rise_c=16.0, ac_eff_drop=0.1)
        out_h = inj_h.apply_to_tick(base).set_index("SOURCE_KEY")
        assert 55.0 < out_h.loc[inv, "INVERTER_MODULE_TEMP"] < 95.0
        assert out_h.loc[inv, "conv_eff"] < 0.94
        assert inj_h.ground_truth_log.events[0].expected_root_cause == "Inverter_Core"

        # Break Temp Sensor: extreme spike
        inj_b = FaultInjector()
        inj_b.schedule_fault(FAULT_BREAK_TEMP_SENSOR, tk, 4, inverter_id=inv, mode="spike", spike_value_c=135.0)
        out_b = inj_b.apply_to_tick(base).set_index("SOURCE_KEY")
        assert out_b.loc[inv, "INVERTER_MODULE_TEMP"] == 135.0
        assert inj_b.ground_truth_log.events[0].expected_sensor_status == "SENSOR_FAULT"


class TestBootstrapRULForecaster:
    def test_degrading_curve_ci_ordering_and_reproducibility(self):
        f1 = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)
        f2 = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)
        inv = "INV_DEG"
        for i in range(16):
            day = i * 0.25
            h = 98.0 - 2.0 * day + (0.2 if i % 2 == 0 else -0.2)
            f1.record_sample(inv, day, h)
            f2.record_sample(inv, day, h)

        fc1 = f1.forecast(inv)
        fc2 = f2.forecast(inv)
        assert fc1.rul_days_point == fc2.rul_days_point
        assert fc1.rul_ci_low_90 <= fc1.rul_days_point <= fc1.rul_ci_high_90
        assert 0.0 < fc1.rul_days_point < 10.0
        assert 0.0 <= fc1.p_fail_7d <= 1.0
        assert len(fc1.trajectory_days) == len(fc1.trajectory_median) == len(fc1.trajectory_p5) == len(fc1.trajectory_p95)
        assert fc1.p_fail_7d > 0.5

    def test_rul_frozen_blocks_corrupted_history_and_decay(self):
        fc_engine = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)
        inv = "INV_FREEZE"
        for i in range(10):
            fc_engine.record_sample(inv, i * 0.25, 96.0 - 0.5 * i * 0.25, rul_frozen=False)
        before = fc_engine.forecast(inv, rul_frozen=False)

        # Feed corrupted low health with rul_frozen=True -> MUST ignore & preserve forecast.
        fc_engine.record_sample(inv, 3.0, 10.0, rul_frozen=True)
        frozen = fc_engine.forecast(inv, rul_frozen=True)
        assert frozen.rul_frozen is True
        assert frozen.health_index == before.health_index
        assert frozen.rul_days_point == before.rul_days_point
        assert frozen.status_note == "FROZEN_SENSOR_GUARD"

        # Unfreezing should still match pre-freeze sample count & health.
        after = fc_engine.forecast(inv, rul_frozen=False)
        assert after.n_samples == before.n_samples
        assert after.health_index == before.health_index

    def test_healthy_inverter_has_low_7d_failure_risk(self):
        fc_engine = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)
        for i in range(12):
            fc_engine.record_sample("INV_OK", i * 0.25, 99.0)
        fc = fc_engine.forecast("INV_OK")
        assert fc.p_fail_7d == 0.0
        assert fc.rul_days_point == 60.0
        assert fc.status_note == "STABLE"


class TestZeroLeakageEvaluator:
    def test_end_to_end_chronological_benchmark(self, plant1_ds, plant2_ds):
        report = run_chronological_benchmark(plant1_ds, plant2_ds)
        assert report.rain_drop_false_spikes_p1 == 0
        assert report.rain_drop_false_spikes_p2 == 0
        assert report.cloud_fa_rate == 0.0
        assert report.cloud_false_alarms == 0
        assert report.naive_scada_cloud_alarms > 0
        assert report.sensor_guard_catch_rate == 1.0
        assert report.f1 >= 0.85
        assert report.root_cause_accuracy >= 0.85
        assert report.baseline_r2 >= 0.90
        assert report.rul_mae_days < 2.0
        assert report.lead_time_days > 0.0
        assert report.plant2_smoke_check["passed"] is True
        md = report.to_markdown()
        assert "Zero-Leakage Chronological Benchmark" in md
