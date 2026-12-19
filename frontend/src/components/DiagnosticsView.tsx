import { useMemo } from 'react';
import type { EChartsOption } from 'echarts';
import { ShieldAlert, Snowflake } from 'lucide-react';
import { statusColor } from '../api';
import type { DiagnosticsPayload } from '../types';
import { EChartBox } from './EChartBox';

interface DiagnosticsViewProps {
  diagnostics: DiagnosticsPayload | undefined;
}

export function DiagnosticsView({ diagnostics }: DiagnosticsViewProps) {
  const rulOption = useMemo<EChartsOption>(() => {
    const r = diagnostics?.rul;
    if (!r) return {};
    const days = r.trajectory_days.map((d) => `D+${d}`);
    // Build lower + delta stacked band for smooth p5-p95 confidence fan.
    const bandWidth = r.trajectory_p95.map((hi, i) =>
      Math.max(0, Number((hi - (r.trajectory_p5[i] ?? 0)).toFixed(2))),
    );
    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(13,21,38,0.96)',
        borderColor: 'rgba(6,182,212,0.4)',
        textStyle: { color: '#e2e8f0', fontFamily: 'JetBrains Mono', fontSize: 11 },
      },
      legend: { top: 0, right: 8, textStyle: { color: '#94a3b8', fontSize: 11 } },
      grid: { left: 48, right: 20, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: days,
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
      },
      yAxis: {
        type: 'value',
        min: 40,
        max: 102,
        splitLine: { lineStyle: { color: 'rgba(56,189,248,0.08)' } },
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
      },
      series: [
        {
          name: 'p5',
          type: 'line',
          data: r.trajectory_p5,
          lineStyle: { opacity: 0 },
          symbol: 'none',
          stack: 'ci',
          silent: true,
        },
        {
          name: '90% Bootstrap CI (p5–p95)',
          type: 'line',
          data: bandWidth,
          lineStyle: { opacity: 0 },
          areaStyle: { color: 'rgba(6,182,212,0.22)' },
          symbol: 'none',
          stack: 'ci',
        },
        {
          name: 'Projected Median Health',
          type: 'line',
          data: r.trajectory_median,
          smooth: true,
          symbol: 'none',
          lineStyle: { color: r.rul_frozen ? '#a855f7' : '#06b6d4', width: 2.8 },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: '#ef4444', type: 'dashed', width: 2 },
            label: { formatter: `H_crit = ${r.h_crit}`, color: '#fca5a5', fontFamily: 'JetBrains Mono' },
            data: [{ yAxis: r.h_crit }],
          },
        },
      ],
    };
  }, [diagnostics]);

  const gaugeOption = useMemo<EChartsOption>(() => {
    const pct = Math.round((diagnostics?.rul.p_fail_7d ?? 0) * 1000) / 10;
    return {
      backgroundColor: 'transparent',
      series: [
        {
          type: 'gauge',
          startAngle: 210,
          endAngle: -30,
          min: 0,
          max: 100,
          progress: { show: true, width: 14, roundCap: true },
          axisLine: { lineStyle: { width: 14, color: [[1, 'rgba(30,41,59,0.9)']] } },
          pointer: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
          axisLabel: { show: false },
          title: { offsetCenter: [0, '36%'], color: '#94a3b8', fontSize: 11 },
          detail: {
            valueAnimation: true,
            offsetCenter: [0, '-4%'],
            fontSize: 28,
            fontFamily: 'JetBrains Mono',
            fontWeight: 700,
            color: pct >= 50 ? '#ef4444' : pct >= 20 ? '#f59e0b' : '#22c55e',
            formatter: '{value}%',
          },
          itemStyle: { color: pct >= 50 ? '#ef4444' : pct >= 20 ? '#f59e0b' : '#22c55e' },
          data: [{ value: pct, name: 'P(Fail ≤ 7d)' }],
        },
      ],
    };
  }, [diagnostics]);

  const alarmOption = useMemo<EChartsOption>(() => {
    const ac = diagnostics?.alarm_comparison;
    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(13,21,38,0.96)',
        borderColor: 'rgba(6,182,212,0.4)',
        textStyle: { color: '#e2e8f0', fontFamily: 'JetBrains Mono', fontSize: 11 },
      },
      legend: { top: 0, right: 8, textStyle: { color: '#94a3b8', fontSize: 11 } },
      grid: { left: 48, right: 16, top: 36, bottom: 28 },
      xAxis: {
        type: 'category',
        data: ['Total Alerts', 'Cloud-Pass False Alarms'],
        axisLabel: { color: '#cbd5e1', fontSize: 11 },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: 'rgba(56,189,248,0.08)' } },
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
      },
      series: [
        {
          name: 'Naive Static SCADA',
          type: 'bar',
          data: [ac?.naive_total ?? 0, ac?.naive_cloud ?? 0],
          itemStyle: { color: '#ef4444', borderRadius: [6, 6, 0, 0] },
          label: { show: true, position: 'top', color: '#fca5a5', fontFamily: 'JetBrains Mono' },
        },
        {
          name: 'InfraRakshak Hybrid AI',
          type: 'bar',
          data: [ac?.infrarakshak_total ?? 0, ac?.infrarakshak_cloud ?? 0],
          itemStyle: { color: '#22c55e', borderRadius: [6, 6, 0, 0] },
          label: { show: true, position: 'top', color: '#86efac', fontFamily: 'JetBrains Mono' },
        },
      ],
    };
  }, [diagnostics]);

  if (!diagnostics) {
    return <div className="h-96 animate-pulse rounded-xl bg-slate-800/40" />;
  }

  return (
    <div className="flex flex-col gap-4">
      {/* Sensor Guard Active Frozen Banner */}
      {diagnostics.sensor_guard.rul_frozen && (
        <div className="hud-panel flex flex-wrap items-center justify-between gap-3 border-purple-400/60 bg-purple-950/35 px-4 py-3 shadow-[0_0_24px_rgba(168,85,247,0.3)]">
          <div className="flex items-center gap-3">
            <Snowflake className="beacon-pulse h-5 w-5 text-purple-300" />
            <div>
              <div className="font-mono-hud text-xs font-bold uppercase tracking-wider text-purple-200">
                RUL FROZEN — IMPUTED TELEMETRY ACTIVE
              </div>
              <div className="text-xs text-purple-100/80">
                Sensor Guard intercepted `{diagnostics.sensor_guard.sensor_fault_reason || diagnostics.sensor_guard.sensor_status}` before ML inference. Degradation decay halted.
              </div>
            </div>
          </div>
          <span className="flex items-center gap-1.5 rounded-full bg-purple-500/25 px-3 py-1 font-mono-hud text-[11px] font-bold text-purple-200 ring-1 ring-purple-400/50">
            <ShieldAlert className="h-3.5 w-3.5" />
            {diagnostics.sensor_guard.sensor_status}
          </span>
        </div>
      )}

      {/* 4 Subsystem Health HUD Bars */}
      <section className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
        {diagnostics.subsystems.map((sub) => {
          const clr = statusColor(sub.status);
          return (
            <div key={sub.name} className="hud-panel p-3.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-200">{sub.name}</span>
                <span
                  className="rounded px-1.5 py-0.5 font-mono-hud text-[9px] font-bold"
                  style={{ backgroundColor: `${clr}22`, color: clr }}
                >
                  {sub.status}
                </span>
              </div>
              <div className="font-mono-hud mt-1.5 flex items-baseline justify-between">
                <span className="text-2xl font-bold text-white">{sub.health_score.toFixed(1)}%</span>
                <span className="text-[10px] text-slate-400">
                  anom {sub.anomaly_score.toFixed(2)}
                </span>
              </div>
              <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full rounded-full transition-all duration-500"
                  style={{
                    width: `${Math.max(0, Math.min(100, sub.health_score))}%`,
                    backgroundColor: clr,
                    boxShadow: `0 0 12px ${clr}88`,
                  }}
                />
              </div>
              <div className="font-mono-hud mt-1.5 truncate text-[10px] text-slate-400">
                {sub.evidence || 'Nominal'}
              </div>
            </div>
          );
        })}
      </section>

      {/* RUL Fan + P(Fail 7d) Radial Gauge */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <section className="hud-panel hud-corner p-4 xl:col-span-8">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-cyan-200">
                Bootstrap RUL Confidence Band · {diagnostics.inverter_id}
              </h3>
              <p className="text-[11px] text-slate-400">
                200-iteration residual bootstrap to H_crit = {diagnostics.rul.h_crit} ({diagnostics.rul.n_samples} clean samples)
              </p>
            </div>
            <div className="font-mono-hud rounded-lg border border-cyan-500/25 bg-slate-900/70 px-3 py-1.5 text-right">
              <div className="text-sm font-bold text-cyan-300">
                RUL {diagnostics.rul.rul_median_days.toFixed(1)}d
              </div>
              <div className="text-[10px] text-slate-400">
                90% CI [{diagnostics.rul.rul_p5_days.toFixed(1)}–{diagnostics.rul.rul_p95_days.toFixed(1)}d] · {diagnostics.rul.slope_per_day >= 0 ? '+' : ''}
                {diagnostics.rul.slope_per_day.toFixed(2)}/d
              </div>
            </div>
          </div>
          <EChartBox option={rulOption} height={310} />
        </section>

        <section className="hud-panel flex flex-col justify-between p-4 xl:col-span-4">
          <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-cyan-200">
            7-Day Failure Risk
          </h3>
          <EChartBox option={gaugeOption} height={240} />
          <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-3 py-2 text-center font-mono-hud text-xs text-slate-300">
            Status: <span className="font-bold text-white">{diagnostics.rul.status_note}</span>
          </div>
        </section>
      </div>

      {/* Alarm Noise Reduction Chart */}
      <section className="hud-panel p-4">
        <h3 className="mb-1 text-xs font-semibold uppercase tracking-[0.14em] text-cyan-200">
          Alarm Noise Reduction: Naive SCADA vs. InfraRakshak Hybrid AI
        </h3>
        <EChartBox option={alarmOption} height={250} />
      </section>
    </div>
  );
}
