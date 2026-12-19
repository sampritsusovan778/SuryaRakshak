"""Cloned-state 14-day What-If Counterfactual Simulator & Cost Optimizer (C7, U1).

Deep-clones PlantTwinState before running any projection so live telemetry and
health state are strictly never mutated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from src.rul_forecaster import DEFAULT_H_CRIT, RULForecast
from src.twin_state import PlantTwinState

STRATEGY_CONTINUE = "Continue"
STRATEGY_DERATE = "Thermal Derating (80% 11:00–15:00)"
STRATEGY_SERVICE = "Immediate Scheduled Service"

DAILY_NOMINAL_YIELD_KWH = 24.0  # Typical per-inverter daily yield (~6-8 kW peak array eq. on Kaggle scale)


@dataclass(frozen=True)
class WhatIfParams:
    """User-adjustable counterfactual parameters."""

    ambient_temp_delta_c: float = 0.0  # +0 .. +10 °C
    soiling_multiplier: float = 1.0  # 1.0 .. 3.0 x
    cooling_efficiency_pct: float = 100.0  # 50 .. 100 %
    maintenance_delay_days: int = 0  # 0 .. 14 days
    tariff_inr_per_kwh: float = 4.00  # ₹4.00 / kWh default
    horizon_days: int = 14
    h_crit: float = DEFAULT_H_CRIT
    cleaning_cost_inr: float = 2500.0
    inverter_service_cost_inr: float = 8000.0
    emergency_breakdown_cost_inr: float = 45000.0
    derating_cap_ratio: float = 0.80  # 80% cap 11:00-15:00
    label: str = "Scenario"

    def validate(self) -> None:
        if not (0.0 <= self.ambient_temp_delta_c <= 10.0):
            raise ValueError("ambient_temp_delta_c must be in [0, 10].")
        if not (1.0 <= self.soiling_multiplier <= 3.0):
            raise ValueError("soiling_multiplier must be in [1.0, 3.0].")
        if not (50.0 <= self.cooling_efficiency_pct <= 100.0):
            raise ValueError("cooling_efficiency_pct must be in [50, 100].")
        if not (0 <= self.maintenance_delay_days <= 14):
            raise ValueError("maintenance_delay_days must be in [0, 14].")
        if self.tariff_inr_per_kwh < 0.0:
            raise ValueError("tariff_inr_per_kwh must be >= 0.")


@dataclass
class StrategyOutcome:
    """Projected 14-day physical & financial outcome for one maintenance strategy."""

    strategy_name: str
    final_health: float
    days_to_h_crit: float | None
    crossed_h_crit: bool
    energy_lost_kwh: float
    energy_loss_inr: float
    service_cost_inr: float
    emergency_risk_cost_inr: float
    total_cost_inr: float
    net_savings_vs_continue_inr: float
    daily_health_curve: list[float] = field(default_factory=list)
    daily_thermal_stress: float = 1.0


@dataclass
class WhatIfScenarioResult:
    """Full comparison across Continue, Thermal Derating, and Immediate Service."""

    inverter_id: str
    root_cause: str
    params: WhatIfParams
    starting_health: float
    starting_slope_per_day: float
    strategies: dict[str, StrategyOutcome]
    recommended_strategy: str
    recommended_reason: str
    service_action: str
    service_cost_inr: float

    def to_comparison_df(self) -> pd.DataFrame:
        rows = []
        for s in self.strategies.values():
            rows.append(
                {
                    "Strategy": s.strategy_name,
                    "Final Health": s.final_health,
                    "Crosses H_crit": "YES" if s.crossed_h_crit else "NO",
                    "Days to H_crit": f"{s.days_to_h_crit:.1f}" if s.days_to_h_crit is not None else ">14",
                    "Energy Lost (kWh)": s.energy_lost_kwh,
                    "Energy Loss (₹)": s.energy_loss_inr,
                    "Service Cost (₹)": s.service_cost_inr,
                    "Emergency Risk (₹)": s.emergency_risk_cost_inr,
                    "Total Cost (₹)": s.total_cost_inr,
                    "Savings vs Continue (₹)": s.net_savings_vs_continue_inr,
                }
            )
        return pd.DataFrame(rows)


class WhatIfSimulator:
    """Runs mutation-isolated 14-day counterfactual simulations on a cloned twin state."""

    def _service_spec(self, root_cause: str, params: WhatIfParams) -> tuple[str, float]:
        if root_cause == "PV_Strings":
            return "Panel Cleaning", params.cleaning_cost_inr
        if root_cause in ("Inverter_Core", "Cooling_Thermal", "DC_Bus_MPPT"):
            return "Inverter Service", params.inverter_service_cost_inr
        return "Preventive Inspection", params.cleaning_cost_inr

    def _simulate_strategy(
        self,
        start_health: float,
        base_decay_per_day: float,
        root_cause: str,
        params: WhatIfParams,
        strategy_name: str,
        service_cost_inr: float,
    ) -> StrategyOutcome:
        horizon = int(params.horizon_days)
        # Nonlinear thermal stress from ambient heatwave + cooling loss.
        cooling_loss_frac = (100.0 - params.cooling_efficiency_pct) / 50.0  # 0..1
        temp_stress = 1.0 + 0.08 * params.ambient_temp_delta_c + 0.85 * cooling_loss_frac
        soiling_stress = 1.0 + 0.25 * (params.soiling_multiplier - 1.0)
        if root_cause == "PV_Strings":
            stress_mult = soiling_stress * (1.0 + 0.03 * params.ambient_temp_delta_c)
        else:
            stress_mult = temp_stress * (1.0 + 0.10 * (params.soiling_multiplier - 1.0))

        # Soiling yield loss fraction (capped physically).
        soiling_yield_loss = min(0.35, 0.055 * (params.soiling_multiplier - 1.0))
        daily_health = [round(start_health, 2)]
        h = float(start_health)
        crossed_day: float | None = 0.0 if h <= params.h_crit else None
        energy_lost_kwh = 0.0
        sched_cost = 0.0
        serviced = False

        for day in range(1, horizon + 1):
            if strategy_name == STRATEGY_CONTINUE:
                eff_decay = base_decay_per_day * stress_mult
                derate_loss = 0.0
                serv_yield_bonus = 0.0
            elif strategy_name == STRATEGY_DERATE:
                # 80% cap during 11:00-15:00 trims peak thermal stress by ~45% (~8% daily energy cost).
                eff_decay = base_decay_per_day * stress_mult * 0.55
                derate_loss = (1.0 - params.derating_cap_ratio) * 0.42  # midday window share
                serv_yield_bonus = 0.0
            else:  # STRATEGY_SERVICE
                # Service occurs on day 1 if delay==0, or after maintenance_delay_days.
                service_day = max(1, params.maintenance_delay_days)
                if not serviced and day >= service_day:
                    serviced = True
                    sched_cost = service_cost_inr
                    h = max(h, 96.5)  # restored post-service baseline
                if serviced:
                    eff_decay = min(0.18, base_decay_per_day * 0.12) * max(1.0, 0.5 * stress_mult)
                    derate_loss = 0.04 if day == service_day else 0.0  # brief bay downtime
                    serv_yield_bonus = soiling_yield_loss  # recovers soiling loss post-cleaning
                else:
                    eff_decay = base_decay_per_day * stress_mult
                    derate_loss = 0.0
                    serv_yield_bonus = 0.0

            h = float(np.clip(h - eff_decay, 0.0, 100.0))
            if crossed_day is None and h <= params.h_crit:
                crossed_day = float(day)
            daily_health.append(round(h, 2))

            # Health deficit + soiling + derating energy loss (in kWh).
            health_loss_frac = max(0.0, (98.0 - h) / 100.0) * 0.65
            net_soil_loss = max(0.0, soiling_yield_loss - serv_yield_bonus)
            outage_penalty = 0.45 if (crossed_day is not None and not serviced) else 0.0
            day_loss_frac = min(0.95, health_loss_frac + net_soil_loss + derate_loss + outage_penalty)
            energy_lost_kwh += DAILY_NOMINAL_YIELD_KWH * day_loss_frac

        crossed = crossed_day is not None
        energy_loss_inr = energy_lost_kwh * params.tariff_inr_per_kwh

        # Emergency breakdown cost triggered if health crosses H_crit within horizon
        # (scaled mildly up if maintenance is delayed past failure threshold).
        if crossed and not serviced:
            emerg_cost = params.emergency_breakdown_cost_inr
        elif crossed and serviced and crossed_day is not None and crossed_day < params.maintenance_delay_days:
            emerg_cost = params.emergency_breakdown_cost_inr
        elif h < params.h_crit + 4.0 and not serviced:
            # Smooth partial risk near H_crit boundary.
            risk_frac = float(np.clip((params.h_crit + 4.0 - h) / 4.0, 0.0, 1.0))
            emerg_cost = params.emergency_breakdown_cost_inr * 0.35 * risk_frac
        else:
            emerg_cost = 0.0

        total_cost = energy_loss_inr + sched_cost + emerg_cost
        return StrategyOutcome(
            strategy_name=strategy_name,
            final_health=round(h, 2),
            days_to_h_crit=round(crossed_day, 1) if crossed_day is not None else None,
            crossed_h_crit=crossed,
            energy_lost_kwh=round(energy_lost_kwh, 2),
            energy_loss_inr=round(energy_loss_inr, 2),
            service_cost_inr=round(sched_cost, 2),
            emergency_risk_cost_inr=round(emerg_cost, 2),
            total_cost_inr=round(total_cost, 2),
            net_savings_vs_continue_inr=0.0,
            daily_health_curve=daily_health,
            daily_thermal_stress=round(temp_stress, 3),
        )

    def simulate(
        self,
        twin_state: PlantTwinState,
        inverter_id: str,
        rul_forecast: RULForecast | None = None,
        params: WhatIfParams | None = None,
    ) -> WhatIfScenarioResult:
        """Clone live twin state and project 14-day counterfactual maintenance strategies."""
        cfg = params or WhatIfParams()
        cfg.validate()

        # STRICT ISOLATION: always operate on a deep clone, never the live twin.
        cloned_twin = twin_state.clone()
        inv = cloned_twin.get_inverter(inverter_id)
        start_health = float(inv.health_index)
        root_cause = str(inv.root_cause)

        # Derive baseline daily decay from rolling RUL slope or sensible fault-aware floor.
        if rul_forecast is not None and rul_forecast.slope_per_day < -0.05:
            base_decay = float(abs(rul_forecast.slope_per_day))
        elif root_cause in ("Inverter_Core", "Cooling_Thermal", "DC_Bus_MPPT"):
            base_decay = 1.6
        elif root_cause == "PV_Strings":
            base_decay = 1.05
        else:
            base_decay = 0.25 if cfg.ambient_temp_delta_c == 0 and cfg.cooling_efficiency_pct == 100 else 0.55

        service_action, service_cost = self._service_spec(root_cause, cfg)

        outcomes: dict[str, StrategyOutcome] = {}
        for name in (STRATEGY_CONTINUE, STRATEGY_DERATE, STRATEGY_SERVICE):
            outcomes[name] = self._simulate_strategy(
                start_health=start_health,
                base_decay_per_day=base_decay,
                root_cause=root_cause,
                params=cfg,
                strategy_name=name,
                service_cost_inr=service_cost,
            )

        continue_cost = outcomes[STRATEGY_CONTINUE].total_cost_inr
        for out in outcomes.values():
            out.net_savings_vs_continue_inr = round(continue_cost - out.total_cost_inr, 2)

        best = min(outcomes.values(), key=lambda o: o.total_cost_inr)
        if best.strategy_name == STRATEGY_SERVICE:
            reason = (
                f"Lowest 14-day total cost (₹{best.total_cost_inr:,.0f}); avoids ₹{outcomes[STRATEGY_CONTINUE].emergency_risk_cost_inr:,.0f} "
                f"emergency risk and saves ₹{best.net_savings_vs_continue_inr:,.0f} vs Continue."
            )
        elif best.strategy_name == STRATEGY_DERATE:
            reason = (
                f"Lowest 14-day total cost (₹{best.total_cost_inr:,.0f}); peak thermal derating curbs stress "
                f"without upfront bay spend (saves ₹{best.net_savings_vs_continue_inr:,.0f})."
            )
        else:
            reason = (
                f"Healthy margin over H_crit={cfg.h_crit:.0f}; Continue minimizes 14-day cost "
                f"(₹{best.total_cost_inr:,.0f})."
            )

        return WhatIfScenarioResult(
            inverter_id=inverter_id,
            root_cause=root_cause,
            params=cfg,
            starting_health=round(start_health, 2),
            starting_slope_per_day=round(-base_decay, 3),
            strategies=outcomes,
            recommended_strategy=best.strategy_name,
            recommended_reason=reason,
            service_action=service_action,
            service_cost_inr=service_cost,
        )


@dataclass
class ScenarioPinBoard:
    """Stores up to 3 pinned What-If scenarios for side-by-side comparison."""

    max_pins: int = 3
    pinned: list[WhatIfScenarioResult] = field(default_factory=list)

    def pin(self, result: WhatIfScenarioResult) -> None:
        if len(self.pinned) >= self.max_pins:
            self.pinned.pop(0)
        self.pinned.append(result)

    def clear(self) -> None:
        self.pinned.clear()

    def to_comparison_df(self) -> pd.DataFrame:
        if not self.pinned:
            return pd.DataFrame()
        rows: list[dict[str, Any]] = []
        for idx, res in enumerate(self.pinned, start=1):
            rec = res.strategies[res.recommended_strategy]
            cont = res.strategies[STRATEGY_CONTINUE]
            rows.append(
                {
                    "Pin": f"#{idx}: {res.params.label}",
                    "Inverter": res.inverter_id,
                    "Amb +°C": res.params.ambient_temp_delta_c,
                    "Soiling ×": res.params.soiling_multiplier,
                    "Cooling %": res.params.cooling_efficiency_pct,
                    "Delay (d)": res.params.maintenance_delay_days,
                    "Tariff (₹/kWh)": res.params.tariff_inr_per_kwh,
                    "Recommended": res.recommended_strategy,
                    "Continue Cost (₹)": cont.total_cost_inr,
                    "Best Total Cost (₹)": rec.total_cost_inr,
                    "Savings vs Continue (₹)": rec.net_savings_vs_continue_inr,
                    "Best Final Health": rec.final_health,
                }
            )
        return pd.DataFrame(rows)
