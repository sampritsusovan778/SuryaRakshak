import type {
  AuditGroundTruthResponse,
  BenchmarkResponse,
  DiagnosticsPayload,
  EngineStatePayload,
  HealthStatus,
  HITLLogEntry,
  PinnedScenario,
  PlantInfo,
  PresetResponse,
  ScheduleResponse,
  WhatIfParamsInput,
  WhatIfResponse,
} from './types';

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(`${res.status}: ${text}`);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => req<HealthStatus>('/api/health'),
  plants: () => req<PlantInfo[]>('/api/plants'),
  selectPlant: (plantId: number) =>
    req<EngineStatePayload>(`/api/plant/${plantId}/select`, { method: 'POST' }),
  state: () => req<EngineStatePayload>('/api/state'),
  play: () => req<EngineStatePayload>('/api/replay/play', { method: 'POST' }),
  pause: () => req<EngineStatePayload>('/api/replay/pause', { method: 'POST' }),
  step: () => req<EngineStatePayload>('/api/replay/step', { method: 'POST' }),
  ff: (ticks: number) =>
    req<EngineStatePayload>('/api/replay/ff', {
      method: 'POST',
      body: JSON.stringify({ ticks }),
    }),
  reset: () => req<EngineStatePayload>('/api/replay/reset', { method: 'POST' }),
  jump: (eventId: string) =>
    req<EngineStatePayload>('/api/replay/jump', {
      method: 'POST',
      body: JSON.stringify({ event_id: eventId }),
    }),
  preset: (presetId: number) =>
    req<PresetResponse>(`/api/preset/${presetId}`, { method: 'POST' }),
  inject: (payload: {
    fault_type: string;
    target_inverter?: string | null;
    duration_ticks: number;
    mode?: string;
    spike_value_c?: number;
  }) =>
    req<{ status: string; scheduled_for: string; fault_type: string; target_inverter: string }>(
      '/api/inject',
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  diagnostics: (inverterId: string) =>
    req<DiagnosticsPayload>(`/api/inverter/${encodeURIComponent(inverterId)}/diagnostics`),
  whatIf: (payload: WhatIfParamsInput) =>
    req<WhatIfResponse>('/api/what-if', { method: 'POST', body: JSON.stringify(payload) }),
  getPins: () => req<PinnedScenario[]>('/api/what-if/pins'),
  pinWhatIf: (payload: WhatIfParamsInput) =>
    req<PinnedScenario[]>('/api/what-if/pins', { method: 'POST', body: JSON.stringify(payload) }),
  deletePins: (pinId?: string) =>
    req<PinnedScenario[]>(
      pinId ? `/api/what-if/pins?pin_id=${encodeURIComponent(pinId)}` : '/api/what-if/pins',
      { method: 'DELETE' },
    ),
  schedule: (bayCap: number, tariffInr: number, inverterId: string) =>
    req<ScheduleResponse>(
      `/api/schedule?bay_cap=${bayCap}&tariff_inr=${tariffInr}&inverter_id=${encodeURIComponent(inverterId)}`,
    ),
  approveHitl: (payload: {
    inverter_id: string;
    operator_name: string;
    notes: string;
    action: string;
  }) =>
    req<{ entry: HITLLogEntry; hitl_log: HITLLogEntry[] }>('/api/hitl/approve', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deferHitl: (payload: {
    inverter_id: string;
    operator_name: string;
    notes: string;
    action: string;
  }) =>
    req<{ entry: HITLLogEntry; hitl_log: HITLLogEntry[] }>('/api/hitl/defer', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  evaluate: () => req<BenchmarkResponse>('/api/evaluate', { method: 'POST' }),
  auditGroundTruth: () => req<AuditGroundTruthResponse>('/api/audit/ground-truth'),
};

export function statusColor(status: string): string {
  switch (status) {
    case 'HEALTHY':
    case 'OK':
      return '#22c55e';
    case 'WARNING':
      return '#f59e0b';
    case 'DEGRADED':
      return '#f97316';
    case 'CRITICAL':
      return '#ef4444';
    case 'SENSOR_FAULT':
      return '#a855f7';
    case 'COMM_DROPOUT':
      return '#64748b';
    default:
      return '#06b6d4';
  }
}

export function formatInr(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '₹0';
  return `₹${Math.round(value).toLocaleString('en-IN')}`;
}
