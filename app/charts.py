"""Dark-theme Plotly visualizers for the InfraRakshak-Solar Control Room."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from src.config import (
    HEALTH_STATUS_COMM_DROPOUT,
    HEALTH_STATUS_CRITICAL,
    HEALTH_STATUS_DEGRADED,
    HEALTH_STATUS_HEALTHY,
    HEALTH_STATUS_SENSOR_FAULT,
    HEALTH_STATUS_WARNING,
)
from src.rul_forecaster import RULForecast
from src.twin_state import InverterTwinState
from src.what_if_simulator import (
    STRATEGY_CONTINUE,
    STRATEGY_DERATE,
    STRATEGY_SERVICE,
    WhatIfScenarioResult,
)

STATUS_COLORS: dict[str, str] = {
    HEALTH_STATUS_HEALTHY: "#22c55e",
    HEALTH_STATUS_WARNING: "#f59e0b",
    HEALTH_STATUS_DEGRADED: "#f97316",
    HEALTH_STATUS_CRITICAL: "#ef4444",
    HEALTH_STATUS_SENSOR_FAULT: "#a855f7",
    HEALTH_STATUS_COMM_DROPOUT: "#64748b",
}

_DAG_LAYOUT: dict[str, tuple[float, float]] = {
    "Weather_Irradiance": (0.0, 1.0),
    "Weather_AmbientTemp": (0.0, -0.35),
    "PV_Strings": (1.5, 0.85),
    "Cooling_Thermal": (1.5, -0.55),
    "DC_Bus_MPPT": (3.0, 0.85),
    "Inverter_Core": (4.5, 0.2),
    "Grid_AC_Output": (6.0, 0.2),
}


def _apply_dark_layout(fig: go.Figure, title: str, height: int = 340) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(size=15, color="#e2e8f0")),
        template="plotly_dark",
        paper_bgcolor="#0f172a",
        plot_bgcolor="#111827",
        font=dict(color="#cbd5e1", size=12),
        height=height,
        margin=dict(l=40, r=24, t=48, b=36),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
    )
    return fig


def build_causal_dag_figure(inv_twin: InverterTwinState) -> go.Figure:
    """Render NetworkX causal dependency DAG highlighting the active root-cause node."""
    g = inv_twin.causal_graph
    fig = go.Figure()

    # Draw directed edges as crisp connectors + mid-edge labels.
    for u, v, data in g.edges(data=True):
        if u not in _DAG_LAYOUT or v not in _DAG_LAYOUT:
            continue
        x0, y0 = _DAG_LAYOUT[u]
        x1, y1 = _DAG_LAYOUT[v]
        is_fault_edge = inv_twin.root_cause != "NONE" and (
            u == inv_twin.root_cause or v == inv_twin.root_cause
        )
        fig.add_trace(
            go.Scatter(
                x=[x0, x1],
                y=[y0, y1],
                mode="lines",
                line=dict(
                    color="#f97316" if is_fault_edge else "#475569",
                    width=3.5 if is_fault_edge else 2.0,
                ),
                hoverinfo="text",
                text=f"{u} → {v} ({data.get('mechanism', '')})",
                showlegend=False,
            )
        )
        # Arrowhead annotation
        fig.add_annotation(
            x=x0 + 0.72 * (x1 - x0),
            y=y0 + 0.72 * (y1 - y0),
            ax=x0 + 0.45 * (x1 - x0),
            ay=y0 + 0.45 * (y1 - y0),
            xref="x",
            yref="y",
            axref="x",
            ayref="y",
            showarrow=True,
            arrowhead=3,
            arrowsize=1.1,
            arrowwidth=2,
            arrowcolor="#f97316" if is_fault_edge else "#64748b",
        )

    # Draw nodes with status color and health badges.
    xs, ys, colors, sizes, texts, hovers, borders = [], [], [], [], [], [], []
    for node, attrs in g.nodes(data=True):
        if node not in _DAG_LAYOUT:
            continue
        x, y = _DAG_LAYOUT[node]
        status = str(attrs.get("status", HEALTH_STATUS_HEALTHY))
        score = attrs.get("health_score", 100.0)
        kind = attrs.get("kind", "subsystem")
        is_root = node == inv_twin.root_cause
        color = "#38bdf8" if kind == "context" else STATUS_COLORS.get(status, "#64748b")
        if is_root:
            color = "#ef4444"
        xs.append(x)
        ys.append(y)
        colors.append(color)
        sizes.append(48 if is_root else (40 if kind == "subsystem" else 34))
        borders.append("#fef08a" if is_root else "#e2e8f0")
        short = attrs.get("label", node).replace(" (", "\n(")
        texts.append(f"<b>{short}</b><br>{score:.0f}%" if kind != "context" else f"<b>{short}</b>")
        hovers.append(
            f"<b>{node}</b><br>Status: {status}<br>Health: {score:.1f}%<br>"
            f"Evidence: {attrs.get('evidence', 'n/a')}"
        )

    fig.add_trace(
        go.Scatter(
            x=xs,
            y=ys,
            mode="markers+text",
            marker=dict(size=sizes, color=colors, line=dict(width=2.5, color=borders)),
            text=texts,
            textposition="bottom center",
            textfont=dict(size=10, color="#f8fafc"),
            hoverinfo="text",
            hovertext=hovers,
            showlegend=False,
        )
    )

    _apply_dark_layout(
        fig,
        f"Causal Dependency Graph — {inv_twin.inverter_id} (Root Cause: {inv_twin.root_cause})",
        height=330,
    )
    fig.update_xaxes(visible=False, range=[-0.7, 6.7])
    fig.update_yaxes(visible=False, range=[-1.2, 1.55])
    return fig


def build_dc_tracking_figure(history_df: pd.DataFrame, inverter_id: str) -> go.Figure:
    """Plot recent Actual DC Power vs. Ridge Expected-DC with anomaly alert markers."""
    fig = go.Figure()
    if history_df.empty:
        return _apply_dark_layout(fig, f"DC Power Tracking — {inverter_id}", height=300)

    df = history_df[history_df["SOURCE_KEY"] == inverter_id].sort_values("tick_idx")
    if df.empty:
        return _apply_dark_layout(fig, f"DC Power Tracking — {inverter_id}", height=300)

    ts = df["DATE_TIME"]
    dc_col = "DC_POWER_CLEAN" if "DC_POWER_CLEAN" in df.columns else "DC_POWER"
    fig.add_trace(
        go.Scatter(
            x=ts,
            y=df[dc_col],
            name="Actual DC (W)",
            line=dict(color="#38bdf8", width=2.2),
        )
    )
    if "expected_dc" in df.columns:
        fig.add_trace(
            go.Scatter(
                x=ts,
                y=df["expected_dc"],
                name="Ridge Expected DC (W)",
                line=dict(color="#94a3b8", width=1.8, dash="dash"),
            )
        )
    if "anomaly_alert" in df.columns:
        alerts = df[df["anomaly_alert"].astype(bool)]
        if not alerts.empty:
            fig.add_trace(
                go.Scatter(
                    x=alerts["DATE_TIME"],
                    y=alerts[dc_col],
                    mode="markers",
                    name="Persisted Alert",
                    marker=dict(color="#ef4444", size=9, symbol="diamond"),
                )
            )
    if "sensor_status" in df.columns:
        sf = df[df["sensor_status"] == HEALTH_STATUS_SENSOR_FAULT]
        if not sf.empty:
            fig.add_trace(
                go.Scatter(
                    x=sf["DATE_TIME"],
                    y=sf[dc_col],
                    mode="markers",
                    name="Sensor Fault (Guarded)",
                    marker=dict(color="#a855f7", size=9, symbol="x"),
                )
            )

    _apply_dark_layout(fig, f"DC Actual vs. Expected — {inverter_id}", height=300)
    fig.update_yaxes(title_text="DC Power (W)")
    return fig


def build_rul_band_figure(fc: RULForecast) -> go.Figure:
    """Plot 30-day degradation forecast with 200-iter bootstrap 90% CI band and H_crit."""
    fig = go.Figure()
    days = fc.trajectory_days
    fig.add_trace(
        go.Scatter(
            x=days,
            y=fc.trajectory_p95,
            mode="lines",
            line=dict(width=0),
            showlegend=False,
            hoverinfo="skip",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=days,
            y=fc.trajectory_p5,
            mode="lines",
            line=dict(width=0),
            fill="tonexty",
            fillcolor="rgba(56, 189, 248, 0.22)",
            name="90% Bootstrap CI (p5–p95)",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=days,
            y=fc.trajectory_median,
            mode="lines",
            line=dict(color="#38bdf8", width=2.8),
            name="Projected Median Health",
        )
    )
    fig.add_hline(
        y=fc.h_crit,
        line_dash="dot",
        line_color="#ef4444",
        annotation_text=f"H_crit = {fc.h_crit:.0f}",
        annotation_position="top right",
    )

    tag = " [FROZEN — SENSOR GUARD]" if fc.rul_frozen else ""
    _apply_dark_layout(
        fig,
        f"RUL Forecast — {fc.inverter_id}: {fc.rul_days_point:.1f}d "
        f"[{fc.rul_ci_low_90:.1f}–{fc.rul_ci_high_90:.1f}d]{tag}",
        height=330,
    )
    fig.update_xaxes(title_text="Days Forward")
    fig.update_yaxes(title_text="Health Index", range=[40, 103])
    return fig


def build_what_if_figure(result: WhatIfScenarioResult) -> go.Figure:
    """Compare 14-day projected health trajectories across the 3 maintenance strategies."""
    fig = go.Figure()
    days = list(range(result.params.horizon_days + 1))
    palette = {
        STRATEGY_CONTINUE: "#ef4444",
        STRATEGY_DERATE: "#f59e0b",
        STRATEGY_SERVICE: "#22c55e",
    }
    for name, outcome in result.strategies.items():
        fig.add_trace(
            go.Scatter(
                x=days,
                y=outcome.daily_health_curve,
                mode="lines+markers",
                marker=dict(size=4),
                name=f"{name} (₹{outcome.total_cost_inr:,.0f})",
                line=dict(color=palette.get(name, "#38bdf8"), width=2.6),
            )
        )
    fig.add_hline(
        y=result.params.h_crit,
        line_dash="dot",
        line_color="#f87171",
        annotation_text=f"H_crit = {result.params.h_crit:.0f}",
        annotation_position="bottom right",
    )
    _apply_dark_layout(
        fig,
        f"14-Day Counterfactual Health — {result.inverter_id} (Best: {result.recommended_strategy})",
        height=340,
    )
    fig.update_xaxes(title_text="Days Ahead")
    fig.update_yaxes(title_text="Projected Health Index", range=[45, 102])
    return fig


def build_alarm_comparison_figure(
    naive_total: int,
    naive_cloud: int,
    ir_total: int,
    ir_cloud: int,
) -> go.Figure:
    """Bar chart contrasting static Naive SCADA alarms vs. InfraRakshak persisted alerts."""
    fig = go.Figure(
        data=[
            go.Bar(
                name="Naive Static SCADA",
                x=["Total Alarms", "Cloud-Pass False Alarms"],
                y=[naive_total, naive_cloud],
                marker_color="#ef4444",
                text=[naive_total, naive_cloud],
                textposition="outside",
            ),
            go.Bar(
                name="InfraRakshak Hybrid AI",
                x=["Total Alarms", "Cloud-Pass False Alarms"],
                y=[ir_total, ir_cloud],
                marker_color="#22c55e",
                text=[ir_total, ir_cloud],
                textposition="outside",
            ),
        ]
    )
    fig.update_layout(barmode="group")
    _apply_dark_layout(fig, "Alarm Noise Reduction: Naive SCADA vs. InfraRakshak", height=290)
    fig.update_yaxes(title_text="Alert Count")
    return fig
