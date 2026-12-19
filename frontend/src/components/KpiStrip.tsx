import { Activity, AlertTriangle, CloudOff, Cpu, ShieldCheck } from 'lucide-react';
import type { StateKPIs } from '../types';

interface KpiStripProps {
  kpis: StateKPIs | undefined;
  isCloudEvent: boolean;
  wsConnected: boolean;
  playing: boolean;
}

export function KpiStrip({ kpis, isCloudEvent, wsConnected, playing }: KpiStripProps) {
  const health = kpis?.fleet_avg_health ?? 0;
  const r = 17;
  const circ = 2 * Math.PI * r;
  const dashOffset = circ * (1 - Math.max(0, Math.min(100, health)) / 100);
  const hColor = health >= 90 ? '#22c55e' : health >= 80 ? '#f59e0b' : '#ef4444';

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
      {/* 1. Fleet Avg Health */}
      <div className="hud-panel hud-corner flex items-center justify-between px-4 py-3">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-400">
            Fleet Avg Health
          </div>
          <div className="font-mono-hud mt-1 text-2xl font-bold text-white">
            {kpis ? `${health.toFixed(1)}` : '--'}
            <span className="ml-1 text-xs font-normal text-slate-400">/100</span>
          </div>
        </div>
        <svg width="46" height="46" viewBox="0 0 46 46" className="-rotate-90">
          <circle cx="23" cy="23" r={r} fill="none" stroke="rgba(51,65,85,0.7)" strokeWidth="4" />
          <circle
            cx="23"
            cy="23"
            r={r}
            fill="none"
            stroke={hColor}
            strokeWidth="4"
            strokeLinecap="round"
            strokeDasharray={circ}
            strokeDashoffset={dashOffset}
          />
        </svg>
      </div>

      {/* 2. InfraRakshak Alerts */}
      <div className="hud-panel px-4 py-3">
        <div className="flex items-center justify-between">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-400">
            InfraRakshak Alerts
          </span>
          <AlertTriangle
            className={`h-4 w-4 ${(kpis?.active_alerts ?? 0) > 0 ? 'text-red-400' : 'text-emerald-400'}`}
          />
        </div>
        <div className="font-mono-hud mt-1 flex items-baseline gap-2">
          <span className={`text-2xl font-bold ${(kpis?.active_alerts ?? 0) > 0 ? 'text-red-400' : 'text-emerald-300'}`}>
            {kpis?.active_alerts ?? '--'}
          </span>
          <span className="text-[11px] text-slate-400">
            cum {kpis?.cumulative_alerts ?? 0}
          </span>
        </div>
      </div>

      {/* 3. Naive SCADA Alarms + Cloud Suppression */}
      <div className="hud-panel px-4 py-3">
        <div className="flex items-center justify-between">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-400">
            Naive SCADA Alarms
          </span>
          <CloudOff className={`h-4 w-4 ${isCloudEvent ? 'text-cyan-300' : 'text-amber-400'}`} />
        </div>
        <div className="font-mono-hud mt-1 flex items-baseline gap-2">
          <span className="text-2xl font-bold text-amber-300">
            {kpis?.naive_scada_alarms ?? '--'}
          </span>
          <span className="rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 ring-1 ring-emerald-500/35">
            {kpis?.cloud_false_alarms_prevented ?? 0} Cloud FA Prevented
          </span>
        </div>
      </div>

      {/* 4. Sensor Guard */}
      <div className="hud-panel px-4 py-3">
        <div className="flex items-center justify-between">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-400">
            Sensor Guard
          </span>
          <ShieldCheck
            className={`h-4 w-4 ${(kpis?.sensor_faults ?? 0) > 0 ? 'text-purple-400' : 'text-cyan-400'}`}
          />
        </div>
        <div className="font-mono-hud mt-1 flex items-baseline gap-2">
          <span className="text-2xl font-bold text-purple-300">
            {kpis ? `${kpis.sensor_faults}` : '--'}
          </span>
          <span className="text-sm text-slate-400">
            / {kpis?.comm_dropouts ?? 0} dropouts
          </span>
        </div>
      </div>

      {/* 5. Twin Sync Latency */}
      <div className="hud-panel px-4 py-3">
        <div className="flex items-center justify-between">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-400">
            Twin Sync Latency
          </span>
          <div className="flex items-center gap-1.5">
            <span
              className={`h-2 w-2 rounded-full ${
                playing ? 'beacon-pulse bg-emerald-400' : wsConnected ? 'bg-cyan-400' : 'bg-slate-500'
              }`}
            />
            <Cpu className="h-4 w-4 text-cyan-400" />
          </div>
        </div>
        <div className="font-mono-hud mt-1 flex items-baseline gap-1.5">
          <span className="text-2xl font-bold text-cyan-300">
            {kpis ? kpis.twin_sync_latency_ms.toFixed(2) : '--'}
          </span>
          <span className="text-xs text-slate-400">ms/tick</span>
          <Activity className="ml-auto h-3.5 w-3.5 text-cyan-500/70" />
        </div>
      </div>
    </div>
  );
}
