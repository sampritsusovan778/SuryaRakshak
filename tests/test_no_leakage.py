"""Automated zero-leakage verification suite (REQ-INJ-02, C5)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from src.anomaly_engine import HybridAnomalyEngine
from src.config import PRIMARY_PLANT_ID, TRAIN_TICK_COUNT
from src.data_loader import load_plant_data
from src.fault_injector import (
    FAULT_BREAK_TEMP_SENSOR,
    FAULT_CLOUD_PASS,
    FAULT_INVERTER_OVERHEAT,
    FAULT_PANEL_SOILING,
    FaultInjector,
)
from src.naive_scada import NaiveSCADACounter
from src.rul_forecaster import BootstrapRULForecaster
from src.sensor_guard import SensorIntegrityGuard

SRC_DIR = Path(__file__).resolve().parent.parent / "src"

ISOLATED_MODULES = (
    "config.py",
    "data_loader.py",
    "twin_state.py",
    "replayer.py",
    "sensor_guard.py",
    "anomaly_engine.py",
    "naive_scada.py",
    "rul_forecaster.py",
)

FORBIDDEN_TOKENS = ("fault_injector", "GroundTruthLog", "GroundTruthEvent", "ground_truth_log")
FORBIDDEN_PARAMS = ("ground_truth", "labels", "true_fault", "fault_type", "gt_log")


def test_no_detector_or_twin_imports_fault_injector_or_ground_truth():
    """Static AST + token audit proves zero coupling to FaultInjector / GroundTruthLog."""
    for fname in ISOLATED_MODULES:
        path = SRC_DIR / fname
        assert path.exists(), f"Missing expected module: {path}"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "fault_injector" not in alias.name, f"Forbidden import in {fname}: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert "fault_injector" not in mod, f"Forbidden import-from in {fname}: {mod}"

        for token in FORBIDDEN_TOKENS:
            assert token not in source, f"Forbidden leakage reference '{token}' found in {fname}"


def test_public_inference_signatures_reject_label_arguments():
    """Runtime signature audit confirms no label/ground-truth kwargs exist."""
    callables = [
        SensorIntegrityGuard.evaluate_tick,
        SensorIntegrityGuard.evaluate_dataframe,
        HybridAnomalyEngine.fit,
        HybridAnomalyEngine.score_tick,
        HybridAnomalyEngine.score_dataframe,
        NaiveSCADACounter.evaluate_tick,
        BootstrapRULForecaster.record_tick,
        BootstrapRULForecaster.forecast,
    ]
    for fn in callables:
        params = set(inspect.signature(fn).parameters.keys())
        overlap = params.intersection(FORBIDDEN_PARAMS)
        assert not overlap, f"{fn.__qualname__} accepts forbidden parameter(s): {overlap}"


def test_fault_injector_outputs_exact_raw_columns_only():
    """Injecting any of the 4 fault types leaks ZERO label columns."""
    ds = load_plant_data(PRIMARY_PLANT_ID)
    raw_tick = ds.df[ds.df["tick_idx"] == TRAIN_TICK_COUNT + 50].copy()
    orig_cols = list(raw_tick.columns)
    inv_id = ds.inverters[0]

    for fault_type in (
        FAULT_CLOUD_PASS,
        FAULT_PANEL_SOILING,
        FAULT_INVERTER_OVERHEAT,
        FAULT_BREAK_TEMP_SENSOR,
    ):
        inj = FaultInjector()
        kwargs = {"inverter_id": inv_id} if fault_type != FAULT_CLOUD_PASS else {}
        inj.schedule_fault(fault_type, start_tick=TRAIN_TICK_COUNT + 50, duration_ticks=4, **kwargs)
        corrupted = inj.apply_to_tick(raw_tick)
        assert list(corrupted.columns) == orig_cols
        assert len(inj.ground_truth_log.events) == 1
        assert "fault_type" not in corrupted.columns
        assert "expected_root_cause" not in corrupted.columns


def test_anomaly_engine_blocks_live_window_training_leakage():
    ds = load_plant_data(PRIMARY_PLANT_ID)
    guard = SensorIntegrityGuard()
    leaked_df = guard.evaluate_dataframe(ds.df[ds.df["tick_idx"] <= TRAIN_TICK_COUNT + 10])
    with pytest.raises(ValueError, match="Temporal leakage blocked"):
        HybridAnomalyEngine().fit(leaked_df)
