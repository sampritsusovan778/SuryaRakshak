"""Bay-constrained 22-inverter Crew Maintenance Scheduler (U5)."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from src.rul_forecaster import RULForecast
from src.twin_state import PlantTwinState

CLEANING_COST_INR = 2500.0
INVERTER_SERVICE_COST_INR = 8000.0
EMERGENCY_BREAKDOWN_COST_INR = 45000.0


@dataclass
class ScheduledWorkOrder:
    """One prioritized maintenance slot assigned within technician bay limits."""

    priority_rank: int
    inverter_id: str
    assigned_day: int
    bay_slot: int
    recommended_action: str
    root_cause: str
    health_index: float
    rul_days: float
    p_fail_7d: float
    rul_frozen: bool
    est_cost_inr: float
    est_avoided_loss_inr: float
    urgency_score: float
    status: str = "PENDING"  # PENDING | APPROVED | DEFERRED


@dataclass
class CrewScheduler:
    """Ranks all 22 inverters into a daily schedule respecting technician bay caps (1-4/day)."""

    daily_bay_cap: int = 2
    approvals: dict[str, str] = field(default_factory=dict)

    def _validate_cap(self, cap: int) -> int:
        c = int(cap)
        if not (1 <= c <= 4):
            raise ValueError(f"daily_bay_cap must be between 1 and 4 (got {cap}).")
        return c

    def approve(self, inverter_id: str) -> None:
        self.approvals[inverter_id] = "APPROVED"

    def defer(self, inverter_id: str) -> None:
        self.approvals[inverter_id] = "DEFERRED"

    def reset_approvals(self) -> None:
        self.approvals.clear()

    def build_schedule(
        self,
        twin_state: PlantTwinState,
        rul_forecasts: dict[str, RULForecast],
        daily_bay_cap: int | None = None,
    ) -> list[ScheduledWorkOrder]:
        """Rank all 22 inverters and assign daily bay slots strictly <= daily_bay_cap."""
        cap = self._validate_cap(self.daily_bay_cap if daily_bay_cap is None else daily_bay_cap)

        scored: list[tuple[float, dict]] = []
        for inv_id, inv in twin_state.inverters.items():
            fc = rul_forecasts.get(inv_id)
            h = float(fc.health_index if fc is not None else inv.health_index)
            rul = float(fc.rul_days_point if fc is not None else 60.0)
            p_fail = float(fc.p_fail_7d if fc is not None else 0.0)
            frozen = bool(inv.rul_frozen or (fc.rul_frozen if fc is not None else False))
            cause = str(inv.root_cause)

            # Higher score = higher urgency for bay assignment.
            urgency = (
                p_fail * 55.0
                + (1.0 / max(rul, 0.5)) * 20.0
                + max(0.0, 100.0 - h) * 1.4
                + (15.0 if cause != "NONE" else 0.0)
                + (5.0 if frozen else 0.0)
            )

            if frozen and cause == "NONE":
                action = "Sensor Calibration / Comm Check"
                cost = CLEANING_COST_INR
                avoided = 0.0
            elif cause == "PV_Strings":
                action = "Panel Cleaning & String Check"
                cost = CLEANING_COST_INR
                avoided = EMERGENCY_BREAKDOWN_COST_INR * max(p_fail, 0.35)
            elif cause in ("Inverter_Core", "Cooling_Thermal", "DC_Bus_MPPT"):
                action = "Inverter Core / Cooling Service"
                cost = INVERTER_SERVICE_COST_INR
                avoided = EMERGENCY_BREAKDOWN_COST_INR * max(p_fail, 0.55)
            elif h < 88.0 or p_fail >= 0.25:
                action = "Preventive Thermal Inspection"
                cost = CLEANING_COST_INR
                avoided = EMERGENCY_BREAKDOWN_COST_INR * p_fail
            else:
                action = "Routine Monitoring"
                cost = 0.0
                avoided = 0.0

            scored.append(
                (
                    urgency,
                    {
                        "inverter_id": inv_id,
                        "action": action,
                        "cause": cause,
                        "health": round(h, 2),
                        "rul": round(rul, 2),
                        "p_fail": round(p_fail, 3),
                        "frozen": frozen,
                        "cost": round(cost, 2),
                        "avoided": round(avoided, 2),
                    },
                )
            )

        scored.sort(key=lambda item: (-item[0], item[1]["inverter_id"]))

        orders: list[ScheduledWorkOrder] = []
        for idx, (urgency, info) in enumerate(scored):
            assigned_day = (idx // cap) + 1
            bay_slot = (idx % cap) + 1
            inv_id = info["inverter_id"]
            orders.append(
                ScheduledWorkOrder(
                    priority_rank=idx + 1,
                    inverter_id=inv_id,
                    assigned_day=assigned_day,
                    bay_slot=bay_slot,
                    recommended_action=info["action"],
                    root_cause=info["cause"],
                    health_index=info["health"],
                    rul_days=info["rul"],
                    p_fail_7d=info["p_fail"],
                    rul_frozen=info["frozen"],
                    est_cost_inr=info["cost"],
                    est_avoided_loss_inr=info["avoided"],
                    urgency_score=round(urgency, 2),
                    status=self.approvals.get(inv_id, "PENDING"),
                )
            )
        return orders

    def to_dataframe(
        self,
        twin_state: PlantTwinState,
        rul_forecasts: dict[str, RULForecast],
        daily_bay_cap: int | None = None,
    ) -> pd.DataFrame:
        orders = self.build_schedule(twin_state, rul_forecasts, daily_bay_cap=daily_bay_cap)
        return pd.DataFrame(
            [
                {
                    "Rank": o.priority_rank,
                    "Inverter": o.inverter_id,
                    "Day": o.assigned_day,
                    "Bay": o.bay_slot,
                    "Action": o.recommended_action,
                    "Root Cause": o.root_cause,
                    "Health": o.health_index,
                    "RUL (d)": o.rul_days,
                    "P(Fail 7d)": o.p_fail_7d,
                    "RUL Frozen": o.rul_frozen,
                    "Cost (₹)": o.est_cost_inr,
                    "Avoided Loss (₹)": o.est_avoided_loss_inr,
                    "Urgency": o.urgency_score,
                    "Status": o.status,
                }
                for o in orders
            ]
        )
