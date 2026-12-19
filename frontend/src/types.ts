export type TabId = 'fleet' | 'diagnostics' | 'whatif' | 'evaluator';

export interface PlantInfo {
  plant_id: number;
  name: string;
  role: string;
  loaded: boolean;
  active: boolean;
  n_inverters: number;
  dc_scale_factor: number;
  missing_inverter_ticks: number | null;
}

export interface HealthStatus {
  status: string;
  engine_ready: boolean;
  active_plant_id: number;
  active_plant_name: string;
  dataset_mode: string;
  dc_scale_factor: number;
  current_tick: number;
  current_day: number;
  playing: boolean;
}

export interface FleetInverter {
  inverter_id: string;
  health_index: number;
  overall_status: string;
  root_cause: string;
  rul_frozen: boolean;
  sensor_status: string;
  sensor_fault_reason: string;
  dc_actual: number | null;
  dc_expected: number | null;
  ac_actual: number | null;
  peer_ratio: number | null;
  conv_eff: number | null;
  temp_residual: number | null;
  inv_temp: number | null;
  iforest_score: number | null;
  anomaly_alert: boolean;
  sparkline: number[];
}

export interface AlertItem {
  timestamp: string;
  tick_idx: number;
  inverter_id: string;
  severity: string;
  kind: string;
  root_cause: string;
  evidence: string;
}

export interface TimeMachineEvent {
  event_id: string;
  label: string;
  inverter_id: string | null;
  timestamp: string;
  day_idx: number;
}

export interface StateKPIs {
  fleet_avg_health: number;
  active_alerts: number;
  cumulative_alerts: number;
  naive_scada_alarms: number;
  naive_scada_cloud_alarms: number;
  ir_cloud_alerts: number;
  cloud_false_alarms_prevented: number;
  sensor_faults: number;
  comm_dropouts: number;
  twin_sync_latency_ms: number;
}

export interface EngineStatePayload {
  plant_id: number;
  plant_name: string;
  dc_scale_factor: number;
  dataset_mode: string;
  tick_idx: number;
  day_idx: number;
  total_days: number;
  timestamp: string;
  progress_fraction: number;
  playing: boolean;
  speed_ms: number;
  is_cloud_event: boolean;
  stage_cue: string;
  selected_inverter: string;
  train_r2: number | null;
  train_rmse: number | null;
  time_machine_events: TimeMachineEvent[];
  kpis: StateKPIs;
  fleet: FleetInverter[];
  alert_feed: AlertItem[];
}

export interface PresetResponse {
  preset_id: number;
  stage_cue: string;
  recommended_tab: TabId;
  target_inverter: string;
  state: EngineStatePayload;
}

export interface CausalNodePayload {
  id: string;
  position: { x: number; y: number };
  data: {
    label: string;
    kind: string;
    status: string;
    health_score: number;
    metric: string;
    evidence: string;
    is_root_cause: boolean;
  };
}

export interface CausalEdgePayload {
  id: string;
  source: string;
  target: string;
  mechanism: string;
  propagating: boolean;
  fault_kind: string;
}

export interface DiagnosticsPayload {
  inverter_id: string;
  overall_status: string;
  health_index: number;
  root_cause: string;
  sensor_guard: {
    sensor_status: string;
    sensor_fault_reason: string;
    rul_frozen: boolean;
    active_flags: string[];
  };
  subsystems: Array<{
    name: string;
    health_score: number;
    status: string;
    anomaly_score: number;
    evidence: string;
  }>;
  causal_graph: {
    nodes: CausalNodePayload[];
    edges: CausalEdgePayload[];
  };
  timeseries: Array<{
    timestamp: string;
    tick_idx: number;
    dc_actual: number | null;
    dc_expected: number | null;
    ac_actual: number | null;
    thermal_residual: number | null;
    conv_eff: number | null;
    peer_ratio: number | null;
    iforest_score: number | null;
    is_cloud_event: boolean;
    sensor_status: string;
    anomaly_alert: boolean;
    root_cause: string;
  }>;
  rul: {
    health_index: number;
    slope_per_day: number;
    rul_median_days: number;
    rul_p5_days: number;
    rul_p95_days: number;
    p_fail_7d: number;
    rul_frozen: boolean;
    h_crit: number;
    status_note: string;
    n_samples: number;
    trajectory_days: number[];
    trajectory_median: number[];
    trajectory_p5: number[];
    trajectory_p95: number[];
  };
  alarm_comparison: {
    naive_total: number;
    naive_cloud: number;
    infrarakshak_total: number;
    infrarakshak_cloud: number;
  };
}

export interface WhatIfParamsInput {
  inverter_id: string;
  ambient_temp_delta_c: number;
  soiling_rate_multiplier: number;
  cooling_efficiency_pct: number;
  maintenance_delay_days: number;
  tariff_inr_per_kwh: number;
  label?: string;
}

export interface StrategyOutcome {
  strategy_name: string;
  final_health: number;
  days_to_h_crit: number | null;
  crossed_h_crit: boolean;
  energy_lost_kwh: number;
  energy_loss_inr: number;
  service_cost_inr: number;
  emergency_risk_cost_inr: number;
  total_cost_inr: number;
  net_savings_vs_continue_inr: number;
  daily_health_curve: number[];
  daily_thermal_stress: number;
}

export interface WhatIfResponse {
  inverter_id: string;
  root_cause: string;
  starting_health: number;
  starting_slope_per_day: number;
  service_action: string;
  service_cost_inr: number;
  recommended_strategy: string;
  recommended_reason: string;
  net_saved_inr: number;
  downtime_avoided_days: number;
  top_drivers: string[];
  params: {
    ambient_temp_delta_c: number;
    soiling_rate_multiplier: number;
    cooling_efficiency_pct: number;
    maintenance_delay_days: number;
    tariff_inr_per_kwh: number;
    h_crit: number;
    horizon_days: number;
    cleaning_cost_inr: number;
    inverter_service_cost_inr: number;
    emergency_breakdown_cost_inr: number;
    label: string;
  };
  strategies: StrategyOutcome[];
}

export interface PinnedScenario {
  pin_id: string;
  label: string;
  inverter_id: string;
  ambient_temp_delta_c: number;
  soiling_rate_multiplier: number;
  cooling_efficiency_pct: number;
  maintenance_delay_days: number;
  tariff_inr_per_kwh: number;
  recommended_strategy: string;
  continue_cost_inr: number;
  best_total_cost_inr: number;
  net_savings_inr: number;
  best_final_health: number;
}

export interface ScheduledOrder {
  priority_rank: number;
  inverter_id: string;
  assigned_day: number;
  bay_slot: number;
  recommended_action: string;
  root_cause: string;
  health_index: number;
  rul_days: number;
  p_fail_7d: number;
  rul_frozen: boolean;
  est_cost_inr: number;
  est_avoided_loss_inr: number;
  urgency_score: number;
  status: string;
}

export interface AgentStep {
  agent_name: string;
  role: string;
  status: string;
  summary: string;
  evidence: string[];
  recommendation: string;
}

export interface HITLLogEntry {
  timestamp: string;
  inverter_id: string;
  operator_name: string;
  action: string;
  decision: string;
  notes: string;
}

export interface ScheduleResponse {
  bay_cap: number;
  tariff_inr: number;
  schedule: ScheduledOrder[];
  agent_trace: {
    plant_id: number;
    inverter_id: string;
    recommended_strategy: string;
    hitl_status: string;
    steps: AgentStep[];
  };
  hitl_log: HITLLogEntry[];
}

export interface BenchmarkResponse {
  flat_metrics: Record<string, string | number>;
  event_summary: Array<{
    fault_type: string;
    inverter_id: string;
    detected: boolean | string;
    latency_ticks: number | string;
    root_cause_match: string;
  }>;
  plant2_smoke_check: {
    passed: boolean;
    plant_id: number;
    n_inverters: number;
    missing_inverter_ticks: number;
    rain_drop_false_spikes: number;
    baseline_r2_train: number;
    finite_predictions: boolean;
  };
}

export interface AuditGroundTruthResponse {
  audit_only: boolean;
  exposed_to_ml: boolean;
  warning: string;
  records: Array<Record<string, string | number | null>>;
}
