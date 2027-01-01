// Minimal chart kit: scales, ticks, a tooltip, a legend and a table-view toggle.
// Marks follow the dataviz specs: hairline solid grid, 2px lines, >= 8px dots with a
// surface ring, text in ink tokens, colour only on marks.

import { useCallback, useState, type ReactNode } from "react";
import { cx } from "../ui";

export type Scale = ((v: number) => number) & { ticks: number[] };

function niceStep(span: number, target: number): number {
  const raw = span / Math.max(1, target);
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  return (unit >= 5 ? 10 : unit >= 2 ? 5 : unit >= 1 ? 2 : 1) * power;
}

export function linear(
  domain: [number, number],
  range: [number, number],
  tickCount = 5,
): Scale {
  let [d0, d1] = domain;
  if (d0 === d1) {
    d0 -= 1;
    d1 += 1;
  }
  const step = niceStep(d1 - d0, tickCount);
  const lo = Math.floor(d0 / step) * step;
  const hi = Math.ceil(d1 / step) * step;
  const f = ((v: number) => range[0] + ((v - lo) / (hi - lo)) * (range[1] - range[0])) as Scale;
  f.ticks = [];
  for (let t = lo; t <= hi + step / 2; t += step) f.ticks.push(Number(t.toPrecision(12)));
  return f;
}

/** Log scale over the data's own range; ticks at 1, 2 and 5 × 10^n inside it. */
export function log(domain: [number, number], range: [number, number]): Scale {
  const lo = Math.log10(Math.max(domain[0], 1e-6));
  const hi = Math.max(Math.log10(Math.max(domain[1], 1e-6)), lo + 0.1);
  const f = ((v: number) =>
    range[0] + ((Math.log10(Math.max(v, 1e-6)) - lo) / (hi - lo)) * (range[1] - range[0])) as Scale;
  const inside = (steps: number[]) => {
    const out: number[] = [];
    for (let p = Math.floor(lo); p <= Math.ceil(hi); p += 1) {
      for (const s of steps) {
        const t = s * 10 ** p;
        if (Math.log10(t) >= lo && Math.log10(t) <= hi) out.push(Number(t.toPrecision(6)));
      }
    }
    return out;
  };
  f.ticks = inside([1, 2, 5]);
  if (f.ticks.length < 3) f.ticks = inside([1, 2, 3, 4, 5, 6, 7, 8, 9]);
  if (f.ticks.length > 8) f.ticks = inside([1]);
  return f;
}

export function ChartTooltip({
  x,
  y,
  width,
  children,
}: {
  x: number;
  y: number;
  width: number;
  children: ReactNode;
}) {
  const flip = x > width * 0.62;
  return (
    <div
      role="presentation"
      className="pointer-events-none absolute z-10 min-w-36 rounded-lg border border-line-strong bg-surface px-3 py-2 text-xs shadow-card"
      style={{
        left: flip ? undefined : x + 12,
        right: flip ? width - x + 12 : undefined,
        top: Math.max(0, y - 12),
      }}
    >
      {children}
    </div>
  );
}

export function TooltipRow({
  color,
  label,
  value,
  dashed,
}: {
  color: string;
  label: string;
  value: string;
  dashed?: boolean;
}) {
  return (
    <div className="flex items-center gap-2 py-0.5">
      <svg width="12" height="4" aria-hidden="true">
        <line
          x1="0"
          y1="2"
          x2="12"
          y2="2"
          stroke={color}
          strokeWidth="2"
          strokeLinecap="round"
          strokeDasharray={dashed ? "3 2" : undefined}
        />
      </svg>
      <span className="font-semibold text-ink tabular">{value}</span>
      <span className="text-ink-2">{label}</span>
    </div>
  );
}

export function Legend({
  items,
}: {
  items: { label: string; color: string; shape?: "line" | "dot" | "rect" }[];
}) {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-ink-2">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-2">
          <svg width="14" height="10" aria-hidden="true">
            {item.shape === "dot" ? (
              <circle cx="7" cy="5" r="4" fill={item.color} />
            ) : item.shape === "rect" ? (
              <rect x="1" y="1" width="12" height="8" rx="2" fill={item.color} />
            ) : (
              <line x1="1" y1="5" x2="13" y2="5" stroke={item.color} strokeWidth="2" strokeLinecap="round" />
            )}
          </svg>
          {item.label}
        </li>
      ))}
    </ul>
  );
}

/** Every chart has a table view, so no value is reachable only by hovering. */
export function TableToggle({ children, label = "Show as table" }: { children: ReactNode; label?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-3">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="text-xs font-medium text-ink-2 underline decoration-line-strong underline-offset-4 hover:text-ink"
      >
        {open ? "Hide table" : label}
      </button>
      {open && (
        <div tabIndex={0} role="region" aria-label="Chart data" className="mt-3 overflow-x-auto">
          {children}
        </div>
      )}
    </div>
  );
}

export function DataTable({
  head,
  rows,
  className,
}: {
  head: ReactNode[];
  rows: ReactNode[][];
  className?: string;
}) {
  return (
    <table className={cx("w-full text-left text-xs tabular", className)}>
      <thead>
        <tr className="border-b border-line text-ink-3">
          {head.map((h, i) => (
            <th key={i} scope="col" className="py-2 pr-4 font-medium whitespace-nowrap">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i} className="border-b border-line last:border-0">
            {row.map((cell, j) => (
              <td key={j} className="py-1.5 pr-4 whitespace-nowrap text-ink-2">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function useWidth(): [(el: HTMLDivElement | null) => void, number] {
  const [width, setWidth] = useState(640);
  // A stable callback ref (React 19 runs its returned cleanup on detach).
  const ref = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.max(260, Math.round(entry.contentRect.width)));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}
