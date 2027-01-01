import { useState } from "react";
import type { Measured } from "../../data/types";
import { ms, speedup } from "../../lib/format";
import { ChartTooltip, DataTable, Legend, log, TableToggle, TooltipRow, useWidth } from "./kit";

const ROW = 44;
const PAD = { left: 104, right: 20, top: 8, bottom: 30 };

/** Every timed run, without and with the index, on one log axis: the raw evidence. */
export function RunsChart({ measured }: { measured: Measured }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<{ x: number; y: number; row: number; value: number } | null>(null);
  const rows = [
    { label: "Without index", runs: measured.baseline_runs, median: measured.baseline_ms, color: "var(--series-muted)" },
    { label: "With index", runs: measured.candidate_runs, median: measured.candidate_ms, color: "var(--series-1)" },
  ];
  const all = [...measured.baseline_runs, ...measured.candidate_runs];
  if (all.length === 0) return null;
  const height = PAD.top + ROW * rows.length + PAD.bottom;
  const x = log([Math.min(...all) * 0.8, Math.max(...all) * 1.2], [PAD.left, width - PAD.right]);
  const summary = `Timed runs: median ${ms(measured.baseline_ms)} without the index and ${ms(
    measured.candidate_ms,
  )} with it (${speedup(measured.speedup)}).`;

  return (
    <figure>
      <div ref={ref} className="relative">
        <svg width={width} height={height} role="img" aria-label={summary} className="block overflow-visible">
          {x.ticks.map((t) => (
            <g key={t}>
              <line x1={x(t)} x2={x(t)} y1={PAD.top} y2={height - PAD.bottom} stroke="var(--grid)" />
              <text x={x(t)} y={height - 10} textAnchor="middle" className="fill-ink-3 text-[11px] tabular">
                {ms(t)}
              </text>
            </g>
          ))}
          {rows.map((row, r) => {
            const cy = PAD.top + ROW * r + ROW / 2;
            return (
              <g key={row.label}>
                <text x={0} y={cy + 4} className="fill-ink-2 text-xs">
                  {row.label}
                </text>
                {row.median != null && (
                  <line
                    x1={x(row.median)}
                    x2={x(row.median)}
                    y1={cy - 14}
                    y2={cy + 14}
                    stroke="var(--text)"
                    strokeWidth="2"
                    strokeLinecap="round"
                  />
                )}
                {row.runs.map((v, i) => (
                  <circle
                    key={i}
                    cx={x(v)}
                    cy={cy + ((i % 3) - 1) * 5}
                    r="4"
                    fill={row.color}
                    stroke="var(--surface)"
                    strokeWidth="2"
                    opacity="0.9"
                    onPointerEnter={() => setHover({ x: x(v), y: cy, row: r, value: v })}
                    onPointerLeave={() => setHover(null)}
                  >
                    <title>{`${row.label}: ${ms(v)}`}</title>
                  </circle>
                ))}
              </g>
            );
          })}
        </svg>
        {hover && (
          <ChartTooltip x={hover.x} y={hover.y} width={width}>
            <TooltipRow color={rows[hover.row]!.color} label={`${rows[hover.row]!.label}, one run`} value={ms(hover.value)} />
          </ChartTooltip>
        )}
      </div>
      <figcaption className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <Legend
          items={[
            { label: "Without index", color: "var(--series-muted)", shape: "dot" },
            { label: "With index", color: "var(--series-1)", shape: "dot" },
            { label: "Median", color: "var(--text)" },
          ]}
        />
      </figcaption>
      <TableToggle label="Show runs as a table">
        <DataTable
          head={["Run", "Without index", "With index"]}
          rows={Array.from(
            { length: Math.max(measured.baseline_runs.length, measured.candidate_runs.length) },
            (_, i) => [i + 1, ms(measured.baseline_runs[i]), ms(measured.candidate_runs[i])],
          )}
        />
      </TableToggle>
    </figure>
  );
}
