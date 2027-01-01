import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import { Suspense, use, useState } from "react";
import { IntervalChart } from "../components/charts/IntervalChart";
import { DataTable, TableToggle } from "../components/charts/kit";
import { Badge, Card, cx, MeasuredTag, PageHeader, SectionTitle, Spinner, Stat } from "../components/ui";
import { REPO_URL, results } from "../lib/data";
import { count, fixed, ms, percent, signed } from "../lib/format";
import {
  DATASET_LABELS,
  METHOD_LABELS,
  resultsData,
  WORKLOAD_METHOD_LABELS,
  type Metric,
  type ResultsData,
  type Summary,
} from "../lib/results";

const DATASETS = ["all", "synthetic", "stackexchange", "job"] as const;
type Dataset = (typeof DATASETS)[number];

const COMPARISONS: { key: string; label: string }[] = [
  { key: "advisor_minus_ranker", label: "Ranker only (no LLM)" },
  { key: "advisor_minus_generator_finetuned_q4", label: "Fine-tuned LLM only (no ranker)" },
  { key: "advisor_minus_gated_strict_base_q4", label: "Same rule, untuned LLM" },
  { key: "advisor_minus_hypopg_cost_tuned", label: "HypoPG cost, tuned threshold" },
  { key: "advisor_minus_hypopg_cost", label: "HypoPG cost, default" },
  { key: "advisor_minus_dexter", label: "Dexter" },
  { key: "advisor_minus_rules_only", label: "Rules, first candidate" },
];

const ci = (m: Metric | undefined) => (m ? `[${fixed(m.ci95[0])}, ${fixed(m.ci95[1])}]` : "");

function summaryFor(r: ResultsData, method: string, ds: Dataset): Summary | undefined {
  const m = r.methods[method];
  return ds === "all" ? m?.all : m?.by_dataset[ds];
}

function comparisonFor(r: ResultsData, key: string, ds: Dataset) {
  return ds === "all" ? r.comparisons[key] : r.comparisons_by_dataset[ds]?.[key];
}

function Direction({ m }: { m: Metric }) {
  const [lo, hi] = m.ci95;
  if (lo != null && lo > 0)
    return (
      <Badge tone="good">
        <ArrowUpRight className="size-3" aria-hidden="true" />
        Advisor better
      </Badge>
    );
  if (hi != null && hi < 0)
    return (
      <Badge tone="bad">
        <ArrowDownRight className="size-3" aria-hidden="true" />
        Advisor worse
      </Badge>
    );
  return (
    <Badge>
      <Minus className="size-3" aria-hidden="true" />
      No clear difference
    </Badge>
  );
}

function Tabs({ value, onChange }: { value: Dataset; onChange: (d: Dataset) => void }) {
  return (
    <div role="tablist" aria-label="Dataset" className="flex gap-1 overflow-x-auto rounded-lg border border-line p-1">
      {DATASETS.map((d) => (
        <button
          key={d}
          type="button"
          role="tab"
          id={`tab-${d}`}
          aria-selected={value === d}
          aria-controls="dataset-panel"
          tabIndex={value === d ? 0 : -1}
          onClick={() => onChange(d)}
          onKeyDown={(e) => {
            const i = DATASETS.indexOf(value);
            if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
              const next = DATASETS[(i + (e.key === "ArrowRight" ? 1 : DATASETS.length - 1)) % DATASETS.length]!;
              onChange(next);
              document.getElementById(`tab-${next}`)?.focus();
            }
          }}
          className={cx(
            "rounded-md px-3 py-1.5 text-sm whitespace-nowrap transition",
            value === d ? "bg-surface-3 text-ink" : "text-ink-3 hover:text-ink",
          )}
        >
          {DATASET_LABELS[d]}
        </button>
      ))}
    </div>
  );
}

function PerQuery({ r }: { r: ResultsData }) {
  const [ds, setDs] = useState<Dataset>("all");
  const advisor = summaryFor(r, "advisor", ds)!;
  const methods = Object.keys(METHOD_LABELS).filter((m) => summaryFor(r, m, ds));
  const rows = methods
    .map((m) => ({ m, s: summaryFor(r, m, ds)! }))
    .filter(({ s }) => s.balanced_score.value != null)
    .sort((a, b) => b.s.balanced_score.value! - a.s.balanced_score.value!);
  const worse = COMPARISONS.filter(({ key }) => {
    const c = comparisonFor(r, key, ds);
    return c && c.balanced_score.ci95[1] != null && c.balanced_score.ci95[1] < 0;
  });

  return (
    <section aria-labelledby="per-query-title" className="space-y-6">
      <SectionTitle id="per-query-title" title="Per-query recommendations">
        Each method proposes up to {r.budget} indexes per query. Hit@1: the first pick is
        measured helpful. False positive: it recommends an index where none helps. Balanced score
        averages hit@1 and 1 − false-positive rate.
      </SectionTitle>
      <Tabs value={ds} onChange={setDs} />
      <div id="dataset-panel" role="tabpanel" aria-labelledby={`tab-${ds}`} className="space-y-6">
        <p className="text-sm text-ink-2">
          {count(advisor.queries)} queries, {count(advisor.improvable)} of which some index
          measurably speeds up.
          {ds === "job" &&
            ` Only ${advisor.queries - advisor.improvable} JOB queries have no helpful index, so its false-positive rate is not informative.`}
        </p>
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
          <Card className="p-4 sm:p-5">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-medium text-ink">Balanced score, 95% interval</h3>
              <MeasuredTag>Measured labels</MeasuredTag>
            </div>
            <IntervalChart
              label={`Balanced score by method, ${DATASET_LABELS[ds]}`}
              domain={[0, 1]}
              reference={0.5}
              referenceLabel="never recommend"
              rows={rows.map(({ m, s }) => ({
                key: m,
                label: METHOD_LABELS[m]!,
                value: s.balanced_score.value!,
                ci: [s.balanced_score.ci95[0] ?? 0, s.balanced_score.ci95[1] ?? 0],
                highlight: m === "advisor",
              }))}
            />
            <TableToggle>
              <DataTable
                head={["Method", "Balanced", "95% interval", "Hit@1", "Hit@3", "False positives"]}
                rows={rows.map(({ m, s }) => [
                  METHOD_LABELS[m],
                  fixed(s.balanced_score.value),
                  ci(s.balanced_score),
                  fixed(s.hit_at_1.value),
                  fixed(s.hit_at_3.value),
                  fixed(s.false_positive_rate.value),
                ])}
              />
            </TableToggle>
          </Card>
          <Card className="p-4 sm:p-5">
            <h3 className="text-sm font-medium text-ink">Advisor against each alternative</h3>
            <p className="mt-1 text-xs text-ink-3">Difference in balanced score, paired bootstrap over the same queries.</p>
            <ul className="mt-4 divide-y divide-line">
              {COMPARISONS.map(({ key, label }) => {
                const c = comparisonFor(r, key, ds);
                if (!c) return null;
                return (
                  <li key={key} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                    <div>
                      <p className="text-sm text-ink">vs {label}</p>
                      <p className="font-mono text-xs text-ink-3 tabular">
                        {signed(c.balanced_score.value)} [{signed(c.balanced_score.ci95[0])}, {signed(c.balanced_score.ci95[1])}]
                      </p>
                    </div>
                    <Direction m={c.balanced_score} />
                  </li>
                );
              })}
            </ul>
          </Card>
        </div>
        {worse.length > 0 && (
          <Card className="border-[color-mix(in_srgb,var(--bad)_35%,transparent)] bg-bad-wash p-5">
            <h3 className="font-medium text-ink">Where the advisor falls short here</h3>
            <p className="mt-1 text-sm text-ink-2">
              On {DATASET_LABELS[ds]?.toLowerCase()}, the advisor scores measurably lower than:{" "}
              {worse.map((w) => w.label).join("; ")}.
              {(ds === "job" || ds === "all") &&
                " The fine-tuned model was trained on synthetic schemas only; on JOB it proposes poor indexes, and requiring the model and ranker to agree vetoes most of the ranker's good picks."}
            </p>
          </Card>
        )}
      </div>
    </section>
  );
}

function Validation({ r }: { r: ResultsData }) {
  const val = r.validation_advisor.balanced_score;
  const test = r.methods.advisor!.all.balanced_score;
  const tuning = r.comparisons.generator_finetuned_q4_minus_generator_base_q4!.balanced_score;
  return (
    <section aria-labelledby="validation-title">
      <SectionTitle id="validation-title" title="Validation against test">
        The advisor&apos;s combination rule was chosen on the validation split, so its validation
        score is optimistic. The test split was run once, after the advisor was frozen.
      </SectionTitle>
      <Card className="p-5">
        <dl className="grid grid-cols-1 gap-6 sm:grid-cols-3">
          <Stat label="Advisor, validation" value={fixed(val.value)} detail={ci(val)} />
          <Stat label="Advisor, test" value={fixed(test.value)} detail={ci(test)} />
          <Stat label="Fine-tuning effect (LLM alone)" value={signed(tuning.value)} detail={`[${signed(tuning.ci95[0])}, ${signed(tuning.ci95[1])}] balanced score`} />
        </dl>
      </Card>
    </section>
  );
}

function Workloads({ r }: { r: ResultsData }) {
  const splits = Object.keys(r.workloads);
  return (
    <section aria-labelledby="workloads-title">
      <SectionTitle id="workloads-title" title="Workload optimizer">
        Each chosen index set is replayed over the whole workload in Postgres. A gain or loss is
        verified only when its 95% interval excludes zero; write-heavy replays are noisy, so many
        land in between.
      </SectionTitle>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {splits.map((split) => {
          const w = r.workloads[split]!;
          const differ = w.greedy_vs_exact.rows.filter((row) => !row.same_set);
          const exactBetter = differ.filter((row) => row.set_objective_greedy_minus_exact < 0).length;
          return (
            <Card key={split} className="p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-medium text-ink">{split.charAt(0).toUpperCase() + split.slice(1)} split</h3>
                <span className="text-xs text-ink-3">{w.schemas.join(", ")}</span>
              </div>
              <div tabIndex={0} role="region" aria-label={`${split} workload results`} className="mt-4 overflow-x-auto">
                <DataTable
                  head={["Method", "Verified gains", "Verified losses", "Empty sets"]}
                  rows={Object.entries(w.methods).map(([name, m]) => [
                    <span className={cx(name.startsWith("greedy") && !name.includes("ignoring") ? "text-ink" : "")}>{WORKLOAD_METHOD_LABELS[name] ?? name}</span>,
                    `${m.verified_gain} / ${m.instances}`,
                    <span className={m.verified_loss ? "font-semibold text-bad" : "text-good"}>{`${m.verified_loss} / ${m.instances}`}</span>,
                    m.empty_set,
                  ])}
                />
              </div>
              <p className="mt-4 text-xs/5 text-ink-2">
                Greedy and exact chose the same set in {w.greedy_vs_exact.same_set} of{" "}
                {w.greedy_vs_exact.instances} instances; CP-SAT proved every solution optimal
                {w.greedy_vs_exact.exact_all_optimal ? "" : " (not all)"}. Where they differ, exact
                scores higher on greedy&apos;s own objective in {exactBetter} of {differ.length}.
                Measured savings were a median {percent(w.prediction.median_measured_over_predicted)} of
                predicted, over {w.prediction.sets} replayed sets.
              </p>
            </Card>
          );
        })}
      </div>
    </section>
  );
}

function Latency({ r }: { r: ResultsData }) {
  const stages = ["probe", "analyze", "generate", "estimate", "rank", "total"];
  return (
    <section aria-labelledby="latency-title">
      <SectionTitle id="latency-title" title="Latency and memory">
        The whole advisor on CPU over {r.latency.queries} validation queries, machine idle. Almost
        all of the time is the 1.5B model generating its answer.
      </SectionTitle>
      <Card tabIndex={0} role="region" aria-label="Latency by stage" className="overflow-x-auto p-5">
        <DataTable
          head={["Stage", "p50", "p95"]}
          rows={stages
            .filter((s) => r.latency.seconds[s])
            .map((s) => [
              <span className={s === "total" ? "font-semibold text-ink" : ""}>{s}</span>,
              ms(r.latency.seconds[s]!.p50 * 1000),
              ms(r.latency.seconds[s]!.p95 * 1000),
            ])}
        />
        <p className="mt-3 text-xs text-ink-3">
          Peak memory {(r.latency.peak_rss_mb / 1024).toFixed(1)} GB. Valid JSON from the model:{" "}
          {Object.entries(r.generators)
            .map(([name, g]) => `${name} ${percent(g.valid_output_rate, 1)}`)
            .join(", ")}
          .
        </p>
      </Card>
    </section>
  );
}

function Report() {
  const raw = use(results());
  const r = resultsData(raw);
  const syn = r.methods.advisor!.by_dataset.synthetic!;
  const greedy = r.workloads[r.split]!.methods.greedy!;
  return (
    <div className="space-y-16">
      <dl className="grid grid-cols-1 gap-8 border-y border-line py-8 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Test queries" value={count(r.queries)} detail="Held-out synthetic schemas, Stack Exchange, JOB" />
        <Stat label="Advisor, all test queries" value={fixed(r.methods.advisor!.all.balanced_score.value)} detail={`balanced score ${ci(r.methods.advisor!.all.balanced_score)}`} />
        <Stat label="Advisor, unseen synthetic schemas" value={fixed(syn.balanced_score.value)} detail={`balanced score ${ci(syn.balanced_score)}`} />
        <Stat label="Optimizer verified losses" value={`${greedy.verified_loss} / ${greedy.instances}`} detail="write-aware greedy, test workloads" />
      </dl>
      <PerQuery r={r} />
      <Validation r={r} />
      <Workloads r={r} />
      <Latency r={r} />
      <section aria-labelledby="sources-title">
        <SectionTitle id="sources-title" title="Sources">
          Every number on this site is read from these files, exported at commit{" "}
          <a className="font-mono text-accent-text hover:underline" href={`${REPO_URL}/commit/${raw.commit}`} target="_blank" rel="noreferrer">
            {raw.commit}
          </a>
          .
        </SectionTitle>
        <ul className="grid gap-1.5 text-sm sm:grid-cols-2">
          {raw.sources.map((s) => (
            <li key={s}>
              <a href={`${REPO_URL}/blob/main/${s}`} target="_blank" rel="noreferrer" className="font-mono text-xs text-ink-2 hover:text-ink">
                {s}
              </a>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

export default function Results() {
  return (
    <div className="mx-auto max-w-7xl px-4 py-14 sm:px-6">
      <PageHeader eyebrow="Results" title="One test run, reported as it came out">
        <p>
          Queries from schemas the models never saw, scored against Dexter, HypoPG cost thresholds
          and the advisor&apos;s own ablations. Intervals are 95% bootstrap intervals over queries.
          Where QueryDatabase loses, it says so.
        </p>
      </PageHeader>
      <Suspense fallback={<Spinner label="Loading results" />}>
        <Report />
      </Suspense>
    </div>
  );
}
