"""Phase 4 verification suite: What-If Optimizer, Crew Scheduler, 4-Agent Pipeline & Exports."""

from __future__ import annotations

import pytest

from src.agent_pipeline import (
    AGENT_ORDER,
    HITL_APPROVED,
    HITL_PENDING,
    HITL_REJECTED,
    approve_trace,
    reject_trace,
    run_four_agent_pipeline,
)
from src.crew_scheduler import CrewScheduler
from src.exporters import (
    scenarios_to_csv_bytes,
    schedule_to_csv_bytes,
    work_order_to_markdown,
)
from src.rul_forecaster import BootstrapRULForecaster
from src.twin_state import PlantTwinState
from src.what_if_simulator import (
    STRATEGY_CONTINUE,
    STRATEGY_DERATE,
    STRATEGY_SERVICE,
    ScenarioPinBoard,
    WhatIfParams,
    WhatIfSimulator,
)


def _sample_twin_and_rul():
    ids = [f"INV_{i:02d}" for i in range(22)]
    twin = PlantTwinState(4135001, ids)
    fc_engine = BootstrapRULForecaster(h_crit=80.0, n_bootstrap=200, random_state=42)

    # Make INV_00 degrading Inverter_Core, INV_01 soiled PV_Strings, rest healthy.
    inv0 = twin.get_inverter("INV_00")
    inv0.root_cause = "Inverter_Core"
    inv0.subsystems["Inverter_Core"].apply_update(health_score=64.0)
    inv0.subsystems["Cooling_Thermal"].apply_update(health_score=74.0)
    inv0.recompute_health_index()

    inv1 = twin.get_inverter("INV_01")
    inv1.root_cause = "PV_Strings"
    inv1.subsystems["PV_Strings"].apply_update(health_score=68.0)
    inv1.recompute_health_index()

    for i in range(12):
        d = i * 0.25
        fc_engine.record_sample("INV_00", d, 95.0 - 2.2 * d)
        fc_engine.record_sample("INV_01", d, 96.0 - 1.3 * d)
        for inv_id in ids[2:]:
            fc_engine.record_sample(inv_id, d, 99.0)

    forecasts = fc_engine.forecast_fleet(twin)
    return twin, forecasts


class TestWhatIfSimulator:
    def test_clone_immutability_and_three_strategies(self):
        twin, forecasts = _sample_twin_and_rul()
        snap_before = twin.get_fleet_snapshot_df()
        sim = WhatIfSimulator()
        res = sim.simulate(
            twin,
            "INV_00",
            rul_forecast=forecasts["INV_00"],
            params=WhatIfParams(ambient_temp_delta_c=6.0, cooling_efficiency_pct=70.0, label="Heatwave"),
        )
        snap_after = twin.get_fleet_snapshot_df()
        assert snap_before.equals(snap_after)
        assert set(res.strategies.keys()) == {STRATEGY_CONTINUE, STRATEGY_DERATE, STRATEGY_SERVICE}
        assert res.strategies[STRATEGY_DERATE].final_health > res.strategies[STRATEGY_CONTINUE].final_health
        assert res.strategies[STRATEGY_SERVICE].final_health > res.strategies[STRATEGY_DERATE].final_health
        assert res.recommended_strategy == STRATEGY_SERVICE
        assert res.strategies[STRATEGY_SERVICE].service_cost_inr == 8000.0
        assert res.strategies[STRATEGY_CONTINUE].emergency_risk_cost_inr == 45000.0

    def test_physics_monotonicity_under_stress(self):
        twin, forecasts = _sample_twin_and_rul()
        sim = WhatIfSimulator()
        mild = sim.simulate(twin, "INV_01", forecasts["INV_01"], WhatIfParams())
        harsh = sim.simulate(
            twin,
            "INV_01",
            forecasts["INV_01"],
            WhatIfParams(ambient_temp_delta_c=8.0, soiling_multiplier=2.5, cooling_efficiency_pct=60.0),
        )
        assert (
            harsh.strategies[STRATEGY_CONTINUE].total_cost_inr
            > mild.strategies[STRATEGY_CONTINUE].total_cost_inr
        )
        assert (
            harsh.strategies[STRATEGY_CONTINUE].energy_lost_kwh
            > mild.strategies[STRATEGY_CONTINUE].energy_lost_kwh
        )

    def test_pin_board_caps_at_three_scenarios(self):
        twin, forecasts = _sample_twin_and_rul()
        sim = WhatIfSimulator()
        board = ScenarioPinBoard(max_pins=3)
        for idx, delta_t in enumerate((0.0, 3.0, 6.0, 10.0), start=1):
            res = sim.simulate(
                twin,
                "INV_00",
                forecasts["INV_00"],
                WhatIfParams(ambient_temp_delta_c=delta_t, label=f"S{idx}"),
            )
            board.pin(res)
        assert len(board.pinned) == 3
        df = board.to_comparison_df()
        assert len(df) == 3
        assert "S2" in df["Pin"].iloc[0]
        assert "S4" in df["Pin"].iloc[-1]


class TestCrewSchedulerAndFourAgentPipeline:
    @pytest.mark.parametrize("bay_cap", [1, 2, 3, 4])
    def test_crew_scheduler_ranks_22_and_respects_bay_cap(self, bay_cap):
        twin, forecasts = _sample_twin_and_rul()
        scheduler = CrewScheduler(daily_bay_cap=bay_cap)
        orders = scheduler.build_schedule(twin, forecasts)
        assert len(orders) == 22
        assert orders[0].inverter_id == "INV_00"
        assert orders[1].inverter_id == "INV_01"
        assert orders[0].est_cost_inr == 8000.0
        assert orders[1].est_cost_inr == 2500.0

        df = scheduler.to_dataframe(twin, forecasts, daily_bay_cap=bay_cap)
        counts_per_day = df.groupby("Day")["Inverter"].count()
        assert (counts_per_day <= bay_cap).all()
        assert df["Bay"].max() <= bay_cap

    def test_crew_scheduler_rejects_invalid_bay_cap(self):
        twin, forecasts = _sample_twin_and_rul()
        with pytest.raises(ValueError, match="daily_bay_cap"):
            CrewScheduler(daily_bay_cap=5).build_schedule(twin, forecasts)

    def test_four_agent_trace_hitl_and_exports(self):
        twin, forecasts = _sample_twin_and_rul()
        sim = WhatIfSimulator()
        res = sim.simulate(twin, "INV_00", forecasts["INV_00"], WhatIfParams(ambient_temp_delta_c=5.0, label="Demo"))
        board = ScenarioPinBoard()
        board.pin(res)

        scheduler = CrewScheduler(daily_bay_cap=2)
        orders = scheduler.build_schedule(twin, forecasts)
        sched_df = scheduler.to_dataframe(twin, forecasts)

        trace = run_four_agent_pipeline(twin, "INV_00", forecasts["INV_00"], res, work_order=orders[0])
        assert tuple(trace.agent_names) == AGENT_ORDER
        assert trace.hitl_status == HITL_PENDING

        approve_trace(trace, operator_name="Judge Panel", notes="Approved bay 1 dispatch")
        assert trace.hitl_status == HITL_APPROVED
        assert trace.work_order is not None and trace.work_order.status == HITL_APPROVED

        md = work_order_to_markdown(trace, what_if_result=res, schedule_df=sched_df)
        assert "Diagnostic Agent" in md
        assert "Maintenance Planner Agent" in md
        assert "Judge Panel" in md
        assert "14-Day Counterfactual Comparison" in md

        csv_sched = schedule_to_csv_bytes(sched_df)
        csv_pins = scenarios_to_csv_bytes(board.to_comparison_df())
        assert csv_sched.startswith(b"Rank,Inverter,Day,Bay")
        assert csv_pins.startswith(b"Pin,Inverter")

        reject_trace(trace, operator_name="Shift Lead", notes="Hold for rain")
        assert trace.hitl_status == HITL_REJECTED
        assert trace.work_order.status == "DEFERRED"
