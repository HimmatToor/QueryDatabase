import { useState, type PointerEvent } from "react";
import { bytes, ms, signedMs } from "../../lib/format";
import { ChartTooltip, DataTable, Legend, linear, TableToggle, TooltipRow, useWidth } from "./kit";

export interface TradeoffPoint {
  x: number; // storage budget, bytes
  label: string; // budget label
  net: number;
  read: number;
  write: number; // write time added (shown as a cost, positive)
}

export interface ReplayMark {
  x: number;
  value: number;
  ci: [number, number];
  label: string;
}

const PAD = { left: 64, right: 16, top: 16, bottom: 34 };
const HEIGHT = 300;

const SERIES = [
  { key: "net", label: "Net time saved (predicted)", color: "var(--series-1)" },
  { key: "read", label: "Read time saved (predicted)", color: "var(--series-3)" },
  { key: "write", label: "Write time added (predicted)", color: "var(--series-2)" },
] as const;

/** Predicted milliseconds per workload period against the storage budget, with the
 * replayed (measured) sets on the same axis. */
export function TradeoffChart({
  points,
  replays,
  selected,
}: {
  points: TradeoffPoint[];
  replays: ReplayMark[];
  selected: number;
}) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const values = [
    0,
    ...points.flatMap((p) => [p.net, p.read, p.write]),
    ...replays.flatMap((r) => r.ci),
  ];
  const xMax = Math.max(...points.map((p) => p.x), 1);
  const x = linear([0, xMax], [PAD.left, width - PAD.right], 5);
  const y = linear([Math.min(...values), Math.max(...values)], [HEIGHT - PAD.bottom, PAD.top], 5);
  const path = (key: "net" | "read" | "write") =>
    points.map((p, i) => `${i ? "L" : "M"}${x(p.x).toFixed(1)},${y(p[key]).toFixed(1)}`).join("");
  const active = hover ?? selected;
  const at = points[active];

  const onMove = (event: PointerEvent<SVGRectElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const px = event.clientX - box.left + PAD.left;
    let best = 0;
    points.forEach((p, i) => {
      if (Math.abs(x(p.x) - px) < Math.abs(x(points[best]!.x) - px)) best = i;
    });
    setHover(best);
  };

  return (
    <figure>
      <div ref={ref} className="relative">
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          aria-label="Predicted time saved per workload period as the storage budget grows, with replayed measurements."
          className="block overflow-visible"
        >
          {y.ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} stroke={t === 0 ? "var(--axis)" : "var(--grid)"} />
              <text x={PAD.left - 8} y={y(t) + 4} textAnchor="end" className="fill-ink-3 text-[11px] tabular">
                {ms(t)}
              </text>
            </g>
          ))}
          {x.ticks
            .filter((t) => t <= xMax * 1.001)
            .map((t) => (
              <text key={t} x={x(t)} y={HEIGHT - 12} textAnchor="middle" className="fill-ink-3 text-[11px] tabular">
                {bytes(t)}
              </text>
            ))}
          {at && (
            <line x1={x(at.x)} x2={x(at.x)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke="var(--border-strong)" />
          )}
          {SERIES.map((s) => (
            <path key={s.key} d={path(s.key)} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
          ))}
          {at &&
            SERIES.map((s) => (
              <circle key={s.key} cx={x(at.x)} cy={y(at[s.key])} r="4" fill={s.color} stroke="var(--surface)" strokeWidth="2" />
            ))}
          {replays.map((r, i) => (
            <g key={i}>
              <line x1={x(r.x)} x2={x(r.x)} y1={y(r.ci[0])} y2={y(r.ci[1])} stroke="var(--text)" strokeWidth="1.5" />
              <line x1={x(r.x) - 4} x2={x(r.x) + 4} y1={y(r.ci[0])} y2={y(r.ci[0])} stroke="var(--text)" strokeWidth="1.5" />
              <line x1={x(r.x) - 4} x2={x(r.x) + 4} y1={y(r.ci[1])} y2={y(r.ci[1])} stroke="var(--text)" strokeWidth="1.5" />
              <rect x={x(r.x) - 5} y={y(r.value) - 5} width="10" height="10" rx="2" fill="var(--text)" stroke="var(--surface)" strokeWidth="2">
                <title>{`${r.label}: measured ${signedMs(r.value)} [${signedMs(r.ci[0])}, ${signedMs(r.ci[1])}]`}</title>
              </rect>
            </g>
          ))}
          <rect
            x={PAD.left}
            y={PAD.top}
            width={Math.max(0, width - PAD.left - PAD.right)}
            height={HEIGHT - PAD.top - PAD.bottom}
            fill="transparent"
            onPointerMove={onMove}
            onPointerLeave={() => setHover(null)}
          />
        </svg>
        {hover != null && at && (
          <ChartTooltip x={x(at.x)} y={PAD.top} width={width}>
            <p className="mb-1 font-medium text-ink">Budget {at.label}</p>
            <TooltipRow color="var(--series-1)" label="net saved" value={signedMs(at.net)} />
            <TooltipRow color="var(--series-3)" label="read saved" value={ms(at.read)} />
            <TooltipRow color="var(--series-2)" label="write added" value={ms(at.write)} />
          </ChartTooltip>
        )}
      </div>
      <figcaption className="mt-3">
        <Legend
          items={[
            ...SERIES.map((s) => ({ label: s.label, color: s.color })),
            ...(replays.length ? [{ label: "Measured by replay, 95% interval", color: "var(--text)", shape: "rect" as const }] : []),
          ]}
        />
      </figcaption>
      <TableToggle>
        <DataTable
          head={["Storage budget", "Net saved", "Read saved", "Write added"]}
          rows={points.map((p) => [p.label, signedMs(p.net), ms(p.read), ms(p.write)])}
        />
        {replays.length > 0 && (
          <DataTable
            className="mt-4"
            head={["Replayed set", "Budget", "Measured net", "95% interval"]}
            rows={replays.map((r) => [r.label, bytes(r.x), signedMs(r.value), `[${signedMs(r.ci[0])}, ${signedMs(r.ci[1])}]`])}
          />
        )}
      </TableToggle>
    </figure>
  );
}
