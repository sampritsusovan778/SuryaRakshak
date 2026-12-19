"""Stage A verification suite: FastAPI Engine Bridge & zero-leakage API contract."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from api.main import app


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as tc:
        yield tc


FORBIDDEN_LEAK_KEYS = {
    "ground_truth_log",
    "expected_root_cause",
    "expected_sensor_status",
    "fault_type",
    "severity_params",
    "event_id",
}


def _collect_keys(obj) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found |= _collect_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            found |= _collect_keys(item)
    return found


def test_health_plants_and_state(client: TestClient):
    h = client.get("/api/health")
    assert h.status_code == 200
    hdata = h.json()
    assert hdata["status"] == "ok"
    assert hdata["engine_ready"] is True
    assert hdata["active_plant_id"] == 4135001

    p = client.get("/api/plants")
    assert p.status_code == 200
    assert len(p.json()) == 2

    st = client.get("/api/state")
    assert st.status_code == 200
    sdata = st.json()
    assert len(sdata["fleet"]) == 22
    assert "kpis" in sdata
    assert json.dumps(sdata, allow_nan=False)


def test_replay_controls_and_time_machine(client: TestClient):
    assert client.post("/api/replay/reset").status_code == 200
    s0 = client.get("/api/state").json()
    s1 = client.post("/api/replay/step").json()
    assert s1["tick_idx"] == s0["tick_idx"] + 1

    s_ff = client.post("/api/replay/ff", json={"ticks": 24}).json()
    assert s_ff["tick_idx"] == s1["tick_idx"] + 24

    s_jump = client.post("/api/replay/jump", json={"event_id": "1BY6WEcLGh8j5v7"}).json()
    assert s_jump["selected_inverter"] == "1BY6WEcLGh8j5v7"


@pytest.mark.parametrize("preset_id", [1, 2, 3, 4, 5, 6])
def test_all_six_stage_presets(client: TestClient, preset_id: int):
    r = client.post(f"/api/preset/{preset_id}")
    assert r.status_code == 200
    data = r.json()
    assert data["preset_id"] == preset_id
    assert data["stage_cue"]
    assert data["recommended_tab"] in {"fleet", "diagnostics", "whatif", "evaluator"}
    assert len(data["state"]["fleet"]) == 22
    json.dumps(data, allow_nan=False)


def test_inject_and_zero_leakage_contract(client: TestClient):
    client.post("/api/replay/reset")
    target = client.get("/api/state").json()["fleet"][0]["inverter_id"]
    r_inj = client.post(
        "/api/inject",
        json={"fault_type": "panel_soiling", "target_inverter": target, "duration_ticks": 8},
    )
    assert r_inj.status_code == 200
    inj_data = r_inj.json()
    assert set(inj_data.keys()) == {"status", "scheduled_for", "fault_type", "target_inverter"}
    assert inj_data["status"] == "scheduled"

    # Zero GroundTruthLog leakage in /api/state or /api/inverter/{id}/diagnostics!
    sdata = client.get("/api/state").json()
    ddata = client.get(f"/api/inverter/{target}/diagnostics").json()
    sdata_no_tm = {k: v for k, v in sdata.items() if k != "time_machine_events"}
    assert not (_collect_keys(sdata_no_tm) & FORBIDDEN_LEAK_KEYS)
    assert not (_collect_keys(ddata) & FORBIDDEN_LEAK_KEYS)
    assert len(ddata["subsystems"]) == 4
    assert len(ddata["causal_graph"]["nodes"]) == 8
    assert len(ddata["causal_graph"]["edges"]) >= 7
    assert "rul" in ddata and "rul_median_days" in ddata["rul"]

    # Audit-only endpoint explicitly tagged.
    audit = client.get("/api/audit/ground-truth").json()
    assert audit["audit_only"] is True
    assert audit["exposed_to_ml"] is False
    assert len(audit["records"]) >= 1


def test_what_if_pins_schedule_hitl_and_exports(client: TestClient):
    target = client.get("/api/state").json()["fleet"][0]["inverter_id"]
    payload = {
        "inverter_id": target,
        "ambient_temp_delta_c": 6.0,
        "soiling_rate_multiplier": 1.8,
        "cooling_efficiency_pct": 75.0,
        "maintenance_delay_days": 2,
        "tariff_inr_per_kwh": 4.0,
        "label": "Heatwave Test",
    }
    wi = client.post("/api/what-if", json=payload)
    assert wi.status_code == 200
    assert len(wi.json()["strategies"]) == 3

    client.delete("/api/what-if/pins")
    for idx in range(4):
        client.post("/api/what-if/pins", json={**payload, "label": f"Pin {idx + 1}"})
    pins = client.get("/api/what-if/pins").json()
    assert len(pins) == 3  # capped at 3

    sched = client.get(f"/api/schedule?bay_cap=3&tariff_inr=4.0&inverter_id={target}").json()
    assert len(sched["schedule"]) == 22
    assert len(sched["agent_trace"]["steps"]) == 4

    app_r = client.post(
        "/api/hitl/approve",
        json={"inverter_id": target, "operator_name": "Judge QA", "notes": "Approved"},
    )
    assert app_r.status_code == 200
    assert app_r.json()["entry"]["decision"] == "APPROVED"

    assert client.get("/api/export/schedule.csv?bay_cap=2").status_code == 200
    assert client.get("/api/export/scenarios.csv").status_code == 200
    wo = client.get(f"/api/export/work-order.md?inverter_id={target}")
    assert wo.status_code == 200
    assert "4-Agent Reasoning Trace" in wo.text


def test_evaluate_endpoint_and_benchmark_export(client: TestClient):
    r = client.post("/api/evaluate")
    assert r.status_code == 200
    data = r.json()
    assert data["flat_metrics"]["Rain-Drop False Spikes (P1)"] == 0
    assert data["flat_metrics"]["Cloud FA Rate"] == 0.0
    assert data["plant2_smoke_check"]["passed"] is True
    assert client.get("/api/export/benchmark.md").status_code == 200
