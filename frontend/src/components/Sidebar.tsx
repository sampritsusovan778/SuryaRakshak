import { useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Clock,
  CloudRain,
  Flame,
  History,
  Layers,
  ShieldAlert,
  Sun,
  Zap,
} from 'lucide-react';
import type { EngineStatePayload, PlantInfo } from '../types';

const PRESET_META = [
  { id: 1, title: 'Peak Sun', desc: 'Nominal 22-inv fleet', icon: Sun, tone: 'text-emerald-300' },
  { id: 2, title: 'Cloud Pass', desc: '0 FA suppression', icon: CloudRain, tone: 'text-cyan-300' },
  { id: 3, title: 'Panel Soiling', desc: 'PV_Strings loss', icon: Layers, tone: 'text-amber-300' },
  { id: 4, title: 'Overheat', desc: 'Inverter_Core + RUL', icon: Flame, tone: 'text-orange-400' },
  { id: 5, title: 'Break Sensor', desc: 'Guard + RUL freeze', icon: ShieldAlert, tone: 'text-purple-300' },
  { id: 6, title: 'Time Machine', desc: 'Real Plant 1 outage', icon: History, tone: 'text-rose-300' },
];

interface SidebarProps {
  collapsed: boolean;
  onToggle: () => void;
  plants: PlantInfo[];
  state: EngineStatePayload | undefined;
  selectedInv: string;
  busy: boolean;
  onSelectPlant: (plantId: number) => void;
  onSelectInv: (invId: string) => void;
  onPreset: (presetId: number) => void;
  onJump: (eventId: string) => void;
  onInject: (payload: {
    fault_type: string;
    target_inverter: string | null;
    duration_ticks: number;
    mode?: string;
    spike_value_c?: number;
  }) => void;
}

export function Sidebar({
  collapsed,
  onToggle,
  plants,
  state,
  selectedInv,
  busy,
  onSelectPlant,
  onSelectInv,
  onPreset,
  onJump,
  onInject,
}: SidebarProps) {
  const [faultType, setFaultType] = useState('panel_soiling');
  const [sensorMode, setSensorMode] = useState<'spike' | 'flatline' | 'nan'>('spike');
  const [duration, setDuration] = useState(8);

  if (collapsed) {
    return (
      <aside className="hud-panel flex w-12 shrink-0 flex-col items-center gap-3 py-3">
        <button
          onClick={onToggle}
          title="Expand Command Rail"
          className="rounded-lg border border-cyan-500/25 p-1.5 text-cyan-300 hover:bg-cyan-500/10"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
        {PRESET_META.map((p) => {
          const Icon = p.icon;
          return (
            <button
              key={p.id}
              onClick={() => onPreset(p.id)}
              title={`[${p.id}] ${p.title}`}
              className={`rounded-lg border border-slate-700/70 p-2 hover:border-cyan-400/50 ${p.tone}`}
            >
              <Icon className="h-3.5 w-3.5" />
            </button>
          );
        })}
      </aside>
    );
  }

  return (
    <aside className="hud-panel flex w-72 shrink-0 flex-col gap-4 overflow-y-auto p-3.5">
      <div className="flex items-center justify-between">
        <span className="font-mono-hud text-[11px] font-bold uppercase tracking-[0.16em] text-cyan-300">
          Command Rail
        </span>
        <button
          onClick={onToggle}
          title="Collapse Command Rail"
          className="rounded-md border border-slate-700/80 p-1 text-slate-400 hover:border-cyan-400/40 hover:text-cyan-200"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Plant Switcher */}
      <div>
        <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          Solar Plant Fleet
        </div>
        <div className="grid grid-cols-1 gap-1.5">
          {plants.map((pl) => (
            <button
              key={pl.plant_id}
              disabled={busy}
              onClick={() => onSelectPlant(pl.plant_id)}
              className={`rounded-lg border px-2.5 py-2 text-left text-xs transition ${
                pl.active
                  ? 'border-cyan-400/60 bg-cyan-500/15 text-white shadow-[0_0_12px_rgba(6,182,212,0.2)]'
                  : 'border-slate-700/70 bg-slate-900/60 text-slate-300 hover:border-cyan-500/35'
              }`}
            >
              <div className="flex items-center justify-between font-semibold">
                <span>{pl.name}</span>
                <span className="font-mono-hud text-[10px] text-cyan-300">{pl.plant_id}</span>
              </div>
              <div className="mt-0.5 text-[10px] text-slate-400">
                {pl.n_inverters} inv · {pl.dc_scale_factor === 10 ? '10× DC fix' : '1× native'}
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Target Inverter */}
      <div>
        <label className="mb-1 block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          Target Inverter
        </label>
        <select
          value={selectedInv}
          onChange={(e) => onSelectInv(e.target.value)}
          className="font-mono-hud w-full rounded-lg border border-cyan-500/25 bg-[#060b14] px-2.5 py-1.5 text-xs text-slate-100 outline-none focus:border-cyan-400"
        >
          {(state?.fleet ?? []).map((inv) => (
            <option key={inv.inverter_id} value={inv.inverter_id}>
              {inv.inverter_id} ({inv.health_index.toFixed(0)}%)
            </option>
          ))}
        </select>
      </div>

      {/* 6 One-Click Stage Demo Presets */}
      <div>
        <div className="mb-1.5 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          <span>Stage Demo Presets</span>
          <span className="font-mono-hud text-[9px] text-cyan-400/80">Keys 1–6</span>
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          {PRESET_META.map((p) => {
            const Icon = p.icon;
            return (
              <button
                key={p.id}
                disabled={busy}
                onClick={() => onPreset(p.id)}
                className="group rounded-lg border border-slate-700/75 bg-slate-900/65 p-2 text-left transition hover:border-cyan-400/55 hover:bg-cyan-500/10 disabled:opacity-50"
              >
                <div className="flex items-center justify-between">
                  <Icon className={`h-3.5 w-3.5 ${p.tone}`} />
                  <kbd className="font-mono-hud rounded bg-slate-800 px-1 text-[9px] text-slate-300 group-hover:bg-cyan-500/20 group-hover:text-cyan-200">
                    {p.id}
                  </kbd>
                </div>
                <div className="mt-1 text-[11px] font-semibold text-slate-100">{p.title}</div>
                <div className="text-[9px] text-slate-400">{p.desc}</div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Historical Time Machine */}
      <div>
        <div className="mb-1.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          <Clock className="h-3 w-3 text-rose-300" />
          Historical Time Machine
        </div>
        <div className="flex flex-col gap-1.5">
          {(state?.time_machine_events ?? []).map((ev) => (
            <button
              key={ev.event_id}
              disabled={busy}
              onClick={() => onJump(ev.event_id)}
              className="rounded-lg border border-rose-500/25 bg-rose-500/5 px-2.5 py-1.5 text-left text-[11px] text-rose-100 transition hover:border-rose-400/60 hover:bg-rose-500/15"
            >
              <div className="font-semibold">{ev.label}</div>
              <div className="font-mono-hud text-[9px] text-rose-300/80">
                Day {ev.day_idx} · {ev.timestamp}
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Manual Isolated Fault Injector */}
      <div className="rounded-xl border border-purple-500/25 bg-purple-950/15 p-2.5">
        <div className="mb-2 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-purple-300">
          <Zap className="h-3 w-3" />
          Manual Fault Injector
        </div>
        <select
          value={faultType}
          onChange={(e) => setFaultType(e.target.value)}
          className="mb-2 w-full rounded-md border border-slate-700 bg-[#060b14] px-2 py-1.5 text-xs text-slate-100 outline-none focus:border-purple-400"
        >
          <option value="cloud_pass">Cloud Pass (All Fleet)</option>
          <option value="panel_soiling">Panel Soiling (PV_Strings)</option>
          <option value="inverter_overheat">Inverter Overheat (Core)</option>
          <option value="break_temp_sensor">Break Temp Sensor (Guard)</option>
        </select>

        {faultType === 'break_temp_sensor' && (
          <div className="mb-2 flex gap-1">
            {(['spike', 'flatline', 'nan'] as const).map((m) => (
              <button
                key={m}
                onClick={() => setSensorMode(m)}
                className={`flex-1 rounded border py-1 font-mono-hud text-[10px] uppercase ${
                  sensorMode === m
                    ? 'border-purple-400 bg-purple-500/25 text-purple-200'
                    : 'border-slate-700 text-slate-400'
                }`}
              >
                {m === 'spike' ? '+Spike' : m}
              </button>
            ))}
          </div>
        )}

        <div className="mb-2 flex items-center justify-between text-[10px] text-slate-300">
          <span>Duration</span>
          <span className="font-mono-hud text-purple-200">{duration} ticks ({duration * 15}m)</span>
        </div>
        <input
          type="range"
          min={3}
          max={16}
          value={duration}
          onChange={(e) => setDuration(Number(e.target.value))}
          className="hud-slider mb-2.5 w-full"
        />
        <button
          disabled={busy}
          onClick={() =>
            onInject({
              fault_type: faultType,
              target_inverter: faultType === 'cloud_pass' ? null : selectedInv,
              duration_ticks: duration,
              mode: sensorMode === 'flatline' ? 'flatline' : 'spike',
              spike_value_c: sensorMode === 'nan' ? -30.0 : 132.0,
            })
          }
          className="w-full rounded-lg border border-purple-400/50 bg-purple-500/20 py-1.5 text-xs font-semibold text-purple-100 transition hover:bg-purple-500/35 disabled:opacity-50"
        >
          Inject Into Raw Stream
        </button>
        <div className="mt-1.5 text-center text-[9px] text-slate-400">
          GroundTruthLog isolated from ML
        </div>
      </div>
    </aside>
  );
}
