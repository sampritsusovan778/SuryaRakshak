import { useState } from 'react';
import { Download, Lock, Play, ShieldCheck, X } from 'lucide-react';
import { api } from '../api';
import type { AuditGroundTruthResponse, BenchmarkResponse } from '../types';

interface EvaluatorViewProps {
  onToast: (msg: string) => void;
}

export function EvaluatorView({ onToast }: EvaluatorViewProps) {
  const [report, setReport] = useState<BenchmarkResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [auditOpen, setAuditOpen] = useState(false);
  const [auditData, setAuditData] = useState<AuditGroundTruthResponse | null>(null);

  const runBenchmark = async () => {
    setRunning(true);
    try {
      const res = await api.evaluate();
      setReport(res);
      onToast('Zero-leakage chronological benchmark completed.');
    } catch (err) {
      onToast(`Benchmark failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRunning(false);
    }
  };

  const openAuditDrawer = async () => {
    const res = await api.auditGroundTruth();
    setAuditData(res);
    setAuditOpen(true);
  };

  const heroKeys = [
    'F1 Score',
    'Cloud FA Rate',
    'Rain-Drop False Spikes (P1)',
    'Root-Cause Accuracy',
    'RUL MAE (days)',
    'Plant 2 Smoke Check',
  ];

  return (
    <div className="flex flex-col gap-4">
      <section className="hud-panel hud-corner p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-[0.14em] text-cyan-200">
              Zero-Leakage Chronological Evaluator
            </h2>
            <p className="text-xs text-slate-400">
              All metrics are computed live via `POST /api/evaluate` (Days 1–10 fit / Days 11–34 blind stress). GroundTruthLog opens strictly post-inference.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              disabled={running}
              onClick={runBenchmark}
              className="flex items-center gap-2 rounded-lg border border-cyan-400/60 bg-cyan-500/20 px-4 py-2 text-xs font-bold text-cyan-100 shadow-[0_0_16px_rgba(6,182,212,0.25)] hover:bg-cyan-500/35 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {running ? 'Running Blind Benchmark…' : 'Run Chronological Benchmark'}
            </button>
            {report && (
              <a
                href="/api/export/benchmark.md"
                className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900/70 px-3 py-2 text-xs font-semibold text-slate-200 hover:border-cyan-400/40"
              >
                <Download className="h-3.5 w-3.5" /> benchmark.md
              </a>
            )}
            <button
              onClick={openAuditDrawer}
              className="flex items-center gap-1.5 rounded-lg border border-purple-400/45 bg-purple-500/15 px-3 py-2 text-xs font-semibold text-purple-200 hover:bg-purple-500/30"
            >
              <Lock className="h-3.5 w-3.5" /> Open Audit-Only GroundTruthLog
            </button>
          </div>
        </div>

        {running && (
          <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-6">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="h-20 animate-pulse rounded-xl bg-cyan-500/10" />
            ))}
          </div>
        )}

        {!running && report && (
          <>
            <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
              {heroKeys.map((k) => {
                const v = report.flat_metrics[k];
                const ok =
                  (k === 'Plant 2 Smoke Check' && v === 'PASS') ||
                  (k === 'Cloud FA Rate' && Number(v) === 0) ||
                  (k === 'Rain-Drop False Spikes (P1)' && Number(v) === 0) ||
                  (k === 'F1 Score' && Number(v) >= 0.85) ||
                  (k === 'Root-Cause Accuracy' && Number(v) >= 0.85) ||
                  k === 'RUL MAE (days)';
                return (
                  <div key={k} className="rounded-xl border border-cyan-500/25 bg-[#081020]/90 p-3">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      {k}
                    </div>
                    <div
                      className={`font-mono-hud mt-1.5 text-2xl font-bold ${
                        ok ? 'text-emerald-300' : 'text-amber-300'
                      }`}
                    >
                      {String(v ?? '--')}
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
              <div className="overflow-hidden rounded-xl border border-slate-800">
                <div className="bg-slate-900/90 px-3 py-2 text-[11px] font-semibold uppercase tracking-wider text-cyan-200">
                  Full Rubric Metrics Table
                </div>
                <table className="w-full text-left text-xs">
                  <tbody className="font-mono-hud divide-y divide-slate-800/80">
                    {Object.entries(report.flat_metrics).map(([k, v]) => (
                      <tr key={k}>
                        <td className="px-3 py-1.5 font-sans text-slate-300">{k}</td>
                        <td className="px-3 py-1.5 text-right font-bold text-white">{String(v)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-col gap-3">
                <div className="overflow-hidden rounded-xl border border-slate-800">
                  <div className="bg-slate-900/90 px-3 py-2 text-[11px] font-semibold uppercase tracking-wider text-cyan-200">
                    Per-Event Stress Matrix
                  </div>
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-950/60 text-[10px] uppercase text-slate-400">
                      <tr>
                        <th className="px-3 py-2">Fault</th>
                        <th className="px-2 py-2">Target</th>
                        <th className="px-2 py-2">Latency</th>
                        <th className="px-2 py-2">Match</th>
                      </tr>
                    </thead>
                    <tbody className="font-mono-hud divide-y divide-slate-800/80">
                      {report.event_summary.map((ev, i) => (
                        <tr key={`${ev.fault_type}-${i}`}>
                          <td className="px-3 py-1.5 text-cyan-200">{ev.fault_type}</td>
                          <td className="px-2 py-1.5 text-slate-300">{ev.inverter_id}</td>
                          <td className="px-2 py-1.5">{String(ev.latency_ticks)}</td>
                          <td className="px-2 py-1.5 text-emerald-300">{ev.root_cause_match}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs">
                  <div className="flex items-center gap-2 font-bold text-emerald-300">
                    <ShieldCheck className="h-4 w-4" />
                    Plant 2 Cross-Plant Stress Fleet ({report.plant2_smoke_check.plant_id})
                  </div>
                  <div className="font-mono-hud mt-1.5 grid grid-cols-2 gap-1.5 text-[11px] text-emerald-100/90">
                    <span>Inverters: {report.plant2_smoke_check.n_inverters}</span>
                    <span>Missing Ticks: {report.plant2_smoke_check.missing_inverter_ticks}</span>
                    <span>Rain-Drop Spikes: {report.plant2_smoke_check.rain_drop_false_spikes}</span>
                    <span>Finite Predictions: {String(report.plant2_smoke_check.finite_predictions)}</span>
                  </div>
                </div>
              </div>
            </div>
          </>
        )}

        {!running && !report && (
          <div className="mt-4 rounded-xl border border-dashed border-cyan-500/25 bg-slate-900/40 p-8 text-center text-sm text-slate-400">
            Click <strong className="text-cyan-200">Run Chronological Benchmark</strong> to execute live zero-leakage scoring against Plant 1 (`4135001`) and Plant 2 (`4136001`).
          </div>
        )}
      </section>

      {/* Isolated Audit-Only GroundTruthLog Drawer */}
      {auditOpen && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-sm">
          <div className="flex h-full w-full max-w-2xl flex-col border-l border-purple-400/50 bg-[#0b1020] p-4 shadow-2xl">
            <div className="flex items-center justify-between border-b border-purple-500/30 pb-3">
              <div>
                <div className="rounded bg-purple-500/25 px-2 py-0.5 font-mono-hud text-[10px] font-bold tracking-wider text-purple-200 ring-1 ring-purple-400/50">
                  AUDIT-ONLY — NEVER EXPOSED TO ML PIPELINE
                </div>
                <div className="mt-1 text-xs text-slate-400">
                  `audit_only: {String(auditData?.audit_only)}` · `exposed_to_ml: {String(auditData?.exposed_to_ml)}`
                </div>
              </div>
              <button
                onClick={() => setAuditOpen(false)}
                className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-purple-400"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="mt-3 flex-1 overflow-auto">
              {(auditData?.records?.length ?? 0) === 0 ? (
                <div className="rounded-xl border border-slate-800 p-6 text-center text-xs text-slate-400">
                  No faults injected in current replay session yet. Trigger a Stage Preset (2–5) or Manual Fault Injection to see isolated audit records here.
                </div>
              ) : (
                <table className="w-full text-left font-mono-hud text-[11px]">
                  <thead className="sticky top-0 bg-slate-900 text-[10px] uppercase text-purple-300">
                    <tr>
                      <th className="px-2 py-2">ID</th>
                      <th className="px-2 py-2">Fault</th>
                      <th className="px-2 py-2">Target</th>
                      <th className="px-2 py-2">Ticks</th>
                      <th className="px-2 py-2">Expected Cause</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/80 text-slate-200">
                    {auditData?.records.map((rec, i) => (
                      <tr key={i}>
                        <td className="px-2 py-1.5">{String(rec.event_id ?? '')}</td>
                        <td className="px-2 py-1.5 text-purple-200">{String(rec.fault_type ?? '')}</td>
                        <td className="px-2 py-1.5">{String(rec.inverter_id ?? '')}</td>
                        <td className="px-2 py-1.5">
                          {String(rec.start_tick ?? '')}–{String(rec.end_tick ?? '')}
                        </td>
                        <td className="px-2 py-1.5">{String(rec.expected_root_cause ?? '')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
