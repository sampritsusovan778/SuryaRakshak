"""Phase 1 verification suite: Data Loader, Twin State, NetworkX Graph & Replayer."""

from __future__ import annotations

import networkx as nx
import pandas as pd
import pytest

from scripts.generate_sample_data import generate_sample_data
from src.config import (
    LIVE_START_TICK,
    PRIMARY_PLANT_ID,
    STRESS_PLANT_ID,
    SUBSYSTEM_NAMES,
    TICKS_PER_DAY,
    TICKS_PER_HOUR,
    TRAIN_TICK_COUNT,
    UNDERPERFORMER_INVERTERS,
)
from src.data_loader import ensure_data_available, load_plant_data
from src.replayer import ChronologicalReplayer
from src.twin_state import PlantTwinState, build_inverter_causal_graph


@pytest.fixture(scope="module")
def plant1_ds():
    return load_plant_data(PRIMARY_PLANT_ID)


@pytest.fixture(scope="module")
def plant2_ds():
    return load_plant_data(STRESS_PLANT_ID)


class TestDualPlantDataLoader:
    def test_plant1_schema_scale_and_clip(self, plant1_ds):
        m = plant1_ds.metadata
        assert m["source"] == "real_kaggle_csv"
        assert m["n_inverters"] == 22
        assert m["expected_ticks"] == 3264
        assert m["actual_gen_ticks"] == 3158
        assert m["missing_inverter_ticks"] == 3030
        assert m["dc_scale_factor"] == 10.0
        assert m["median_dc_ac_before"] > 5.0
        assert 0.9 < m["median_dc_ac_after"] < 1.15
        assert m["conv_eff_clipped_count"] == 18

        df = plant1_ds.df
        assert len(df) == 22 * 3264
        assert df.duplicated(subset=["DATE_TIME", "SOURCE_KEY"]).sum() == 0
        assert df["conv_eff"].dropna().between(0.0, 1.0).all()

    def test_plant2_schema_gaps_and_clip(self, plant2_ds):
        m = plant2_ds.metadata
        assert m["source"] == "real_kaggle_csv"
        assert m["n_inverters"] == 22
        assert m["expected_ticks"] == 3264
        assert m["missing_inverter_ticks"] == 4110
        assert m["dc_scale_factor"] == 1.0
        assert m["conv_eff_clipped_count"] == 18

        df = plant2_ds.df
        assert len(df) == 22 * 3264
        assert df["conv_eff"].dropna().between(0.0, 1.0).all()

    def test_missing_rows_preserve_nan_and_break_consecutive_flag(self, plant2_ds):
        df = plant2_ds.df
        missing = df[df["is_gen_missing"]]
        assert len(missing) == 4110
        assert missing["AC_POWER"].isna().all()
        assert missing["DC_POWER"].isna().all()
        assert (~missing["is_consecutive_gen"]).all()

        # Verify first observed row immediately after a missing row is NOT marked consecutive.
        df_sorted = df.sort_values(["SOURCE_KEY", "tick_idx"])
        prev_miss = df_sorted.groupby("SOURCE_KEY")["is_gen_missing"].shift(1, fill_value=False)
        after_gap = df_sorted[(~df_sorted["is_gen_missing"]) & prev_miss]
        assert not after_gap.empty
        assert (~after_gap["is_consecutive_gen"]).all()

    def test_synthesized_inverter_module_temp_varies_per_inverter(self, plant1_ds):
        df = plant1_ds.df
        midday = df[(df["day_idx"] == 12) & (df["IRRADIATION"] > 0.7)]
        assert not midday.empty
        assert midday["INVERTER_MODULE_TEMP"].notna().any()
        per_tick_spread = midday.groupby("tick_idx")["INVERTER_MODULE_TEMP"].std().dropna()
        assert (per_tick_spread > 0.1).all()

        # Missing weather rows stay NaN in proxy temp (no fabricated values across gaps).
        weather_gap = df[df["is_weather_missing"]]
        assert not weather_gap.empty
        assert weather_gap["INVERTER_MODULE_TEMP"].isna().all()

    def test_real_rain_drop_preserved_in_weather(self, plant1_ds, plant2_ds):
        for ds, expected_min_drop in [(plant1_ds, -20.57), (plant2_ds, -21.72)]:
            w = (
                ds.df[["tick_idx", "MODULE_TEMPERATURE", "is_consecutive_weather"]]
                .drop_duplicates("tick_idx")
                .sort_values("tick_idx")
            )
            deltas = w["MODULE_TEMPERATURE"].diff().where(w["is_consecutive_weather"])
            assert deltas.min() == pytest.approx(expected_min_drop, abs=0.05)

    def test_time_machine_targets_present_for_plant1(self, plant1_ds):
        for inv_id in UNDERPERFORMER_INVERTERS:
            key = f"underperformer_{inv_id}"
            assert key in plant1_ds.time_machine_events
            ev = plant1_ds.time_machine_events[key]
            assert ev["tick_idx"] >= LIVE_START_TICK
            assert ev["inverter_id"] == inv_id
            assert ev["peer_ratio"] < 1.0

    def test_synthetic_fallback_only_when_empty(self, tmp_path):
        empty_dir = tmp_path / "empty_raw"
        empty_dir.mkdir()
        generated = ensure_data_available(empty_dir)
        assert generated is True
        csv_files = list(empty_dir.glob("*.csv"))
        assert len(csv_files) == 4

        # Second call MUST NOT regenerate or overwrite existing files.
        mtimes_before = {p.name: p.stat().st_mtime_ns for p in csv_files}
        assert ensure_data_available(empty_dir) is False
        assert generate_sample_data(empty_dir, force=False) == []
        mtimes_after = {p.name: p.stat().st_mtime_ns for p in csv_files}
        assert mtimes_before == mtimes_after

        # Synthetic data loads cleanly through the exact same pipeline.
        syn_ds = load_plant_data(PRIMARY_PLANT_ID, data_dir=empty_dir, auto_generate_if_empty=False)
        assert syn_ds.metadata["n_inverters"] == 22
        assert syn_ds.metadata["dc_scale_factor"] == 10.0


class TestTwinStateAndCausalGraph:
    def test_causal_graph_is_valid_dag(self):
        g = build_inverter_causal_graph("TEST_INV")
        assert isinstance(g, nx.DiGraph)
        assert nx.is_directed_acyclic_graph(g)
        for sub in SUBSYSTEM_NAMES:
            assert sub in g.nodes
        assert "Grid_AC_Output" in g.nodes
        assert set(SUBSYSTEM_NAMES).issubset(set(nx.ancestors(g, "Grid_AC_Output")))

    def test_plant_twin_state_update_and_clone_isolation(self, plant1_ds):
        twin = PlantTwinState(plant_id=plant1_ds.plant_id, inverter_ids=plant1_ds.inverters)
        assert len(twin.inverters) == 22
        for inv in twin.inverters.values():
            assert set(inv.subsystems.keys()) == set(SUBSYSTEM_NAMES)
            assert nx.is_directed_acyclic_graph(inv.causal_graph)

        tick_df = plant1_ds.df[plant1_ds.df["tick_idx"] == LIVE_START_TICK]
        twin.update_from_tick(tick_df)
        assert twin.current_tick_idx == LIVE_START_TICK
        snap = twin.get_fleet_snapshot_df()
        assert len(snap) == 22

        cloned = twin.clone()
        sample_id = plant1_ds.inverters[0]
        cloned.get_inverter(sample_id).subsystems["PV_Strings"].apply_update(health_score=45.0)
        cloned.get_inverter(sample_id).recompute_health_index()

        # Original live twin MUST remain untouched.
        assert twin.get_inverter(sample_id).subsystems["PV_Strings"].health_score == 100.0
        assert cloned.get_inverter(sample_id).subsystems["PV_Strings"].health_score == 45.0
        assert cloned.get_inverter(sample_id).health_index < 100.0


class TestChronologicalReplayer:
    def test_strict_train_live_split(self, plant1_ds):
        replayer = ChronologicalReplayer(plant1_ds)
        train_df = replayer.get_train_df()
        live_df = replayer.get_live_df()
        assert train_df["tick_idx"].nunique() == TRAIN_TICK_COUNT == 960
        assert live_df["tick_idx"].nunique() == 3264 - 960 == 2304
        assert train_df["DATE_TIME"].max() < live_df["DATE_TIME"].min()
        assert replayer.current_tick == LIVE_START_TICK
        assert replayer.current_day == 11

    def test_playback_controls_and_fast_forward(self, plant1_ds):
        replayer = ChronologicalReplayer(plant1_ds)
        replayer.play()
        assert replayer.is_playing is True
        assert replayer.advance_if_playing() is True
        assert replayer.current_tick == LIVE_START_TICK + 1

        replayer.pause()
        assert replayer.is_playing is False
        assert replayer.advance_if_playing() is False
        assert replayer.current_tick == LIVE_START_TICK + 1

        replayer.fast_forward_preset("+6h")
        assert replayer.current_tick == LIVE_START_TICK + 1 + 6 * TICKS_PER_HOUR

        replayer.fast_forward_preset("+1d")
        assert replayer.current_tick == LIVE_START_TICK + 1 + 6 * TICKS_PER_HOUR + TICKS_PER_DAY

        replayer.fast_forward_preset("+5d")
        assert (
            replayer.current_tick
            == LIVE_START_TICK + 1 + 6 * TICKS_PER_HOUR + 6 * TICKS_PER_DAY
        )

        replayer.reset(to_live_start=True)
        assert replayer.current_tick == LIVE_START_TICK
        assert replayer.is_playing is False

    def test_time_machine_jumps_and_zero_lookahead(self, plant1_ds):
        replayer = ChronologicalReplayer(plant1_ds)
        for inv_id in UNDERPERFORMER_INVERTERS:
            ev = replayer.jump_to_event(f"underperformer_{inv_id}")
            assert replayer.current_tick == ev["tick_idx"]
            hist = replayer.get_history_df(inverter_id=inv_id, window_ticks=96)
            assert not hist.empty
            assert hist["DATE_TIME"].max() <= replayer.current_timestamp
            assert hist["tick_idx"].max() <= replayer.current_tick

        # Confirm jump to end clamps cleanly and stops playing.
        replayer.play()
        replayer.fast_forward(days=100)
        assert replayer.is_at_end is True
        assert replayer.is_playing is False
