"""Deterministic offline 4-Agent reasoning trace with HITL sign-off (U6).

Pipeline: Diagnostic -> Prognostic -> Simulation -> Maintenance Planner
Zero external LLM/API calls — grounded strictly in live twin, RUL, and simulator state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from src.crew_scheduler import ScheduledWorkOrder
from src.rul_forecaster import RULForecast
from src.twin_state import PlantTwinState
from src.what_if_simulator import WhatIfScenarioResult

AGENT_ORDER: tuple[str, ...] = (
    "Diagnostic",
    "Prognostic",
    "Simulation",
    "Maintenance Planner",
)

HITL_PENDING = "PENDING_APPROVAL"
HITL_APPROVED = "APPROVED"
HITL_REJECTED = "REJECTED"


@dataclass
class AgentStep:
    """One structured agent reasoning step inside the 4-agent pipeline trace."""

    agent_name: str
    role: str
    status: str
    summary: str
    evidence: list[str] = field(default_factory=list)
    recommendation: str = ""


@dataclass
class AgentPipelineTrace:
    """End-to-end 4-agent decision trace with Human-in-the-Loop approval metadata."""

    plant_id: int
    inverter_id: str
    steps: list[AgentStep]
    recommended_strategy: str
    work_order: ScheduledWorkOrder | None = None
    hitl_status: str = HITL_PENDING
    reviewed_by: str = ""
    reviewed_at: str = ""
    operator_notes: str = ""

    @property
    def agent_names(self) -> list[str]:
        return [s.agent_name for s in self.steps]


def run_four_agent_pipeline(
    twin_state: PlantTwinState,
    inverter_id: str,
    rul_forecast: RULForecast,
    what_if_result: WhatIfScenarioResult,
    work_order: ScheduledWorkOrder | None = None,
) -> AgentPipelineTrace:
    """Execute the deterministic 4-Agent pipeline for one target inverter."""
    inv = twin_state.get_inverter(inverter_id)
    ancestors = inv.get_upstream_chain("Grid_AC_Output")
    tel = inv.last_telemetry

    # 1. Diagnostic Agent
    diag_status = "FROZEN" if inv.rul_frozen else ("ALERT" if inv.root_cause != "NONE" else "OK")
    if inv.rul_frozen:
        diag_summary = (
            f"Telemetry flagged {inv.overall_status}; Sensor Guard isolated corrupted inputs "
            f"and froze downstream RUL decay."
        )
    elif inv.root_cause != "NONE":
        diag_summary = (
            f"Persisted anomaly isolated to subsystem `{inv.root_cause}` "
            f"(overall status `{inv.overall_status}`, HealthIndex {inv.health_index:.1f})."
        )
    else:
        diag_summary = (
            f"Inverter operating normally within fleet envelope (HealthIndex {inv.health_index:.1f}, "
            f"peer_ratio={tel.get('peer_ratio_ac') if tel.get('peer_ratio_ac') is not None else 'n/a'})."
        )
    diag_evidence = [
        f"Overall status: {inv.overall_status}",
        f"Attributed root cause: {inv.root_cause}",
        f"DC={tel.get('DC_POWER')} W | AC={tel.get('AC_POWER')} W | T_inv={tel.get('INVERTER_MODULE_TEMP')} °C",
        f"Causal DAG upstream nodes: {', '.join(ancestors)}",
    ]
    diag_step = AgentStep(
        agent_name="Diagnostic",
        role="Sensor Integrity & Root-Cause Attribution",
        status=diag_status,
        summary=diag_summary,
        evidence=diag_evidence,
        recommendation=(
            "Inspect sensor/comm link before equipment dispatch."
            if inv.rul_frozen
            else (f"Target subsystem `{inv.root_cause}` during inspection." if inv.root_cause != "NONE" else "Continue passive monitoring.")
        ),
    )

    # 2. Prognostic Agent
    prog_status = "FROZEN" if rul_forecast.rul_frozen else ("RISK" if rul_forecast.p_fail_7d >= 0.4 else "OK")
    prog_summary = (
        f"HealthIndex={rul_forecast.health_index:.1f}, slope={rul_forecast.slope_per_day:.2f}/day, "
        f"RUL={rul_forecast.rul_days_point:.1f}d (90% CI: [{rul_forecast.rul_ci_low_90:.1f}d, "
        f"{rul_forecast.rul_ci_high_90:.1f}d]), P(fail ≤7d)={rul_forecast.p_fail_7d * 100:.1f}%."
    )
    prog_step = AgentStep(
        agent_name="Prognostic",
        role="Uncertainty-Aware RUL Forecasting (200-Iter Bootstrap)",
        status=prog_status,
        summary=prog_summary,
        evidence=[
            f"H_crit threshold: {rul_forecast.h_crit:.1f}",
            f"Valid history samples: {rul_forecast.n_samples}",
            f"RUL frozen: {rul_forecast.rul_frozen} ({rul_forecast.status_note})",
        ],
        recommendation=(
            "RUL held constant until clean sensor readings resume."
            if rul_forecast.rul_frozen
            else ("Escalate to 14-day counterfactual optimization." if rul_forecast.p_fail_7d >= 0.25 or inv.root_cause != "NONE" else "Low 7-day failure risk; no urgent dispatch.")
        ),
    )

    # 3. Simulation Agent
    rec_strat = what_if_result.strategies[what_if_result.recommended_strategy]
    sim_evidence = [
        f"{s.strategy_name}: total ₹{s.total_cost_inr:,.0f} (energy ₹{s.energy_loss_inr:,.0f}, "
        f"service ₹{s.service_cost_inr:,.0f}, emerg ₹{s.emergency_risk_cost_inr:,.0f}, final H={s.final_health:.1f})"
        for s in what_if_result.strategies.values()
    ]
    sim_step = AgentStep(
        agent_name="Simulation",
        role="Cloned-State 14-Day Counterfactual Optimizer",
        status="OPTIMIZED",
        summary=f"Recommended: `{what_if_result.recommended_strategy}`. {what_if_result.recommended_reason}",
        evidence=sim_evidence,
        recommendation=what_if_result.recommended_strategy,
    )

    # 4. Maintenance Planner Agent
    if work_order is not None:
        plan_summary = (
            f"Assigned Rank #{work_order.priority_rank} → Day {work_order.assigned_day}, Bay {work_order.bay_slot}: "
            f"{work_order.recommended_action} (est. ₹{work_order.est_cost_inr:,.0f}, "
            f"avoided loss ₹{work_order.est_avoided_loss_inr:,.0f})."
        )
        plan_ev = [
            f"Priority rank: #{work_order.priority_rank} of 22",
            f"Assigned bay slot: Day {work_order.assigned_day} / Bay {work_order.bay_slot}",
            f"Urgency score: {work_order.urgency_score:.2f}",
            f"Current HITL status: {work_order.status}",
        ]
        plan_rec = f"Await operator approval for {work_order.recommended_action} on Day {work_order.assigned_day}."
    else:
        plan_summary = (
            f"Recommended action: {what_if_result.service_action} "
            f"(est. ₹{what_if_result.service_cost_inr:,.0f}); awaiting bay schedule assignment."
        )
        plan_ev = [
            f"Recommended strategy: {what_if_result.recommended_strategy}",
            f"Expected savings vs Continue: ₹{rec_strat.net_savings_vs_continue_inr:,.0f}",
        ]
        plan_rec = "Assign bay slot and capture Human-in-the-Loop operator sign-off."

    plan_step = AgentStep(
        agent_name="Maintenance Planner",
        role="Bay-Constrained Crew Scheduling & HITL Sign-Off",
        status="AWAITING_HITL",
        summary=plan_summary,
        evidence=plan_ev,
        recommendation=plan_rec,
    )

    return AgentPipelineTrace(
        plant_id=twin_state.plant_id,
        inverter_id=inverter_id,
        steps=[diag_step, prog_step, sim_step, plan_step],
        recommended_strategy=what_if_result.recommended_strategy,
        work_order=work_order,
        hitl_status=HITL_PENDING,
    )


def approve_trace(
    trace: AgentPipelineTrace, operator_name: str = "O&M Engineer", notes: str = ""
) -> AgentPipelineTrace:
    """Record Human-in-the-Loop approval on a 4-agent decision trace."""
    trace.hitl_status = HITL_APPROVED
    trace.reviewed_by = operator_name.strip() or "O&M Engineer"
    trace.reviewed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    trace.operator_notes = notes.strip()
    if trace.work_order is not None:
        trace.work_order.status = HITL_APPROVED
    if trace.steps:
        trace.steps[-1].status = HITL_APPROVED
    return trace


def reject_trace(
    trace: AgentPipelineTrace, operator_name: str = "O&M Engineer", notes: str = ""
) -> AgentPipelineTrace:
    """Record Human-in-the-Loop rejection/deferral on a 4-agent decision trace."""
    trace.hitl_status = HITL_REJECTED
    trace.reviewed_by = operator_name.strip() or "O&M Engineer"
    trace.reviewed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    trace.operator_notes = notes.strip()
    if trace.work_order is not None:
        trace.work_order.status = "DEFERRED"
    if trace.steps:
        trace.steps[-1].status = HITL_REJECTED
    return trace
