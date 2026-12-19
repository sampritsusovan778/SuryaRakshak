import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { EChartsOption } from 'echarts';
import { Bot, CheckCircle2, Download, PauseCircle, Pin, Trash2 } from 'lucide-react';
import { api, formatInr } from '../api';
import type { WhatIfResponse } from '../types';
import { EChartBox } from './EChartBox';

interface WhatIfOpsViewProps {
  selectedInv: string;
  onToast: (msg: string) => void;
}

export function WhatIfOpsView({ selectedInv, onToast }: WhatIfOpsViewProps) {
  const qc = useQueryClient();

  const [ambient, setAmbient] = useState(4.0);
  const [soiling, setSoiling] = useState(1.4);
  const [cooling, setCooling] = useState(85);
  const [delay, setDelay] = useState(2);
  const [tariff, setTariff] = useState(4.0);
  const [bayCap, setBayCap] = useState(2);
  const [operatorName, setOperatorName] = useState('O&M Lead');
  const [operatorNotes, setOperatorNotes] = useState('Verified causal DAG & bay availability.');
  const [whatIfData, setWhatIfData] = useState<WhatIfResponse | null>(null);
  const [simLoading, setSimLoading] = useState(false);

  // Debounced 150ms What-If simulation call on slider drags.
  useEffect(() => {
    if (!selectedInv) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      setSimLoading(true);
      try {
        const res = await api.whatIf({
          inverter_id: selectedInv,
          ambient_temp_delta_c: ambient,
          soiling_rate_multiplier: soiling,
          cooling_efficiency_pct: cooling,
          maintenance_delay_days: delay,
          tariff_inr_per_kwh: tariff,
          label: `+${ambient.toFixed(1)}°C · ${soiling.toFixed(1)}× · ${cooling}% cool`,
        });
        if (active) setWhatIfData(res);
      } catch (err) {
        console.error(err);
      } finally {
        if (active) setSimLoading(false);
      }
    }, 150);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [selectedInv, ambient, soiling, cooling, delay, tariff]);

  const pinsQuery = useQuery({
    queryKey: ['pins'],
    queryFn: api.getPins,
  });

  const scheduleQuery = useQuery({
    queryKey: ['schedule', bayCap, tariff, selectedInv],
    queryFn: () => api.schedule(bayCap, tariff, selectedInv),
    enabled: Boolean(selectedInv),
  });

  const chartOption = useMemo<EChartsOption>(() => {
    if (!whatIfData) return {};
    const days = Array.from({ length: whatIfData.params.horizon_days + 1 }, (_, i) => `D+${i}`);
    const palette = ['#ef4444', '#f59e0b', '#22c55e'];
    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: 'rgba(13,21,38,0.96)',
        borderColor: 'rgba(6,182,212,0.4)',
        textStyle: { color: '#e2e8f0', fontFamily: 'JetBrains Mono', fontSize: 11 },
      },
      legend: { top: 0, textStyle: { color: '#cbd5e1', fontSize: 10 } },
      grid: { left: 48, right: 18, top: 44, bottom: 26 },
      xAxis: {
        type: 'category',
        data: days,
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
      },
      yAxis: {
        type: 'value',
        min: 45,
        max: 102,
        splitLine: { lineStyle: { color: 'rgba(56,189,248,0.08)' } },
        axisLabel: { color: '#94a3b8', fontFamily: 'JetBrains Mono', fontSize: 10 },
      },
      series: whatIfData.strategies.map((s, idx) => ({
        name: `${s.strategy_name} (${formatInr(s.total_cost_inr)})`,
        type: 'line',
        smooth: true,
        data: s.daily_health_curve,
        lineStyle: { color: palette[idx] ?? '#06b6d4', width: 2.6 },
        symbolSize: 5,
        ...(idx === 0
          ? {
              markLine: {
                silent: true,
                symbol: 'none',
                lineStyle: { color: '#f87171', type: 'dashed' },
                label: { formatter: `H_crit ${whatIfData.params.h_crit}`, color: '#fca5a5' },
                data: [{ yAxis: whatIfData.params.h_crit }],
              },
            }
          : {}),
      })),
    };
  }, [whatIfData]);

  const handlePin = async () => {
    if (!selectedInv) return;
    await api.pinWhatIf({
      inverter_id: selectedInv,
      ambient_temp_delta_c: ambient,
      soiling_rate_multiplier: soiling,
      cooling_efficiency_pct: cooling,
      maintenance_delay_days: delay,
      tariff_inr_per_kwh: tariff,
      label: `+${ambient.toFixed(1)}°C / ${soiling.toFixed(1)}× / ${cooling}%`,
    });
    await qc.invalidateQueries({ queryKey: ['pins'] });
    onToast('Scenario pinned side-by-side (max 3).');
  };

  const handleClearPins = async () => {
    await api.deletePins();
    await qc.invalidateQueries({ queryKey: ['pins'] });
    onToast('Cleared pinned scenarios.');
  };

  const handleHitl = async (mode: 'approve' | 'defer') => {
    const action = whatIfData?.service_action ?? 'Scheduled Service';
    const payload = {
      inverter_id: selectedInv,
      operator_name: operatorName,
      notes: operatorNotes,
      action,
    };
    if (mode === 'approve') {
      await api.approveHitl(payload);
      onToast(`Work order APPROVED for ${selectedInv}.`);
    } else {
      await api.deferHitl(payload);
      onToast(`Work order DEFERRED for ${selectedInv}.`);
    }
    await qc.invalidateQueries({ queryKey: ['schedule'] });
  };

  const pins = pinsQuery.data ?? [];
  const sched = scheduleQuery.data;

  return (
    <div className="flex flex-col gap-4">
      {/* 5-Slider Counterfactual Console */}
      <section className="hud-panel hud-corner p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-[0.14em] text-cyan-200">
              14-Day Cloned-State What-If Optimizer · {selectedInv}
            </h2>
            <p className="text-xs text-slate-400">
              Deep-clones live twin state (zero mutation). Debounced counterfactual projections.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {simLoading && (
              <span className="font-mono-hud text-[10px] text-cyan-300">Simulating…</span>
            )}
            <button
              onClick={handlePin}
              className="flex items-center gap-1.5 rounded-lg border border-cyan-400/45 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-100 hover:bg-cyan-500/30"
            >
              <Pin className="h-3.5 w-3.5" /> Pin Scenario (max 3)
            </button>
          </div>
        </div>

        <div className="mb-4 grid grid-cols-1 gap-3 md:grid-cols-5">
          {[
            { label: 'Ambient Heatwave', value: `+${ambient.toFixed(1)}°C`, min: 0, max: 10, step: 0.5, cur: ambient, set: setAmbient },
            { label: 'Soiling Rate', value: `${soiling.toFixed(1)}×`, min: 1, max: 3, step: 0.1, cur: soiling, set: setSoiling },
            { label: 'Cooling Efficiency', value: `${cooling}%`, min: 50, max: 100, step: 5, cur: cooling, set: setCooling },
            { label: 'Maint. Delay', value: `${delay} d`, min: 0, max: 14, step: 1, cur: delay, set: setDelay },
            { label: 'Tariff (₹/kWh)', value: `₹${tariff.toFixed(2)}`, min: 2.5, max: 7.0, step: 0.25, cur: tariff, set: setTariff },
          ].map((sl) => (
            <div key={sl.label} className="rounded-lg border border-slate-800 bg-slate-900/65 p-2.5">
              <div className="mb-1.5 flex items-center justify-between text-[11px]">
                <span className="text-slate-300">{sl.label}</span>
                <span className="font-mono-hud font-bold text-cyan-300">{sl.value}</span>
              </div>
              <input
                type="range"
                min={sl.min}
                max={sl.max}
                step={sl.step}
                value={sl.cur}
                onChange={(e) => sl.set(Number(e.target.value))}
                className="hud-slider w-full"
              />
            </div>
          ))}
        </div>

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <div className="xl:col-span-6">
            <EChartBox option={chartOption} height={300} />
          </div>
          <div className="flex flex-col gap-3 xl:col-span-6">
            {whatIfData && (
              <>
                <div className="rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3.5 py-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-bold uppercase tracking-wider text-emerald-300">
                      Optimal: {whatIfData.recommended_strategy}
                    </span>
                    <span className="font-mono-hud rounded-full bg-emerald-500/20 px-2 py-0.5 text-[11px] font-bold text-emerald-200">
                      Save {formatInr(whatIfData.net_saved_inr)} · {whatIfData.downtime_avoided_days}d downtime avoided
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-emerald-100/85">{whatIfData.recommended_reason}</p>
                </div>

                <div className="overflow-x-auto rounded-lg border border-slate-800">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-900/90 text-[10px] uppercase text-slate-400">
                      <tr>
                        <th className="px-2.5 py-2">Strategy</th>
                        <th className="px-2 py-2">Final H</th>
                        <th className="px-2 py-2">Service</th>
                        <th className="px-2 py-2">Emerg. Risk</th>
                        <th className="px-2 py-2">Total (₹)</th>
                        <th className="px-2 py-2">Saved</th>
                      </tr>
                    </thead>
                    <tbody className="font-mono-hud divide-y divide-slate-800/80">
                      {whatIfData.strategies.map((s) => (
                        <tr
                          key={s.strategy_name}
                          className={
                            s.strategy_name === whatIfData.recommended_strategy
                              ? 'bg-emerald-500/8 text-emerald-100'
                              : 'text-slate-200'
                          }
                        >
                          <td className="px-2.5 py-2 font-sans font-medium">{s.strategy_name}</td>
                          <td className="px-2 py-2">{s.final_health.toFixed(1)}</td>
                          <td className="px-2 py-2">{formatInr(s.service_cost_inr)}</td>
                          <td className="px-2 py-2">{formatInr(s.emergency_risk_cost_inr)}</td>
                          <td className="px-2 py-2 font-bold">{formatInr(s.total_cost_inr)}</td>
                          <td className="px-2 py-2 text-emerald-300">
                            {formatInr(s.net_savings_vs_continue_inr)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {whatIfData.top_drivers.map((d) => (
                    <span
                      key={d}
                      className="rounded-full border border-cyan-500/25 bg-cyan-500/10 px-2.5 py-0.5 font-mono-hud text-[10px] text-cyan-200"
                    >
                      {d}
                    </span>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>

        {/* Pinned Scenarios Drawer */}
        {pins.length > 0 && (
          <div className="mt-4 border-t border-slate-800 pt-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Pinned Scenarios ({pins.length}/3)
              </span>
              <div className="flex gap-2">
                <a
                  href="/api/export/scenarios.csv"
                  className="flex items-center gap-1 rounded-md border border-cyan-500/35 px-2.5 py-1 text-[11px] text-cyan-200 hover:bg-cyan-500/15"
                >
                  <Download className="h-3 w-3" /> scenarios.csv
                </a>
                <button
                  onClick={handleClearPins}
                  className="flex items-center gap-1 rounded-md border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:border-red-400/50 hover:text-red-300"
                >
                  <Trash2 className="h-3 w-3" /> Clear
                </button>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
              {pins.map((p) => (
                <div key={p.pin_id} className="rounded-xl border border-cyan-500/20 bg-slate-900/75 p-3">
                  <div className="flex items-center justify-between">
                    <span className="font-mono-hud text-[11px] font-bold text-cyan-300">{p.label}</span>
                    <button
                      onClick={async () => {
                        await api.deletePins(p.pin_id);
                        await qc.invalidateQueries({ queryKey: ['pins'] });
                      }}
                      className="text-slate-500 hover:text-red-300"
                    >
                      ×
                    </button>
                  </div>
                  <div className="mt-1 text-xs font-semibold text-white">{p.recommended_strategy}</div>
                  <div className="font-mono-hud mt-1.5 flex justify-between text-[11px] text-slate-300">
                    <span>Best {formatInr(p.best_total_cost_inr)}</span>
                    <span className="text-emerald-300">Save {formatInr(p.net_savings_inr)}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* Bay-Capped Crew Maintenance Schedule */}
      <section className="hud-panel p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold uppercase tracking-[0.14em] text-cyan-200">
              Bay-Capped Crew Schedule (22 Inverters)
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-400">Daily Bay Cap:</span>
              <span className="font-mono-hud font-bold text-cyan-300">{bayCap}</span>
              <input
                type="range"
                min={1}
                max={4}
                step={1}
                value={bayCap}
                onChange={(e) => setBayCap(Number(e.target.value))}
                className="hud-slider w-24"
              />
            </div>
            <a
              href={`/api/export/schedule.csv?bay_cap=${bayCap}`}
              className="flex items-center gap-1 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25"
            >
              <Download className="h-3.5 w-3.5" /> schedule.csv
            </a>
          </div>
        </div>
        <div className="max-h-64 overflow-y-auto rounded-lg border border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-[#0d1526] text-[10px] uppercase text-slate-400">
              <tr>
                <th className="px-2.5 py-2">#</th>
                <th className="px-2 py-2">Inverter</th>
                <th className="px-2 py-2">Slot</th>
                <th className="px-2 py-2">Action</th>
                <th className="px-2 py-2">Health</th>
                <th className="px-2 py-2">RUL</th>
                <th className="px-2 py-2">Cost</th>
                <th className="px-2 py-2">Status</th>
              </tr>
            </thead>
            <tbody className="font-mono-hud divide-y divide-slate-800/75">
              {(sched?.schedule ?? []).map((o) => (
                <tr key={o.inverter_id} className={o.inverter_id === selectedInv ? 'bg-cyan-500/10' : ''}>
                  <td className="px-2.5 py-1.5 text-slate-400">{o.priority_rank}</td>
                  <td className="px-2 py-1.5 font-semibold text-white">{o.inverter_id}</td>
                  <td className="px-2 py-1.5">
                    <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] text-cyan-200">
                      D{o.assigned_day} · B{o.bay_slot}
                    </span>
                  </td>
                  <td className="px-2 py-1.5 font-sans text-slate-200">{o.recommended_action}</td>
                  <td className="px-2 py-1.5">{o.health_index.toFixed(1)}</td>
                  <td className="px-2 py-1.5">{o.rul_days.toFixed(1)}d</td>
                  <td className="px-2 py-1.5">{formatInr(o.est_cost_inr)}</td>
                  <td className="px-2 py-1.5">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                        o.status === 'APPROVED'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : o.status === 'DEFERRED'
                            ? 'bg-amber-500/20 text-amber-300'
                            : 'bg-slate-800 text-slate-300'
                      }`}
                    >
                      {o.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 4-Agent Neural Reasoning Stepper & HITL */}
      <section className="hud-panel hud-corner p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Bot className="h-4 w-4 text-cyan-300" />
            <h3 className="text-sm font-semibold uppercase tracking-[0.14em] text-cyan-200">
              4-Agent Reasoning Trace & HITL Approval
            </h3>
          </div>
          <a
            href={`/api/export/work-order.md?inverter_id=${encodeURIComponent(selectedInv)}`}
            className="flex items-center gap-1 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25"
          >
            <Download className="h-3.5 w-3.5" /> work-order.md
          </a>
        </div>

        <div className="grid grid-cols-1 gap-3 lg:grid-cols-4">
          {(sched?.agent_trace.steps ?? []).map((step, idx) => (
            <div key={step.agent_name} className="relative rounded-xl border border-cyan-500/25 bg-[#081020]/90 p-3">
              <div className="flex items-center justify-between">
                <span className="font-mono-hud text-[10px] font-bold text-cyan-300">
                  0{idx + 1} · {step.agent_name.toUpperCase()}
                </span>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono-hud text-[9px] text-slate-200">
                  {step.status}
                </span>
              </div>
              <div className="mt-1 text-[10px] text-slate-400">{step.role}</div>
              <p className="mt-2 text-xs leading-relaxed text-slate-200">{step.summary}</p>
              <details className="mt-2">
                <summary className="cursor-pointer font-mono-hud text-[10px] text-cyan-400">
                  Evidence ({step.evidence.length})
                </summary>
                <ul className="mt-1.5 space-y-1 text-[10px] text-slate-300">
                  {step.evidence.map((ev) => (
                    <li key={ev} className="rounded bg-slate-900/70 px-2 py-1 font-mono-hud">
                      {ev}
                    </li>
                  ))}
                </ul>
              </details>
            </div>
          ))}
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 rounded-xl border border-slate-800 bg-slate-900/65 p-3 md:grid-cols-12">
          <input
            value={operatorName}
            onChange={(e) => setOperatorName(e.target.value)}
            placeholder="Operator Name"
            className="rounded-lg border border-slate-700 bg-[#060b14] px-3 py-2 text-xs text-white outline-none focus:border-cyan-400 md:col-span-3"
          />
          <input
            value={operatorNotes}
            onChange={(e) => setOperatorNotes(e.target.value)}
            placeholder="Sign-off notes"
            className="rounded-lg border border-slate-700 bg-[#060b14] px-3 py-2 text-xs text-white outline-none focus:border-cyan-400 md:col-span-5"
          />
          <div className="flex gap-2 md:col-span-4">
            <button
              onClick={() => handleHitl('approve')}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-emerald-400/50 bg-emerald-500/20 px-3 py-2 text-xs font-bold text-emerald-200 hover:bg-emerald-500/35"
            >
              <CheckCircle2 className="h-3.5 w-3.5" /> Approve
            </button>
            <button
              onClick={() => handleHitl('defer')}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-amber-400/50 bg-amber-500/15 px-3 py-2 text-xs font-bold text-amber-200 hover:bg-amber-500/30"
            >
              <PauseCircle className="h-3.5 w-3.5" /> Defer
            </button>
          </div>
        </div>

        {(sched?.hitl_log?.length ?? 0) > 0 && (
          <div className="mt-3 space-y-1">
            {sched?.hitl_log.slice(0, 5).map((entry, idx) => (
              <div
                key={`${entry.timestamp}-${idx}`}
                className="flex flex-wrap items-center justify-between rounded-md bg-slate-900/50 px-3 py-1 font-mono-hud text-[10px] text-slate-300"
              >
                <span>
                  [{entry.decision}] {entry.inverter_id} · {entry.operator_name} — {entry.notes}
                </span>
                <span className="text-slate-500">{entry.timestamp}</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
