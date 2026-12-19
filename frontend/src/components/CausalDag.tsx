import { useMemo } from 'react';
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react';
import { statusColor } from '../api';
import type { CausalEdgePayload, CausalNodePayload } from '../types';

interface HudNodeData extends Record<string, unknown> {
  label: string;
  kind: string;
  status: string;
  health_score: number;
  metric: string;
  evidence: string;
  is_root_cause: boolean;
}

function HudCausalNode({ data }: NodeProps<Node<HudNodeData>>) {
  const accent = data.is_root_cause
    ? '#ef4444'
    : data.kind === 'context'
      ? '#06b6d4'
      : statusColor(data.status);

  return (
    <div
      title={data.evidence || data.status}
      className="relative min-w-[148px] rounded-xl border bg-[#0b1324]/95 px-3 py-2.5 text-left backdrop-blur-md transition"
      style={{
        borderColor: data.is_root_cause ? '#ef4444' : `${accent}66`,
        boxShadow: data.is_root_cause
          ? '0 0 22px rgba(239,68,68,0.45)'
          : `0 0 14px ${accent}22`,
      }}
    >
      <Handle type="target" position={Position.Left} className="!h-2 !w-2 !border-0 !bg-cyan-400/70" />
      <Handle type="source" position={Position.Right} className="!h-2 !w-2 !border-0 !bg-cyan-400/70" />

      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          {data.kind}
        </span>
        <span
          className={`h-2 w-2 rounded-full ${data.is_root_cause || data.status === 'SENSOR_FAULT' ? 'beacon-pulse' : ''}`}
          style={{ backgroundColor: accent }}
        />
      </div>
      <div className="mt-0.5 text-xs font-semibold text-slate-100">{data.label}</div>
      <div className="mt-1.5 flex items-baseline justify-between gap-2">
        <span className="font-mono-hud text-sm font-bold" style={{ color: accent }}>
          {data.kind === 'context' ? (data.metric || 'LIVE') : `${data.health_score.toFixed(0)}%`}
        </span>
        <span className="font-mono-hud truncate text-[10px] text-slate-300">
          {data.kind === 'context' ? '' : data.metric}
        </span>
      </div>
      {data.is_root_cause && (
        <div className="mt-1 rounded bg-red-500/20 px-1.5 py-0.5 text-center font-mono-hud text-[9px] font-bold tracking-wider text-red-300">
          ROOT CAUSE
        </div>
      )}
    </div>
  );
}

const nodeTypes = { hudNode: HudCausalNode };

interface CausalDagProps {
  nodes: CausalNodePayload[];
  edges: CausalEdgePayload[];
  rootCause: string;
}

export function CausalDag({ nodes, edges, rootCause }: CausalDagProps) {
  const rfNodes = useMemo<Node<HudNodeData>[]>(
    () =>
      nodes.map((n) => ({
        id: n.id,
        type: 'hudNode',
        position: n.position,
        data: n.data,
        draggable: false,
      })),
    [nodes],
  );

  const rfEdges = useMemo<Edge[]>(
    () =>
      edges.map((e) => {
        const stroke = e.propagating
          ? e.fault_kind === 'sensor'
            ? '#a855f7'
            : '#f97316'
          : '#06b6d4';
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          animated: e.propagating,
          className: e.propagating ? 'edge-flow' : '',
          style: {
            stroke,
            strokeWidth: e.propagating ? 2.8 : 1.7,
            opacity: e.propagating ? 1 : 0.55,
          },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: stroke,
            width: 14,
            height: 14,
          },
          label: e.mechanism.replaceAll('_', ' '),
          labelStyle: { fill: '#94a3b8', fontSize: 9, fontFamily: 'JetBrains Mono' },
          labelBgStyle: { fill: '#060b14', fillOpacity: 0.78 },
        };
      }),
    [edges],
  );

  return (
    <div className="relative h-[340px] w-full overflow-hidden rounded-xl border border-cyan-500/15 bg-[#060b14]/80">
      <div className="pointer-events-none absolute left-3 top-2.5 z-10 flex items-center gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-300">
          Causal Dependency Graph
        </span>
        <span
          className={`rounded-full px-2 py-0.5 font-mono-hud text-[10px] font-bold ${
            rootCause !== 'NONE'
              ? 'bg-red-500/20 text-red-300 ring-1 ring-red-500/40'
              : 'bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/35'
          }`}
        >
          {rootCause !== 'NONE' ? `FAULT: ${rootCause}` : 'NOMINAL'}
        </span>
      </div>
      <ReactFlow
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        proOptions={{ hideAttribution: true }}
        minZoom={0.5}
        maxZoom={1.5}
      >
        <Background color="rgba(56,189,248,0.08)" gap={18} size={1} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
