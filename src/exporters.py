"""CSV and Markdown work-order, schedule, and report exporters (U6)."""

from __future__ import annotations

import pandas as pd

from src.agent_pipeline import AgentPipelineTrace
from src.evaluator import BenchmarkReport
from src.what_if_simulator import WhatIfScenarioResult


def schedule_to_csv_bytes(schedule_df: pd.DataFrame) -> bytes:
    """Serialize 22-inverter crew schedule DataFrame to UTF-8 CSV bytes."""
    return schedule_df.to_csv(index=False).encode("utf-8")


def scenarios_to_csv_bytes(pinned_df: pd.DataFrame) -> bytes:
    """Serialize pinned What-If scenarios DataFrame to UTF-8 CSV bytes."""
    return pinned_df.to_csv(index=False).encode("utf-8")


def work_order_to_markdown(
    trace: AgentPipelineTrace,
    what_if_result: WhatIfScenarioResult | None = None,
    schedule_df: pd.DataFrame | None = None,
) -> str:
    """Render a complete Markdown work-order & 4-agent audit report."""
    lines = [
        f"# InfraRakshak-Solar Work Order — `{trace.inverter_id}`",
        "",
        f"- **Plant ID:** `{trace.plant_id}`",
        f"- **Recommended Strategy:** {trace.recommended_strategy}",
        f"- **HITL Approval Status:** `{trace.hitl_status}`",
    ]
    if trace.reviewed_by:
        lines.append(f"- **Reviewed By:** {trace.reviewed_by} ({trace.reviewed_at})")
    if trace.operator_notes:
        lines.append(f"- **Operator Notes:** {trace.operator_notes}")

    lines.extend(["", "## 4-Agent Reasoning Trace", ""])
    for step in trace.steps:
        lines.append(f"### {step.agent_name} Agent (`{step.status}`)")
        lines.append(f"*{step.role}*")
        lines.append("")
        lines.append(step.summary)
        if step.evidence:
            lines.append("")
            for ev in step.evidence:
                lines.append(f"- {ev}")
        if step.recommendation:
            lines.append(f"- **Recommendation:** {step.recommendation}")
        lines.append("")

    if what_if_result is not None:
        comp = what_if_result.to_comparison_df()
        lines.extend(["## 14-Day Counterfactual Comparison", "", _df_to_markdown(comp), ""])

    if schedule_df is not None and not schedule_df.empty:
        top = schedule_df.head(6)
        lines.extend(["## Top Priority Crew Schedule Snapshot", "", _df_to_markdown(top), ""])

    return "\n".join(lines).strip() + "\n"


def benchmark_to_markdown(report: BenchmarkReport) -> str:
    """Format BenchmarkReport into Markdown table for download/export."""
    return report.to_markdown()


def _df_to_markdown(df: pd.DataFrame) -> str:
    """Dependency-free Markdown table renderer (does not require tabulate)."""
    if df.empty:
        return "_No rows._"
    headers = [str(c) for c in df.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in df.itertuples(index=False, name=None):
        cells = [str(v) for v in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
