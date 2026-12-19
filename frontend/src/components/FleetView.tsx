import { useMemo } from 'react';
import type { EChartsOption } from 'echarts';
import { AlertCircle } from 'lucide-react';
import { statusColor } from '../api';
import type { DiagnosticsPayload, EngineStatePayload } from '../types';
import { CausalDag } from './CausalDag';
import { EChartBox } from './EChartBox';

interface FleetViewProps {
  state: EngineStatePayload | undefined;
  diagnostics: DiagnosticsPayload | undefined;
  selectedInv: string;
  onSelectInv: (invId: string) => void;
}

function MiniSparkline({ points, color }: { points: number[]; color: string }) {
  if (points.length < 2) {
    return <div className="h-4 w-full rounded bg-slate-800/40" />;
  }
  const min = Math.min(...points, 60);
  const max = Math.max(...points, 100);
  const span = Math.max(max - min, 1);
  const coords = points
    .map((v, i) => {
      const x = (i / (points.length - 1)) * 100;
      const y = 18 - ((v - min) / span) * 16;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  return (
    <svg viewBox="0 0 100 20" className="h-4 w-full overflow-visible">
      <polyline fill="none" stroke={color} strokeWidth="2" points={coords} strokeLinejoin="round" />
    </svg>
  );
}

export function FleetView({ state, diagnostics, selectedInv, onSelectInv }: FleetViewProps) {
  const dcOption = useMemo<EChartsOption>(() => {
    const ts = diagnostics?.timeseries ?? [];
    const labels = ts.map((p) => p.timestamp.slice(11, 16));
    const actual = ts.map((p) => p.dc_actual);
    const expected = ts.map((p) => p.dc_expected);
    const alerts = ts
      .map((p, idx) => (p.anomaly_alert && p.dc_actual !== null ? [idx, p.dc_actual] : null))
      .filter((x): x is [number, number] => x !== null);
    const sensorFaults = ts
      .map((p, idx) =>
        p.sensor_status === 'SENSOR_FAULT' && p.dc_actual !== null ? [idx, p.dc_actual] : null,
      )
      .filter((x): x is [number, number] => x !== null);

    // Translucent cyan vertical bands for cloud-pass events.
    const cloudAreas: Array<Array<{ xAxis: number }>> = [];
    let start: number | null = null;
    ts.forEach((p, idx) => {
      if (p.is_cloud_event && start === null) start = idx;
      if (!p.is_cloud_event && start !== null) {
        cloudAreas.push([{ xAxis: start }, { xAxis: idx - 1 }]);
        start = null;
      }
    });
    if (start !== null) cloudAreas.push([{ xAxis: start }, { xAxis: ts.length - 1 }]);

    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(13,21,38,0.96)',
        borderColor: 'rgba(6,182,212,0.4)',
        textStyle: { color: '#e2e8f0', fontFamily: 'JetBrains Mono', fontSize: 11 },
      },
      legend: {
        top: 0,
        right: 8,
        textStyle: { color: '#94a3b8', fontSize: 11 },
      },
      grid: { left: 48, right: 18, top: 34, bottom: 26 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
        axisLine: { lineStyle: { color: 'rgba(56,189,248,0.2)' } },
      },
      yAxis: {
        type: 'value',
        name: 'W',
        nameTextStyle: { color: '#94a3b8', fontSize: 10 },
        splitLine: { lineStyle: { color: 'rgba(56,189,248,0.08)' } },
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
      },
      series: [
        {
          name: 'Actual DC (W)',
          type: 'line',
          data: actual,
          smooth: true,
          symbol: 'none',
          lineStyle: { color: '#06b6d4', width: 2.5 },
          areaStyle: { color: 'rgba(6,182,212,0.14)' },
          markArea: {
            silent: true,
            itemStyle: { color: 'rgba(56,189,248,0.10)' },
            data: cloudAreas as never,
          },
        },
        {
          name: 'Ridge Expected DC (W)',
          type: 'line',
          data: expected,
          smooth: true,
          symbol: 'none',
          lineStyle: { color: '#f59e0b', width: 2, type: 'dashed' },
        },
        {
          name: 'Persisted Alert',
          type: 'scatter',
          data: alerts,
          symbol: 'diamond',
          symbolSize: 11,
          itemStyle: { color: '#ef4444', borderColor: '#fee2e2', borderWidth: 1 },
        },
        {
          name: 'Sensor Fault',
          type: 'scatter',
          data: sensorFaults,
          symbol: 'rect',
          symbolSize: 9,
          itemStyle: { color: '#a855f7', borderColor: '#f3e8ff', borderWidth: 1 },
        },
      ],
    };
  }, [diagnostics]);

  const fleet = state?.fleet ?? [];

  return (
    <div className="flex flex-col gap-4">
      {/* 22-Inverter Spatial Array Grid */}
      <section className="hud-panel hud-corner p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-[0.14em] text-cyan-200">
              22-Inverter Spatial Digital Twin Array
            </h2>
            <p className="text-xs text-slate-400">
              Click any inverter node to focus causal DAG, residuals, and RUL prognostics
            </p>
          </div>
          <div className="flex flex-wrap gap-2 text-[10px] font-mono-hud">
            {[
              ['HEALTHY', '#22c55e'],
              ['WARNING', '#f59e0b'],
              ['DEGRADED', '#f97316'],
              ['CRITICAL', '#ef4444'],
              ['SENSOR_FAULT', '#a855f7'],
              ['COMM_DROPOUT', '#64748b'],
            ].map(([label, clr]) => (
              <span key={label} className="flex items-center gap-1 rounded-full bg-slate-900/70 px-2 py-0.5 text-slate-300">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: clr }} />
                {label}
              </span>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6">
          {fleet.map((inv) => {
            const clr = statusColor(inv.overall_status);
            const active = inv.inverter_id === selectedInv;
            const faultPulse =
              inv.overall_status === 'CRITICAL' ||
              inv.overall_status === 'SENSOR_FAULT' ||
              inv.anomaly_alert;
            return (
              <button
                key={inv.inverter_id}
                onClick={() => onSelectInv(inv.inverter_id)}
                className={`relative rounded-xl border p-2.5 text-left transition ${
                  active
                    ? 'border-cyan-400 bg-cyan-500/12 shadow-[0_0_18px_rgba(6,182,212,0.3)]'
                    : 'border-slate-700/75 bg-[#091120]/85 hover:border-cyan-500/45'
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-mono-hud truncate text-[10px] font-semibold text-slate-300">
                    {inv.inverter_id.slice(0, 10)}
                  </span>
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${faultPulse ? 'beacon-pulse' : ''}`}
                    style={{ backgroundColor: clr }}
                  />
                </div>
                <div className="font-mono-hud mt-1 flex items-baseline justify-between">
                  <span className="text-lg font-bold text-white">{inv.health_index.toFixed(1)}</span>
                  <span className="text-[10px] text-slate-400">
                    {inv.dc_actual !== null ? `${inv.dc_actual.toFixed(0)}W` : 'NaN'}
                  </span>
                </div>
                <MiniSparkline points={inv.sparkline} color={clr} />
                <div
                  className="mt-1 truncate rounded px-1.5 py-0.5 text-center font-mono-hud text-[9px] font-bold"
                  style={{ backgroundColor: `${clr}22`, color: clr }}
                >
                  {inv.root_cause !== 'NONE' ? inv.root_cause : inv.overall_status}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* Causal DAG + Live Telemetry Chart */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <section className="hud-panel p-3.5 xl:col-span-7">
          {diagnostics ? (
            <CausalDag
              nodes={diagnostics.causal_graph.nodes}
              edges={diagnostics.causal_graph.edges}
              rootCause={diagnostics.root_cause}
            />
          ) : (
            <div className="h-[340px] animate-pulse rounded-xl bg-slate-800/40" />
          )}
        </section>

        <section className="hud-panel p-3.5 xl:col-span-5">
          <div className="mb-1 flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-cyan-200">
              Live Telemetry · {selectedInv}
            </h3>
            <span className="font-mono-hud text-[10px] text-slate-400">
              Shaded = Cloud Pass
            </span>
          </div>
          <EChartBox option={dcOption} height={305} />
        </section>
      </div>

      {/* Live Alert Feed */}
      {(state?.alert_feed?.length ?? 0) > 0 && (
        <section className="hud-panel p-3.5">
          <div className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.14em] text-amber-300">
            <AlertCircle className="h-4 w-4" />
            Live Persisted Event Feed
          </div>
          <div className="max-h-40 space-y-1.5 overflow-y-auto pr-1">
            {state?.alert_feed.slice(0, 12).map((ev, i) => (
              <div
                key={`${ev.tick_idx}-${ev.inverter_id}-${i}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/65 px-3 py-1.5 text-xs"
              >
                <div className="flex items-center gap-2">
                  <span
                    className="rounded px-1.5 py-0.5 font-mono-hud text-[10px] font-bold"
                    style={{
                      backgroundColor: `${statusColor(ev.severity)}25`,
                      color: statusColor(ev.severity),
                    }}
                  >
                    {ev.severity}
                  </span>
                  <span className="font-mono-hud font-semibold text-white">{ev.inverter_id}</span>
                  <span className="text-slate-300">{ev.root_cause}</span>
                </div>
                <div className="font-mono-hud text-[10px] text-slate-400">
                  {ev.evidence} · {ev.timestamp.slice(11, 19)}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
