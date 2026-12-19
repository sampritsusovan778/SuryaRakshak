"""Component-level Digital Twin state and NetworkX causal dependency graph."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

import networkx as nx
import numpy as np
import pandas as pd

from src.config import (
    HEALTH_STATUS_COMM_DROPOUT,
    HEALTH_STATUS_CRITICAL,
    HEALTH_STATUS_DEGRADED,
    HEALTH_STATUS_HEALTHY,
    HEALTH_STATUS_SENSOR_FAULT,
    HEALTH_STATUS_WARNING,
    SUBSYSTEM_NAMES,
)


def health_score_to_status(score: float) -> str:
    """Map a 0-100 health score to a canonical operational status label."""
    if score >= 90.0:
        return HEALTH_STATUS_HEALTHY
    if score >= 80.0:
        return HEALTH_STATUS_WARNING
    if score >= 65.0:
        return HEALTH_STATUS_DEGRADED
    return HEALTH_STATUS_CRITICAL


def build_inverter_causal_graph(inverter_id: str) -> nx.DiGraph:
    """Create the physical causal dependency DAG for one solar inverter.

    Links external weather drivers -> 4 twin subsystems -> Grid_AC_Output.
    """
    graph = nx.DiGraph(inverter_id=inverter_id, name=f"CausalDAG_{inverter_id}")

    nodes: list[tuple[str, dict[str, Any]]] = [
        ("Weather_Irradiance", {"kind": "context", "label": "Irradiance (W/m²)", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
        ("Weather_AmbientTemp", {"kind": "context", "label": "Ambient Temp (°C)", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
        ("PV_Strings", {"kind": "subsystem", "label": "PV Strings & Array", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
        ("DC_Bus_MPPT", {"kind": "subsystem", "label": "DC Bus / MPPT", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
        ("Cooling_Thermal", {"kind": "subsystem", "label": "Cooling & Thermal", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
        ("Inverter_Core", {"kind": "subsystem", "label": "Inverter Core (IGBT)", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
        ("Grid_AC_Output", {"kind": "output", "label": "Grid AC Output", "status": HEALTH_STATUS_HEALTHY, "health_score": 100.0, "anomaly_score": 0.0, "evidence": ""}),
    ]
    graph.add_nodes_from(nodes)

    edges: list[tuple[str, str, dict[str, Any]]] = [
        ("Weather_Irradiance", "PV_Strings", {"mechanism": "irradiance_to_pv", "weight": 1.0}),
        ("Weather_AmbientTemp", "PV_Strings", {"mechanism": "thermal_derating", "weight": 0.4}),
        ("Weather_AmbientTemp", "Cooling_Thermal", {"mechanism": "ambient_heat_sink", "weight": 0.7}),
        ("PV_Strings", "DC_Bus_MPPT", {"mechanism": "dc_feed", "weight": 0.95}),
        ("DC_Bus_MPPT", "Inverter_Core", {"mechanism": "mppt_conversion", "weight": 0.95}),
        ("Cooling_Thermal", "Inverter_Core", {"mechanism": "cooling_feedback", "weight": 0.85}),
        ("Inverter_Core", "Grid_AC_Output", {"mechanism": "ac_export", "weight": 1.0}),
    ]
    graph.add_edges_from(edges)
    return graph


@dataclass
class SubsystemState:
    """Health and diagnostic state for one inverter subsystem."""

    name: str
    health_score: float = 100.0
    status: str = HEALTH_STATUS_HEALTHY
    anomaly_score: float = 0.0
    evidence: str = ""
    last_updated: pd.Timestamp | None = None

    def apply_update(
        self,
        health_score: float | None = None,
        status: str | None = None,
        anomaly_score: float | None = None,
        evidence: str | None = None,
        timestamp: pd.Timestamp | None = None,
    ) -> None:
        if health_score is not None:
            self.health_score = float(np.clip(health_score, 0.0, 100.0))
        if status is not None:
            self.status = status
        elif health_score is not None:
            self.status = health_score_to_status(self.health_score)
        if anomaly_score is not None:
            self.anomaly_score = float(anomaly_score)
        if evidence is not None:
            self.evidence = evidence
        if timestamp is not None:
            self.last_updated = timestamp


@dataclass
class InverterTwinState:
    """Digital Twin state for one physical solar inverter (4 subsystems + causal DAG)."""

    inverter_id: str
    plant_id: int
    subsystems: dict[str, SubsystemState] = field(default_factory=dict)
    causal_graph: nx.DiGraph = field(default_factory=lambda: nx.DiGraph())
    health_index: float = 100.0
    overall_status: str = HEALTH_STATUS_HEALTHY
    root_cause: str = "NONE"
    rul_frozen: bool = False
    is_missing: bool = False
    last_tick_idx: int | None = None
    last_tick_ts: pd.Timestamp | None = None
    last_telemetry: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.subsystems:
            self.subsystems = {name: SubsystemState(name=name) for name in SUBSYSTEM_NAMES}
        if self.causal_graph.number_of_nodes() == 0:
            self.causal_graph = build_inverter_causal_graph(self.inverter_id)
        self.sync_graph()

    def sync_graph(self) -> None:
        """Mirror subsystem states and overall output health onto the causal DAG."""
        for name, sub in self.subsystems.items():
            if name in self.causal_graph:
                self.causal_graph.nodes[name]["health_score"] = round(sub.health_score, 2)
                self.causal_graph.nodes[name]["status"] = sub.status
                self.causal_graph.nodes[name]["anomaly_score"] = round(sub.anomaly_score, 4)
                self.causal_graph.nodes[name]["evidence"] = sub.evidence
        if "Grid_AC_Output" in self.causal_graph:
            self.causal_graph.nodes["Grid_AC_Output"]["health_score"] = round(self.health_index, 2)
            self.causal_graph.nodes["Grid_AC_Output"]["status"] = self.overall_status
            self.causal_graph.nodes["Grid_AC_Output"]["evidence"] = f"root_cause={self.root_cause}"

    def recompute_health_index(self) -> float:
        """Compute weighted inverter HealthIndex across its 4 subsystems."""
        weights = {
            "PV_Strings": 0.30,
            "DC_Bus_MPPT": 0.20,
            "Inverter_Core": 0.30,
            "Cooling_Thermal": 0.20,
        }
        score = sum(self.subsystems[k].health_score * w for k, w in weights.items())
        self.health_index = float(np.clip(score, 0.0, 100.0))
        if self.overall_status not in (HEALTH_STATUS_SENSOR_FAULT, HEALTH_STATUS_COMM_DROPOUT):
            self.overall_status = health_score_to_status(self.health_index)
        self.sync_graph()
        return self.health_index

    def get_upstream_chain(self, target_node: str = "Grid_AC_Output") -> list[str]:
        """Return upstream causal ancestors of target_node."""
        if target_node not in self.causal_graph:
            return []
        return sorted(nx.ancestors(self.causal_graph, target_node))


class PlantTwinState:
    """Fleet-level Digital Twin holding 22 InverterTwinState objects."""

    def __init__(self, plant_id: int, inverter_ids: list[str]) -> None:
        self.plant_id = int(plant_id)
        self.inverter_ids = list(inverter_ids)
        self.inverters: dict[str, InverterTwinState] = {
            inv_id: InverterTwinState(inverter_id=inv_id, plant_id=self.plant_id)
            for inv_id in self.inverter_ids
        }
        self.current_tick_idx: int | None = None
        self.current_timestamp: pd.Timestamp | None = None
        self.ticks_processed: int = 0

    def reset(self) -> None:
        """Reset all 22 inverter twins back to nominal baseline state."""
        self.inverters = {
            inv_id: InverterTwinState(inverter_id=inv_id, plant_id=self.plant_id)
            for inv_id in self.inverter_ids
        }
        self.current_tick_idx = None
        self.current_timestamp = None
        self.ticks_processed = 0

    def get_inverter(self, inverter_id: str) -> InverterTwinState:
        if inverter_id not in self.inverters:
            raise KeyError(f"Unknown inverter_id='{inverter_id}' for plant {self.plant_id}.")
        return self.inverters[inverter_id]

    def update_from_tick(
        self,
        tick_df: pd.DataFrame,
        timestamp: pd.Timestamp | None = None,
        tick_idx: int | None = None,
    ) -> None:
        """Update raw telemetry context and gap flags for all inverters at one tick.

        Downstream Phase 2 modules layer Sensor Guard, anomaly scores, and root-cause
        attribution on top of this updated twin state.
        """
        if tick_df.empty:
            return
        ts = timestamp if timestamp is not None else pd.Timestamp(tick_df["DATE_TIME"].iloc[0])
        t_idx = int(tick_idx) if tick_idx is not None else int(tick_df["tick_idx"].iloc[0])

        self.current_timestamp = ts
        self.current_tick_idx = t_idx
        self.ticks_processed += 1

        for row in tick_df.itertuples(index=False):
            inv_id = str(row.SOURCE_KEY)
            if inv_id not in self.inverters:
                continue
            inv = self.inverters[inv_id]
            is_missing = bool(getattr(row, "is_gen_missing", False))
            inv.is_missing = is_missing
            inv.last_tick_idx = t_idx
            inv.last_tick_ts = ts
            inv.last_telemetry = {
                "DC_POWER": _safe_float(getattr(row, "DC_POWER", np.nan)),
                "AC_POWER": _safe_float(getattr(row, "AC_POWER", np.nan)),
                "DAILY_YIELD": _safe_float(getattr(row, "DAILY_YIELD", np.nan)),
                "TOTAL_YIELD": _safe_float(getattr(row, "TOTAL_YIELD", np.nan)),
                "AMBIENT_TEMPERATURE": _safe_float(getattr(row, "AMBIENT_TEMPERATURE", np.nan)),
                "MODULE_TEMPERATURE": _safe_float(getattr(row, "MODULE_TEMPERATURE", np.nan)),
                "INVERTER_MODULE_TEMP": _safe_float(getattr(row, "INVERTER_MODULE_TEMP", np.nan)),
                "IRRADIATION": _safe_float(getattr(row, "IRRADIATION", np.nan)),
                "conv_eff": _safe_float(getattr(row, "conv_eff", np.nan)),
                "peer_ratio_ac": _safe_float(getattr(row, "peer_ratio_ac", np.nan)),
                "is_gen_missing": is_missing,
                "is_weather_missing": bool(getattr(row, "is_weather_missing", False)),
                "is_consecutive_gen": bool(getattr(row, "is_consecutive_gen", False)),
            }

            if is_missing:
                inv.overall_status = HEALTH_STATUS_COMM_DROPOUT
                inv.rul_frozen = True
            elif inv.overall_status == HEALTH_STATUS_COMM_DROPOUT:
                inv.overall_status = health_score_to_status(inv.health_index)
                inv.rul_frozen = False

            # Refresh weather context nodes on causal DAG.
            if "Weather_Irradiance" in inv.causal_graph:
                inv.causal_graph.nodes["Weather_Irradiance"]["evidence"] = (
                    f"{inv.last_telemetry['IRRADIATION']:.3f}"
                    if inv.last_telemetry["IRRADIATION"] is not None
                    else "NaN"
                )
            if "Weather_AmbientTemp" in inv.causal_graph:
                inv.causal_graph.nodes["Weather_AmbientTemp"]["evidence"] = (
                    f"{inv.last_telemetry['AMBIENT_TEMPERATURE']:.1f}°C"
                    if inv.last_telemetry["AMBIENT_TEMPERATURE"] is not None
                    else "NaN"
                )
            inv.sync_graph()

    def get_fleet_snapshot_df(self) -> pd.DataFrame:
        """Return a flat DataFrame summarizing all 22 inverter twins at current state."""
        rows: list[dict[str, Any]] = []
        for inv_id in self.inverter_ids:
            inv = self.inverters[inv_id]
            tel = inv.last_telemetry
            rows.append(
                {
                    "inverter_id": inv_id,
                    "plant_id": self.plant_id,
                    "health_index": round(inv.health_index, 2),
                    "overall_status": inv.overall_status,
                    "root_cause": inv.root_cause,
                    "rul_frozen": inv.rul_frozen,
                    "is_missing": inv.is_missing,
                    "dc_power": tel.get("DC_POWER"),
                    "ac_power": tel.get("AC_POWER"),
                    "inv_temp": tel.get("INVERTER_MODULE_TEMP"),
                    "irradiation": tel.get("IRRADIATION"),
                    "conv_eff": tel.get("conv_eff"),
                    "peer_ratio_ac": tel.get("peer_ratio_ac"),
                    "pv_health": round(inv.subsystems["PV_Strings"].health_score, 2),
                    "dc_health": round(inv.subsystems["DC_Bus_MPPT"].health_score, 2),
                    "core_health": round(inv.subsystems["Inverter_Core"].health_score, 2),
                    "cool_health": round(inv.subsystems["Cooling_Thermal"].health_score, 2),
                    "last_tick_ts": inv.last_tick_ts,
                }
            )
        return pd.DataFrame(rows)

    def clone(self) -> PlantTwinState:
        """Deep-clone full fleet state for mutation-isolated counterfactual simulation."""
        return copy.deepcopy(self)


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    f = float(val)
    return None if np.isnan(f) else f
