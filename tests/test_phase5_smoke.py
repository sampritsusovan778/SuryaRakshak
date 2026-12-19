"""Phase 5 smoke verification: Plotly charts, presets & Streamlit AppTest render."""

from __future__ import annotations

from pathlib import Path

import plotly.graph_objects as go
import pytest
from streamlit.testing.v1 import AppTest

from app.charts import (
    build_alarm_comparison_figure,
    build_causal_dag_figure,
    build_dc_tracking_figure,
    build_rul_band_figure,
    build_what_if_figure,
)
from src.config import PRIMARY_PLANT_ID, TRAIN_TICK_COUNT
from src.data_loader import load_plant_data
from src.rul_forecaster import BootstrapRULForecaster
from src.twin_state import PlantTwinState
from src.what_if_simulator import WhatIfParams, WhatIfSimulator


def test_plotly_chart_builders_return_valid_figures():
    ids = [f"INV_{i:02d}" for i in range(22)]
    twin = PlantTwinState(PRIMARY_PLANT_ID, ids)
    inv = twin.get_inverter("INV_00")
    inv.root_cause = "Inverter_Core"
    inv.subsystems["Inverter_Core"].apply_update(health_score=70.0)
    inv.recompute_health_index()

    dag_fig = build_causal_dag_figure(inv)
    assert isinstance(dag_fig, go.Figure)
    assert len(dag_fig.data) >= 2

    fc_engine = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)
    for i in range(10):
        fc_engine.record_sample("INV_00", i * 0.25, 94.0 - 1.5 * i * 0.25)
    fc = fc_engine.forecast("INV_00")
    rul_fig = build_rul_band_figure(fc)
    assert isinstance(rul_fig, go.Figure)
    assert len(rul_fig.data) == 3

    sim_res = WhatIfSimulator().simulate(twin, "INV_00", fc, WhatIfParams(ambient_temp_delta_c=5.0))
    wi_fig = build_what_if_figure(sim_res)
    assert isinstance(wi_fig, go.Figure)
    assert len(wi_fig.data) == 3

    alarm_fig = build_alarm_comparison_figure(69, 45, 16, 0)
    assert isinstance(alarm_fig, go.Figure)
    assert len(alarm_fig.data) == 2

    ds = load_plant_data(PRIMARY_PLANT_ID)
    hist = ds.df[(ds.df["tick_idx"] >= TRAIN_TICK_COUNT) & (ds.df["tick_idx"] < TRAIN_TICK_COUNT + 10)]
    dc_fig = build_dc_tracking_figure(hist, ds.inverters[0])
    assert isinstance(dc_fig, go.Figure)
    assert len(dc_fig.data) >= 1


def test_streamlit_dashboard_renders_without_exception():
    """Headless AppTest verifies dashboard boots, builds all 4 tabs, and handles preset clicks."""
    dashboard_path = Path(__file__).resolve().parent.parent / "app" / "dashboard.py"
    at = AppTest.from_file(str(dashboard_path), default_timeout=60)
    at.run()
    assert not at.exception, f"Dashboard raised exception on boot: {at.exception}"
    assert len(at.tabs) == 4
    assert len(at.metric) >= 5

    # Click Stage Demo Preset 2 (Cloud Pass) and confirm zero exceptions.
    cloud_btn = next((b for b in at.button if "2. Cloud Pass" in b.label), None)
    assert cloud_btn is not None
    cloud_btn.click().run()
    assert not at.exception, f"Cloud Pass preset raised exception: {at.exception}"

    # Click Stage Demo Preset 5 (Break Sensor) and confirm zero exceptions.
    sensor_btn = next((b for b in at.button if "5. Break Sensor" in b.label), None)
    assert sensor_btn is not None
    sensor_btn.click().run()
    assert not at.exception, f"Break Sensor preset raised exception: {at.exception}"
