import { Slider } from "radix-ui";
import { Cpu, RefreshCw } from "lucide-react";
import { Suspense, use, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { TradeoffChart, type ReplayMark, type TradeoffPoint } from "../components/charts/TradeoffChart";
import { Badge, Button, Card, EstimateTag, MeasuredTag, PageHeader, SectionTitle, Spinner, Stat } from "../components/ui";
import type { OptimizeResponse, WorkloadView } from "../data/types";
import { api, useApi } from "../lib/api";
import { databases, workload } from "../lib/data";
import { bytes, ms, percent, signedMs } from "../lib/format";
import { indexLabel } from "../lib/indexes";
import { WORKLOAD_METHOD_LABELS } from "../lib/results";

const WORKLOAD_IDS = ["syn_agriculture", "syn_logistics", "syn_recruiting", "stackexchange"];
const BUDGET_LABELS: Record<string, string> = { third: "⅓ of greedy's set", two_thirds: "⅔ of greedy's set", unlimited: "Unlimited" };

function SliderField({
  id,
  label,
  value,
  max,
  onChange,
  display,
}: {
  id: string;
  label: string;
  value: number;
  max: number;
  onChange: (v: number) => void;
  display: string;
}) {
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <span id={id} className="text-sm font-medium text-ink">
          {label}
        </span>
        <span className="font-mono text-sm text-accent-text tabular" aria-hidden="true">
          {display}
        </span>
      </div>
      <Slider.Root
        className="relative mt-3 flex h-5 w-full touch-none items-center select-none"
        value={[value]}
        min={0}
        max={max}
        step={1}
        onValueChange={([v]) => onChange(v ?? 0)}
      >
        <Slider.Track className="relative h-1.5 grow overflow-hidden rounded-full bg-surface-3">
          <Slider.Range className="absolute h-full rounded-full bg-accent" />
        </Slider.Track>
        <Slider.Thumb
          aria-labelledby={id}
          aria-valuetext={display}
          className="block size-5 rounded-full border-2 border-accent bg-surface shadow-card transition hover:scale-110"
        />
      </Slider.Root>
    </div>
  );
}

/** Weights that give reads `share` of baseline time, as the optimizer experiments do. */
function weights(view: WorkloadView, share: number) {
  const readTime = view.reads.reduce((s, r) => s + r.baseline_ms, 0);
  const writeTime = view.writes.reduce((s, w) => s + w.baseline_ms, 0);
  const each = writeTime > 0 ? ((1 - share) / share) * (readTime / writeTime) : 0;
  return [
    ...view.reads.map((r) => ({ query_id: r.id, kind: "read" as const, weight: 1 })),
    ...view.writes.map((w) => ({ query_id: w.id, kind: "write" as const, weight: each })),
  ];
}

function Simulator({ view }: { view: WorkloadView }) {
  const apiState = useApi();
  const [shareIndex, setShareIndex] = useState(4);
  const [budgetIndex, setBudgetIndex] = useState(view.budgets.length - 1);
  const [live, setLive] = useState<{ key: string; result: OptimizeResponse } | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const share = view.read_shares[shareIndex]!;
  const budget = view.budgets[budgetIndex] ?? null;
  const finite = view.budgets.filter((b): b is number => b != null);
  const largest = Math.round((Math.max(...finite) * (finite.length + 1)) / finite.length);
  const point = view.grid.find((g) => g.read_share === share && g.budget_bytes === budget)!;

  const series: TradeoffPoint[] = view.budgets.map((b) => {
    const g = view.grid.find((p) => p.read_share === share && p.budget_bytes === b)!;
    return {
      x: b ?? largest,
      label: bytes(b),
      net: g.predicted_net_ms,
      read: g.predicted_read_saved_ms,
      write: g.predicted_write_added_ms,
    };
  });
  const measuredHere = view.measured.filter((m) => Math.abs(m.read_share - share) < 1e-9);
  const replays: ReplayMark[] = measuredHere
    .filter((m) => m.method === "greedy")
    .map((m) => ({
      x: m.budget_bytes ?? largest,
      value: m.measured_net_ms,
      ci: m.measured_ci95,
      label: `Greedy, ${BUDGET_LABELS[m.budget] ?? m.budget}`,
    }));
  const liveKey = `${view.database_id}/${share}/${budget}`;
  const health = apiState.status === "online" ? apiState.health : null;

  const recompute = async () => {
    setBusy(true);
    setLiveError(null);
    try {
      const result = await api.optimize({
        database_id: view.database_id,
        items: weights(view, share),
        storage_budget_bytes: budget,
      });
      setLive({ key: liveKey, result });
    } catch (e) {
      setLiveError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-10">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <Card className="space-y-8 p-5">
          <SliderField
            id="share"
            label="Reads' share of workload time"
            value={shareIndex}
            max={view.read_shares.length - 1}
            onChange={setShareIndex}
            display={`${percent(share)} reads`}
          />
          <SliderField
            id="budget"
            label="Storage budget for new indexes"
            value={budgetIndex}
            max={view.budgets.length - 1}
            onChange={setBudgetIndex}
            display={bytes(budget)}
          />
          <p className="text-xs/5 text-ink-3">
            {view.reads.length} sampled reads run once per period; {view.writes.length} write
            batches (insert, update, delete of 100 rows) run often enough to take{" "}
            {percent(1 - share)} of the baseline time.
          </p>
          {health?.sandbox && (
            <div className="border-t border-line pt-5">
              <Button onClick={recompute} disabled={busy} className="w-full">
                <RefreshCw className="size-4" aria-hidden="true" />
                {busy ? "Optimizing…" : "Recompute on the live API"}
              </Button>
              <div aria-live="polite" className="mt-2 text-xs text-ink-2">
                {liveError && <p className="text-bad">{liveError}</p>}
                {live?.key === liveKey && (
                  <p>
                    Live greedy: {live.result.set.length} indexes, {bytes(live.result.bytes)},{" "}
                    predicted {signedMs(live.result.predicted_net_ms)} per period.
                  </p>
                )}
              </div>
            </div>
          )}
        </Card>

        <Card className="p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-semibold text-ink">Greedy&apos;s index set</h2>
            <EstimateTag>Predicted · calibrated HypoPG</EstimateTag>
          </div>
          <dl className="mt-5 grid grid-cols-2 gap-6 sm:grid-cols-4">
            <Stat label="Net saved / period" value={signedMs(point.predicted_net_ms)} />
            <Stat label="Read time saved" value={ms(point.predicted_read_saved_ms)} />
            <Stat label="Write time added" value={ms(point.predicted_write_added_ms)} />
            <Stat label="Storage used" value={bytes(point.bytes)} detail={`budget ${bytes(budget)}`} />
          </dl>
          {point.set.length ? (
            <ul className="mt-6 divide-y divide-line rounded-lg border border-line">
              {point.set.map((i) => {
                const idx = view.indexes[i]!;
                return (
                  <li key={i} className="flex items-center justify-between gap-4 px-3 py-2">
                    <code className="min-w-0 truncate font-mono text-xs text-ink">{indexLabel(idx.index)}</code>
                    <span className="shrink-0 font-mono text-xs text-ink-3 tabular">{bytes(idx.bytes)}</span>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="mt-6 rounded-lg border border-dashed border-line-strong p-4 text-sm text-ink-2">
              No index is worth its write cost at this mix: greedy recommends building nothing.
            </p>
          )}
        </Card>
      </div>

      <section aria-labelledby="tradeoff-title">
        <SectionTitle id="tradeoff-title" title="Read gain, write cost and storage">
          How greedy&apos;s predicted saving changes with the budget at {percent(share)} reads.
          Squares are whole-workload replays of the chosen set, measured in Postgres, where they
          exist (10%, 50% and 90% reads).
        </SectionTitle>
        <Card className="p-4 sm:p-5">
          <TradeoffChart points={series} replays={replays} selected={budgetIndex} />
        </Card>
      </section>

      <section aria-labelledby="replay-title">
        <SectionTitle id="replay-title" title="Measured replays at this mix">
          Each method&apos;s set replayed against the baseline passes around it. A gain or loss
          counts only when its 95% interval excludes zero.
        </SectionTitle>
        {measuredHere.length ? (
          <div tabIndex={0} role="region" aria-label="Measured replays" className="overflow-x-auto rounded-lg border border-line">
            <table className="w-full min-w-[640px] text-left text-sm">
              <thead className="bg-surface-2 text-xs text-ink-3">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Method</th>
                  <th scope="col" className="px-3 py-2 font-medium">Budget</th>
                  <th scope="col" className="px-3 py-2 font-medium">Indexes</th>
                  <th scope="col" className="px-3 py-2 font-medium">Predicted</th>
                  <th scope="col" className="px-3 py-2 font-medium">
                    Measured net <MeasuredTag />
                  </th>
                  <th scope="col" className="px-3 py-2 font-medium">Verdict</th>
                </tr>
              </thead>
              <tbody>
                {measuredHere.map((m) => {
                  const verdict = m.measured_ci95[0] > 0 ? "gain" : m.measured_ci95[1] < 0 ? "loss" : "unclear";
                  return (
                    <tr key={`${m.method}-${m.budget}`} className="border-t border-line">
                      <td className="px-3 py-2 text-ink">{WORKLOAD_METHOD_LABELS[m.method] ?? m.method}</td>
                      <td className="px-3 py-2 text-xs text-ink-2">{BUDGET_LABELS[m.budget] ?? m.budget}</td>
                      <td className="px-3 py-2 font-mono text-xs text-ink-2 tabular">{m.set.length}</td>
                      <td className="px-3 py-2 font-mono text-xs text-ink-2 tabular">{signedMs(m.predicted_net_ms)}</td>
                      <td className="px-3 py-2 font-mono text-xs text-ink tabular">
                        {signedMs(m.measured_net_ms)}{" "}
                        <span className="text-ink-3">
                          [{signedMs(m.measured_ci95[0])}, {signedMs(m.measured_ci95[1])}]
                        </span>
                      </td>
                      <td className="px-3 py-2">
                        {verdict === "gain" ? (
                          <Badge tone="good">Verified gain</Badge>
                        ) : verdict === "loss" ? (
                          <Badge tone="bad">Verified loss</Badge>
                        ) : (
                          <Badge>Within noise</Badge>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="rounded-lg border border-dashed border-line-strong p-4 text-sm text-ink-2">
            No replay was measured at {percent(share)} reads. Move the first slider to 10%, 50% or
            90% to see measured results.
          </p>
        )}
      </section>
    </div>
  );
}

function Picker() {
  const all = use(databases());
  const options = all.filter((d) => WORKLOAD_IDS.includes(d.id));
  const [params, setParams] = useSearchParams();
  const current = options.find((d) => d.id === params.get("db")) ?? options[0]!;
  const view = use(workload(current.id));
  const counts = useMemo(() => ({ reads: view.reads.length, writes: view.writes.length }), [view]);
  return (
    <>
      <div className="mb-8 flex flex-wrap items-end gap-4">
        <div>
          <label htmlFor="workload-db" className="text-xs font-medium text-ink-3">Database</label>
          <select
            id="workload-db"
            value={current.id}
            onChange={(e) => setParams({ db: e.target.value }, { replace: true })}
            className="mt-1.5 block h-10 w-64 max-w-full rounded-lg border border-line-strong bg-surface px-3 text-sm text-ink"
          >
            {options.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </div>
        <p className="pb-2 text-xs text-ink-3">
          <Cpu className="mr-1 inline size-3.5" aria-hidden="true" />
          {counts.reads} reads · {counts.writes} writes · {view.indexes.length} candidate indexes from the advisor
        </p>
      </div>
      <Simulator key={current.id} view={view} />
    </>
  );
}

export default function Workloads() {
  return (
    <div className="mx-auto max-w-7xl px-4 py-14 sm:px-6">
      <PageHeader eyebrow="Workload simulator" title="Every index costs something">
        <p>
          A read-heavy workload wants more indexes; a write-heavy one pays for each on every
          insert and update. Move the sliders to see which indexes the write-aware greedy
          optimizer keeps, and compare its predictions with measured replays of the whole
          workload.
        </p>
      </PageHeader>
      <Suspense fallback={<Spinner label="Loading workload" />}>
        <Picker />
      </Suspense>
    </div>
  );
}
