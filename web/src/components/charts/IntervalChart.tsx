import { useState } from "react";
import { fixed } from "../../lib/format";
import { ChartTooltip, linear, useWidth } from "./kit";

export interface IntervalRow {
  key: string;
  label: string;
  value: number;
  ci: [number, number];
  highlight?: boolean;
}

const ROW = 34;
const PAD = { top: 8, bottom: 30, right: 20 };

/** One score per method with its 95% interval: the advisor in colour, the rest muted. */
export function IntervalChart({
  rows,
  domain,
  reference,
  referenceLabel,
  label,
}: {
  rows: IntervalRow[];
  domain: [number, number];
  reference?: number;
  referenceLabel?: string;
  label: string;
}) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const labelWidth = Math.min(220, Math.max(120, width * 0.36));
  const height = PAD.top + rows.length * ROW + PAD.bottom;
  const x = linear(domain, [labelWidth, width - PAD.right], 5);

  return (
    <div ref={ref} className="relative">
      <svg width={width} height={height} role="img" aria-label={label} className="block overflow-visible">
        {x.ticks.map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={PAD.top} y2={height - PAD.bottom} stroke="var(--grid)" />
            <text x={x(t)} y={height - 10} textAnchor="middle" className="fill-ink-3 text-[11px] tabular">
              {fixed(t, 1)}
            </text>
          </g>
        ))}
        {reference != null && (
          <g>
            <line x1={x(reference)} x2={x(reference)} y1={PAD.top} y2={height - PAD.bottom} stroke="var(--axis)" strokeWidth="1.5" />
            {referenceLabel && (
              <text x={x(reference) + 4} y={height - PAD.bottom - 4} className="fill-ink-3 text-[10px]">
                {referenceLabel}
              </text>
            )}
          </g>
        )}
        {rows.map((row, i) => {
          const cy = PAD.top + i * ROW + ROW / 2;
          const color = row.highlight ? "var(--series-1)" : "var(--series-muted)";
          return (
            <g
              key={row.key}
              onPointerEnter={() => setHover(i)}
              onPointerLeave={() => setHover(null)}
            >
              <rect x={0} y={cy - ROW / 2} width={width} height={ROW} fill={hover === i ? "var(--surface-2)" : "transparent"} />
              <text
                x={labelWidth - 14}
                y={cy + 4}
                textAnchor="end"
                className={row.highlight ? "fill-ink text-xs font-semibold" : "fill-ink-2 text-xs"}
              >
                {row.label}
              </text>
              <line x1={x(row.ci[0])} x2={x(row.ci[1])} y1={cy} y2={cy} stroke={color} strokeWidth="2" strokeLinecap="round" />
              <circle cx={x(row.value)} cy={cy} r={row.highlight ? 5 : 4} fill={color} stroke="var(--surface)" strokeWidth="2" />
              {row.highlight && (
                <text x={Math.min(x(row.ci[1]) + 8, width - 40)} y={cy + 4} className="fill-ink text-xs font-semibold tabular">
                  {fixed(row.value)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {hover != null && rows[hover] && (
        <ChartTooltip x={x(rows[hover].value)} y={PAD.top + hover * ROW} width={width}>
          <p className="font-semibold text-ink tabular">
            {fixed(rows[hover].value)}{" "}
            <span className="font-normal text-ink-2">
              [{fixed(rows[hover].ci[0])}, {fixed(rows[hover].ci[1])}]
            </span>
          </p>
          <p className="text-ink-2">{rows[hover].label}</p>
        </ChartTooltip>
      )}
    </div>
  );
}
