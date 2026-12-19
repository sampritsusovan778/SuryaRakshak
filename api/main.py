"""FastAPI Bridge Server for InfraRakshak-Solar Cyber-SCADA Frontend (Stage A)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from api.session import EngineSession
from src.agent_pipeline import HITL_APPROVED, HITL_REJECTED, run_four_agent_pipeline
from src.exporters import (
    benchmark_to_markdown,
    scenarios_to_csv_bytes,
    schedule_to_csv_bytes,
    work_order_to_markdown,
)
from src.fault_injector import FAULT_LABELS
from src.what_if_simulator import WhatIfParams

app = FastAPI(
    title="InfraRakshak-Solar Engine Bridge",
    version="1.0.0",
    description="Zero-leakage FastAPI bridge wrapping untouched src/ Digital Twin & Predictive Maintenance modules.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Singleton thread-safe session (initialized lazily on first request or startup).
_session: EngineSession | None = None


def get_session() -> EngineSession:
    global _session
    if _session is None:
        _session = EngineSession()
    return _session


class FFRequest(BaseModel):
    ticks: int = Field(default=24, ge=1, le=480)


class JumpRequest(BaseModel):
    event_id: str


class InjectRequest(BaseModel):
    fault_type: str
    target_inverter: str | None = None
    duration_ticks: int = Field(default=8, ge=1, le=32)
    mode: str = "spike"
    spike_value_c: float = 132.0


class WhatIfRequest(BaseModel):
    inverter_id: str
    ambient_temp_delta_c: float = Field(default=0.0, ge=0.0, le=10.0)
    soiling_rate_multiplier: float = Field(default=1.0, ge=1.0, le=3.0)
    cooling_efficiency_pct: float = Field(default=100.0, ge=50.0, le=100.0)
    maintenance_delay_days: int = Field(default=0, ge=0, le=14)
    tariff_inr_per_kwh: float = Field(default=4.0, ge=0.0, le=50.0)
    label: str | None = None


class HITLRequest(BaseModel):
    inverter_id: str
    operator_name: str = "O&M Engineer"
    notes: str = ""
    action: str = ""
    decision: str | None = None


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return get_session().get_health()


@app.get("/api/plants")
def api_plants() -> list[dict[str, Any]]:
    return get_session().list_plants()


@app.post("/api/plant/{plant_id}/select")
async def api_select_plant(plant_id: int) -> dict[str, Any]:
    try:
        return await run_in_threadpool(get_session().select_plant, plant_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/state")
def api_state() -> dict[str, Any]:
    return get_session().get_state()


@app.post("/api/replay/play")
def api_replay_play() -> dict[str, Any]:
    return get_session().replay_play()


@app.post("/api/replay/pause")
def api_replay_pause() -> dict[str, Any]:
    return get_session().replay_pause()


@app.post("/api/replay/step")
def api_replay_step() -> dict[str, Any]:
    return get_session().replay_step(1)


@app.post("/api/replay/ff")
def api_replay_ff(req: FFRequest) -> dict[str, Any]:
    return get_session().replay_ff(req.ticks)


@app.post("/api/replay/reset")
def api_replay_reset() -> dict[str, Any]:
    return get_session().replay_reset()


@app.post("/api/replay/jump")
def api_replay_jump(req: JumpRequest) -> dict[str, Any]:
    try:
        return get_session().replay_jump(req.event_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/preset/{preset_id}")
def api_preset(preset_id: int) -> dict[str, Any]:
    try:
        return get_session().apply_preset(preset_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/inject")
def api_inject(req: InjectRequest) -> dict[str, Any]:
    if req.fault_type not in FAULT_LABELS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown fault_type='{req.fault_type}'. Expected one of {list(FAULT_LABELS)}.",
        )
    try:
        return get_session().schedule_fault(
            fault_type=req.fault_type,
            target_inverter=req.target_inverter,
            duration_ticks=req.duration_ticks,
            mode=req.mode,
            spike_value_c=req.spike_value_c,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/inverter/{inverter_id}/diagnostics")
def api_inverter_diagnostics(inverter_id: str) -> dict[str, Any]:
    try:
        return get_session().get_inverter_diagnostics(inverter_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/what-if")
def api_what_if(req: WhatIfRequest) -> dict[str, Any]:
    try:
        return get_session().run_what_if(
            inverter_id=req.inverter_id,
            ambient_temp_delta_c=req.ambient_temp_delta_c,
            soiling_rate_multiplier=req.soiling_rate_multiplier,
            cooling_efficiency_pct=req.cooling_efficiency_pct,
            maintenance_delay_days=req.maintenance_delay_days,
            tariff_inr_per_kwh=req.tariff_inr_per_kwh,
            label=req.label,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/what-if/pins")
def api_get_pins() -> list[dict[str, Any]]:
    return get_session().get_pins()


@app.post("/api/what-if/pins")
def api_pin_what_if(req: WhatIfRequest) -> list[dict[str, Any]]:
    try:
        return get_session().pin_what_if(
            inverter_id=req.inverter_id,
            ambient_temp_delta_c=req.ambient_temp_delta_c,
            soiling_rate_multiplier=req.soiling_rate_multiplier,
            cooling_efficiency_pct=req.cooling_efficiency_pct,
            maintenance_delay_days=req.maintenance_delay_days,
            tariff_inr_per_kwh=req.tariff_inr_per_kwh,
            label=req.label,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/what-if/pins")
def api_delete_pins(pin_id: str | None = Query(default=None)) -> list[dict[str, Any]]:
    return get_session().delete_pins(pin_id=pin_id)


@app.get("/api/schedule")
def api_schedule(
    bay_cap: int = Query(default=2, ge=1, le=4),
    tariff_inr: float = Query(default=4.0, ge=0.0, le=50.0),
    inverter_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return get_session().get_schedule_and_agents(
        bay_cap=bay_cap, tariff_inr=tariff_inr, inverter_id=inverter_id
    )


@app.post("/api/hitl/approve")
def api_hitl_approve(req: HITLRequest) -> dict[str, Any]:
    try:
        return get_session().record_hitl_decision(
            inverter_id=req.inverter_id,
            decision=HITL_APPROVED,
            operator_name=req.operator_name,
            notes=req.notes,
            action=req.action,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/hitl/defer")
def api_hitl_defer(req: HITLRequest) -> dict[str, Any]:
    try:
        return get_session().record_hitl_decision(
            inverter_id=req.inverter_id,
            decision=HITL_REJECTED,
            operator_name=req.operator_name,
            notes=req.notes,
            action=req.action,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/export/schedule.csv")
def api_export_schedule(bay_cap: int = Query(default=2, ge=1, le=4)) -> Response:
    sess = get_session()
    with sess._lock:
        assert sess.twin_state is not None
        forecasts = sess.rul.forecast_fleet(sess.twin_state)
        df = sess.scheduler.to_dataframe(sess.twin_state, forecasts, daily_bay_cap=bay_cap)
        data = schedule_to_csv_bytes(df)
    return Response(
        content=data,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="infrarakshak_schedule.csv"'},
    )


@app.get("/api/export/scenarios.csv")
def api_export_scenarios() -> Response:
    sess = get_session()
    with sess._lock:
        df = sess.pin_board.to_comparison_df()
        data = scenarios_to_csv_bytes(df)
    return Response(
        content=data,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="infrarakshak_scenarios.csv"'},
    )


@app.get("/api/export/work-order.md")
def api_export_work_order(inverter_id: str | None = Query(default=None)) -> Response:
    sess = get_session()
    with sess._lock:
        assert sess.twin_state is not None
        inv_id = inverter_id or sess.selected_inverter_id or sess.twin_state.inverter_ids[0]
        inv = sess.twin_state.get_inverter(inv_id)
        forecasts = sess.rul.forecast_fleet(sess.twin_state)
        sim_res = sess._latest_what_if.get(inv_id) or sess.simulator.simulate(
            sess.twin_state, inv_id, rul_forecast=forecasts[inv_id], params=WhatIfParams()
        )
        orders = sess.scheduler.build_schedule(sess.twin_state, forecasts)
        sched_df = sess.scheduler.to_dataframe(sess.twin_state, forecasts)
        order = next((o for o in orders if o.inverter_id == inv_id), None)
        trace = run_four_agent_pipeline(sess.twin_state, inv_id, forecasts[inv_id], sim_res, work_order=order)
        md = work_order_to_markdown(trace, what_if_result=sim_res, schedule_df=sched_df)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="work_order_{inv_id}.md"'},
    )


@app.get("/api/export/benchmark.md")
def api_export_benchmark() -> Response:
    sess = get_session()
    if sess.latest_benchmark is None:
        raise HTTPException(
            status_code=404,
            detail="No benchmark report yet. Run POST /api/evaluate first.",
        )
    md = benchmark_to_markdown(sess.latest_benchmark)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="infrarakshak_benchmark.md"'},
    )


@app.post("/api/evaluate")
async def api_evaluate() -> dict[str, Any]:
    return await run_in_threadpool(get_session().run_benchmark)


@app.get("/api/audit/ground-truth")
def api_audit_ground_truth() -> dict[str, Any]:
    """Explicitly separated Audit-Only endpoint — NEVER exposed to ML pipeline."""
    return get_session().get_audit_ground_truth()


@app.websocket("/ws/playback")
async def ws_playback(websocket: WebSocket) -> None:
    """Stream tick snapshots ONLY while playing=True (zero spam while paused)."""
    await websocket.accept()
    sess = get_session()
    try:
        while True:
            if sess.playing:
                state = await run_in_threadpool(sess.replay_step, 1)
                await websocket.send_json(state)
                await asyncio.sleep(max(0.25, sess.speed_ms / 1000.0))
            else:
                await asyncio.sleep(0.35)
    except WebSocketDisconnect:
        return
    except Exception:
        return
