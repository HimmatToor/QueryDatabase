import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { AlertTriangle } from "lucide-react";
import { useMemo, useState } from "react";
import type { AnalyzedPlan, PlanFinding, PlanNode } from "../data/types";
import { findingLabel } from "../lib/findings";
import { compact, ms } from "../lib/format";
import { cx } from "./ui";

type PlanNodeData = { node: PlanNode; findings: PlanFinding[]; share: number };

const NODE_W = 232;
const NODE_H = 84;
const GAP_X = 28;
const GAP_Y = 56;

function PlanCard({ data }: NodeProps<Node<PlanNodeData>>) {
  const { node, findings, share } = data;
  return (
    <div
      className={cx(
        "w-[232px] rounded-lg border bg-surface px-3 py-2 text-left shadow-card",
        findings.length ? "border-[color-mix(in_srgb,var(--warn)_55%,transparent)]" : "border-line-strong",
      )}
    >
      <Handle type="target" position={Position.Top} className="!size-1.5 !border-0 !bg-[var(--axis)]" />
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[0.8125rem] font-semibold text-ink">{node.node_type}</span>
        {node.exclusive_ms != null && (
          <span className="font-mono text-[0.6875rem] text-ink-2 tabular">{ms(node.exclusive_ms)}</span>
        )}
      </div>
      <div className="mt-0.5 truncate font-mono text-[0.6875rem] text-ink-3">
        {node.relation ?? node.index_name ?? " "}
      </div>
      <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-surface-3" aria-hidden="true">
        <div className="h-full rounded-full bg-[var(--series-1)]" style={{ width: `${Math.max(2, share * 100)}%` }} />
      </div>
      <div className="mt-1 flex items-center justify-between text-[0.6875rem] text-ink-3">
        <span className="tabular">{compact(node.actual_rows ?? node.plan_rows)} rows</span>
        {findings.length > 0 && (
          <span className="inline-flex items-center gap-1 text-warn">
            <AlertTriangle className="size-3" aria-hidden="true" />
            {findingLabel(findings[0]!.kind)}
          </span>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!size-1.5 !border-0 !bg-[var(--axis)]" />
    </div>
  );
}

const nodeTypes = { plan: PlanCard };

/** Tidy tree: leaves left to right, each parent centred over its children. */
export function layout(plan: AnalyzedPlan, findings: PlanFinding[]) {
  const nodes: Node<PlanNodeData>[] = [];
  const edges: Edge[] = [];
  const total = plan.root.inclusive_ms ?? plan.execution_ms ?? 0;
  let leaf = 0;
  const place = (n: PlanNode, depth: number): number => {
    const kids = n.children ?? [];
    const xs = kids.map((c) => place(c, depth + 1));
    const x = xs.length ? (Math.min(...xs) + Math.max(...xs)) / 2 : leaf++ * (NODE_W + GAP_X);
    nodes.push({
      id: n.node_id,
      type: "plan",
      position: { x, y: depth * (NODE_H + GAP_Y) },
      data: {
        node: n,
        findings: findings.filter((f) => f.node_id === n.node_id),
        share: total > 0 && n.exclusive_ms != null ? Math.min(1, n.exclusive_ms / total) : 0,
      },
      draggable: false,
      connectable: false,
      ariaLabel: `${n.node_type}${n.relation ? ` on ${n.relation}` : ""}`,
    });
    for (const c of kids) {
      edges.push({ id: `${n.node_id}-${c.node_id}`, source: n.node_id, target: c.node_id, type: "smoothstep" });
    }
    return x;
  };
  place(plan.root, 0);
  return { nodes, edges, depth: Math.max(...nodes.map((n) => n.position.y)) / (NODE_H + GAP_Y) + 1 };
}

function Outline({ node, findings }: { node: PlanNode; findings: PlanFinding[] }) {
  const own = findings.filter((f) => f.node_id === node.node_id);
  return (
    <li className="mt-1.5">
      <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
        <span className="font-medium text-ink">{node.node_type}</span>
        {node.relation && <span className="font-mono text-xs text-ink-2">{node.relation}</span>}
        <span className="text-xs text-ink-3 tabular">
          {compact(node.actual_rows ?? node.plan_rows)} rows
          {node.exclusive_ms != null && ` · ${ms(node.exclusive_ms)} own time`}
        </span>
        {own.map((f) => (
          <span key={f.kind} className="inline-flex items-center gap-1 text-xs text-warn">
            <AlertTriangle className="size-3" aria-hidden="true" />
            {findingLabel(f.kind)}
          </span>
        ))}
      </div>
      {(node.children ?? []).length > 0 && (
        <ul className="ml-3 border-l border-line pl-3">
          {(node.children ?? []).map((c) => (
            <Outline key={c.node_id} node={c} findings={findings} />
          ))}
        </ul>
      )}
    </li>
  );
}

export function PlanTree({ plan, findings }: { plan: AnalyzedPlan; findings: PlanFinding[] }) {
  const [view, setView] = useState<"diagram" | "outline">("diagram");
  const { nodes, edges, depth } = useMemo(() => layout(plan, findings), [plan, findings]);
  const height = Math.min(520, Math.max(220, depth * (NODE_H + GAP_Y) + 40));

  return (
    <div>
      <div role="group" aria-label="Plan view" className="mb-3 inline-flex rounded-lg border border-line p-0.5">
        {(["diagram", "outline"] as const).map((v) => (
          <button
            key={v}
            type="button"
            aria-pressed={view === v}
            onClick={() => setView(v)}
            className={cx(
              "rounded-md px-3 py-1 text-xs font-medium capitalize",
              view === v ? "bg-surface-3 text-ink" : "text-ink-3 hover:text-ink",
            )}
          >
            {v}
          </button>
        ))}
      </div>
      {view === "diagram" ? (
        <div className="overflow-hidden rounded-lg border border-line bg-surface-2" style={{ height }}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.15, maxZoom: 1 }}
            minZoom={0.2}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable={false}
          >
            <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="var(--border-strong)" />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
      ) : (
        <ul className="rounded-lg border border-line bg-surface-2 p-4">
          <Outline node={plan.root} findings={findings} />
        </ul>
      )}
    </div>
  );
}
