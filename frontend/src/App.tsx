import { useCallback, useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  BarChart3,
  CloudOff,
  FastForward,
  LayoutGrid,
  Pause,
  Play,
  RotateCcw,
  Sliders,
  StepForward,
  SunMedium,
} from 'lucide-react';
import { api } from './api';
import { DiagnosticsView } from './components/DiagnosticsView';
import { EvaluatorView } from './components/EvaluatorView';
import { FleetView } from './components/FleetView';
import { KpiStrip } from './components/KpiStrip';
import { Sidebar } from './components/Sidebar';
import { WhatIfOpsView } from './components/WhatIfOpsView';
import type { EngineStatePayload, TabId } from './types';

const TABS: Array<{ id: TabId; label: string; icon: typeof LayoutGrid }> = [
  { id: 'fleet', label: 'Fleet Digital Twin', icon: LayoutGrid },
  { id: 'diagnostics', label: 'Diagnostics & RUL', icon: Activity },
  { id: 'whatif', label: 'What-If, Crew & Agents', icon: Sliders },
  { id: 'evaluator', label: 'Zero-Leakage Evaluator', icon: BarChart3 },
];

export default function App() {
  const qc = useQueryClient();
  const [activeTab, setActiveTab] = useState<TabId>('fleet');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [selectedInv, setSelectedInv] = useState('');
  const [busy, setBusy] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(t);
  }, [toast]);

  const plantsQuery = useQuery({ queryKey: ['plants'], queryFn: api.plants });
  const stateQuery = useQuery({ queryKey: ['state'], queryFn: api.state });
  const state = stateQuery.data;

  useEffect(() => {
    if (!selectedInv && state?.selected_inverter) {
      setSelectedInv(state.selected_inverter);
    }
  }, [selectedInv, state?.selected_inverter]);

  const diagnosticsQuery = useQuery({
    queryKey: ['diagnostics', selectedInv, state?.tick_idx],
    queryFn: () => api.diagnostics(selectedInv),
    enabled: Boolean(selectedInv),
  });

  // WebSocket live stream (backend sends snapshots ONLY while playing=true).
  useEffect(() => {
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const wsUrl = `${proto}://${window.location.host}/ws/playback`;
    let ws: WebSocket | null = null;
    let alive = true;

    const connect = () => {
      if (!alive) return;
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => {
        setWsConnected(false);
        if (alive) window.setTimeout(connect, 2500);
      };
      ws.onmessage = (evt) => {
        try {
          const nextState = JSON.parse(evt.data) as EngineStatePayload;
          qc.setQueryData(['state'], nextState);
        } catch {
          // ignore malformed frames
        }
      };
    };

    connect();
    return () => {
      alive = false;
      ws?.close();
    };
  }, [qc]);

  const applyStateUpdate = useCallback(
    (next: EngineStatePayload) => {
      qc.setQueryData(['state'], next);
      if (next.selected_inverter && !selectedInv) {
        setSelectedInv(next.selected_inverter);
      }
      qc.invalidateQueries({ queryKey: ['diagnostics'] });
    },
    [qc, selectedInv],
  );

  const runAction = useCallback(
    async <T,>(fn: () => Promise<T>, onSuccess?: (val: T) => void) => {
      setBusy(true);
      try {
        const res = await fn();
        onSuccess?.(res);
      } catch (err) {
        showToast(`Error: ${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setBusy(false);
      }
    },
    [showToast],
  );

  const handleTogglePlay = useCallback(() => {
    if (!state) return;
    runAction(
      () => (state.playing ? api.pause() : api.play()),
      (next) => {
        applyStateUpdate(next);
        showToast(next.playing ? 'Live chronological replay started.' : 'Playback paused.');
      },
    );
  }, [state, runAction, applyStateUpdate, showToast]);

  const handlePreset = useCallback(
    (presetId: number) => {
      runAction(
        () => api.preset(presetId),
        (res) => {
          qc.setQueryData(['state'], res.state);
          setSelectedInv(res.target_inverter);
          setActiveTab(res.recommended_tab);
          qc.invalidateQueries({ queryKey: ['diagnostics'] });
          qc.invalidateQueries({ queryKey: ['schedule'] });
          showToast(`Preset ${presetId} activated → ${res.target_inverter}`);
        },
      );
    },
    [qc, runAction, showToast],
  );

  // Global keyboard shortcuts: Space = Play/Pause, 1-6 = Stage Demo Presets.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.code === 'Space') {
        e.preventDefault();
        handleTogglePlay();
      } else if (['1', '2', '3', '4', '5', '6'].includes(e.key)) {
        e.preventDefault();
        handlePreset(Number(e.key));
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleTogglePlay, handlePreset]);

  const isLoadingBoot = stateQuery.isLoading;

  return (
    <div className="flex min-h-screen flex-col gap-3 p-3 lg:p-4">
      {/* Top HUD Command Bar */}
      <header className="hud-panel hud-corner flex flex-wrap items-center justify-between gap-3 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-cyan-400/50 bg-cyan-500/15 shadow-[0_0_16px_rgba(6,182,212,0.3)]">
              <SunMedium className="h-5 w-5 text-cyan-300" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-sm font-bold tracking-wide text-white">
                  InfraRakshak-Solar
                </span>
                <span className="font-mono-hud rounded bg-cyan-500/15 px-1.5 py-0.5 text-[9px] font-bold text-cyan-300 ring-1 ring-cyan-500/35">
                  GITACVPS002
                </span>
              </div>
              <div className="text-[10px] text-slate-400">
                Cyber-SCADA Digital Twin & Predictive Failure Control Room
              </div>
            </div>
          </div>

          {state && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono-hud rounded-full border border-cyan-500/30 bg-slate-900/80 px-2.5 py-1 text-[10px] font-bold text-cyan-200">
                PLANT {state.plant_id === 4135001 ? '1' : '2'} · {state.plant_id}
              </span>
              {state.dc_scale_factor === 10 && (
                <span className="font-mono-hud rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[10px] font-bold text-emerald-300">
                  10× DC FIX ACTIVE
                </span>
              )}
              {state.is_cloud_event && (
                <span className="beacon-pulse flex items-center gap-1 rounded-full border border-cyan-300/60 bg-cyan-500/25 px-2.5 py-1 font-mono-hud text-[10px] font-bold text-cyan-100 shadow-[0_0_16px_rgba(6,182,212,0.45)]">
                  <CloudOff className="h-3 w-3" /> CLOUD SUPPRESSION ACTIVE
                </span>
              )}
            </div>
          )}
        </div>

        {/* Timestamp + Playback Cluster */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="rounded-lg border border-slate-700/80 bg-[#060b14] px-3 py-1 text-right font-mono-hud">
            <div className="text-[11px] font-bold text-cyan-300">
              {state ? `DAY ${state.day_idx} / ${state.total_days}` : 'BOOTING…'}
            </div>
            <div className="text-[10px] text-slate-400">
              {state ? state.timestamp.slice(0, 19) : '--:--:--'}
            </div>
          </div>

          <div className="flex items-center gap-1 rounded-xl border border-cyan-500/25 bg-[#060b14] p-1">
            <button
              disabled={busy || !state}
              onClick={handleTogglePlay}
              title="Play/Pause (Space)"
              className={`flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-bold transition ${
                state?.playing
                  ? 'bg-emerald-500/25 text-emerald-200 ring-1 ring-emerald-400/50'
                  : 'bg-cyan-500/20 text-cyan-200 hover:bg-cyan-500/35'
              }`}
            >
              {state?.playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {state?.playing ? 'Pause' : 'Play'}
            </button>
            <button
              disabled={busy}
              onClick={() => runAction(api.step, applyStateUpdate)}
              title="Step +15m"
              className="flex items-center gap-1 rounded-lg px-2 py-1.5 font-mono-hud text-[11px] text-slate-200 hover:bg-slate-800"
            >
              <StepForward className="h-3.5 w-3.5" /> +15m
            </button>
            {[
              { label: '+6h', ticks: 24 },
              { label: '+1d', ticks: 96 },
              { label: '+5d', ticks: 480 },
            ].map((b) => (
              <button
                key={b.label}
                disabled={busy}
                onClick={() => runAction(() => api.ff(b.ticks), applyStateUpdate)}
                className="flex items-center gap-0.5 rounded-lg px-2 py-1.5 font-mono-hud text-[11px] text-slate-300 hover:bg-slate-800 hover:text-cyan-200"
              >
                <FastForward className="h-3 w-3" /> {b.label}
              </button>
            ))}
            <button
              disabled={busy}
              onClick={() =>
                runAction(api.reset, (next) => {
                  applyStateUpdate(next);
                  showToast('Reset replay to Day 11 (00:00).');
                })
              }
              title="Reset to Day 11"
              className="rounded-lg p-1.5 text-slate-300 hover:bg-slate-800 hover:text-amber-300"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </header>

      {/* Persistent 5-Card Telemetry Strip */}
      <KpiStrip
        kpis={state?.kpis}
        isCloudEvent={Boolean(state?.is_cloud_event)}
        wsConnected={wsConnected}
        playing={Boolean(state?.playing)}
      />

      {/* Stage Cue Banner */}
      {state?.stage_cue && (
        <div className="flex items-center justify-between rounded-xl border border-cyan-500/20 bg-cyan-950/20 px-3.5 py-1.5 text-xs text-cyan-100/90">
          <span className="font-mono-hud">{state.stage_cue}</span>
          <span className="font-mono-hud text-[10px] text-slate-400">
            Train R²: {state.train_r2 ?? '--'} · RMSE: {state.train_rmse ?? '--'} W
          </span>
        </div>
      )}

      {/* Main Split Workspace */}
      <div className="flex flex-1 gap-3">
        <Sidebar
          collapsed={sidebarCollapsed}
          onToggle={() => setSidebarCollapsed((v) => !v)}
          plants={plantsQuery.data ?? []}
          state={state}
          selectedInv={selectedInv}
          busy={busy}
          onSelectPlant={(pid) =>
            runAction(
              () => api.selectPlant(pid),
              (next) => {
                qc.setQueryData(['state'], next);
                qc.invalidateQueries({ queryKey: ['plants'] });
                setSelectedInv(next.selected_inverter);
                qc.invalidateQueries({ queryKey: ['diagnostics'] });
                qc.invalidateQueries({ queryKey: ['schedule'] });
                showToast(`Switched to ${next.plant_name}`);
              },
            )
          }
          onSelectInv={(invId) => setSelectedInv(invId)}
          onPreset={handlePreset}
          onJump={(evId) =>
            runAction(
              () => api.jump(evId),
              (next) => {
                qc.setQueryData(['state'], next);
                setSelectedInv(next.selected_inverter);
                qc.invalidateQueries({ queryKey: ['diagnostics'] });
                setActiveTab('fleet');
                showToast(`Time Machine → ${next.selected_inverter}`);
              },
            )
          }
          onInject={(payload) =>
            runAction(
              () => api.inject(payload),
              (ack) => {
                qc.invalidateQueries({ queryKey: ['state'] });
                qc.invalidateQueries({ queryKey: ['diagnostics'] });
                showToast(`Injected ${ack.fault_type} on ${ack.target_inverter} (${ack.scheduled_for})`);
              },
            )
          }
        />

        <main className="min-w-0 flex-1 flex flex-col gap-3">
          {/* Futuristic 4-Tab Bar */}
          <nav className="hud-panel flex flex-wrap gap-1.5 p-1.5">
            {TABS.map((t) => {
              const Icon = t.icon;
              const active = activeTab === t.id;
              return (
                <button
                  key={t.id}
                  onClick={() => setActiveTab(t.id)}
                  className={`flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                    active
                      ? 'border border-cyan-400/50 bg-cyan-500/18 text-cyan-100 shadow-[0_0_16px_rgba(6,182,212,0.2)]'
                      : 'border border-transparent text-slate-400 hover:bg-slate-800/60 hover:text-slate-100'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {t.label}
                </button>
              );
            })}
          </nav>

          {/* Active View */}
          {isLoadingBoot ? (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="hud-panel h-36 animate-pulse" />
              ))}
            </div>
          ) : stateQuery.isError ? (
            <div className="hud-panel border-red-500/40 p-6 text-sm text-red-200">
              Failed to reach FastAPI Engine Bridge (`http://127.0.0.1:8000`). Start it with `.\launch_futuristic.ps1`.
            </div>
          ) : (
            <>
              {activeTab === 'fleet' && (
                <FleetView
                  state={state}
                  diagnostics={diagnosticsQuery.data}
                  selectedInv={selectedInv}
                  onSelectInv={(id) => setSelectedInv(id)}
                />
              )}
              {activeTab === 'diagnostics' && (
                <DiagnosticsView diagnostics={diagnosticsQuery.data} />
              )}
              {activeTab === 'whatif' && (
                <WhatIfOpsView selectedInv={selectedInv} onToast={showToast} />
              )}
              {activeTab === 'evaluator' && <EvaluatorView onToast={showToast} />}
            </>
          )}
        </main>
      </div>

      {/* Slide-in Toast */}
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-xl border border-cyan-400/60 bg-[#0d1526]/95 px-4 py-2.5 font-mono-hud text-xs font-semibold text-cyan-100 shadow-[0_0_24px_rgba(6,182,212,0.35)] backdrop-blur-md">
          {toast}
        </div>
      )}
    </div>
  );
}
