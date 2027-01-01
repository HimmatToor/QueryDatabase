import { CheckCircle2, CircleDashed, FlaskConical, Play, Sparkles } from "lucide-react";
import { Suspense, use, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { RunsChart } from "../components/charts/RunsChart";
import { CodeBlock, layoutSql } from "../components/Code";
import { PlanTree } from "../components/PlanTree";
import { VerdictBadge, VERDICTS } from "../components/Verdict";
import {
  Badge,
  Button,
  Card,
  cx,
  EstimateTag,
  MeasuredTag,
  PageHeader,
  SectionTitle,
  Spinner,
} from "../components/ui";
import type {
  CandidateView,
  DatabaseView,
  JobView,
  Measured,
  QueryView,
  RecommendResponse,
} from "../data/types";
import { api, useApi } from "../lib/api";
import { databases, querySet } from "../lib/data";
import { findingLabel } from "../lib/findings";
import { fixed, ms, speedup } from "../lib/format";
import { indexLabel, ORIGIN_LABELS } from "../lib/indexes";

function MeasuredCell({ m }: { m: Measured | null | undefined }) {
  if (!m) return <span className="text-ink-3">Not measured</span>;
  if (m.status !== "ok" || m.speedup == null) return <span className="text-ink-3">{m.status}</span>;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap tabular">
      {m.helpful ? (
        <CheckCircle2 className="size-3.5 text-good" aria-label="helpful" />
      ) : (
        <CircleDashed className="size-3.5 text-ink-3" aria-label="not helpful" />
      )}
      <span className={cx("font-medium", m.helpful ? "text-ink" : "text-ink-2")}>{speedup(m.speedup)}</span>
      {m.ci95 && (
        <span className="text-xs text-ink-3">
          [{speedup(m.ci95[0])}, {speedup(m.ci95[1])}]
        </span>
      )}
    </span>
  );
}

function Candidates({
  query,
  selected,
  onSelect,
}: {
  query: QueryView;
  selected: number;
  onSelect: (i: number) => void;
}) {
  return (
    <div tabIndex={0} role="region" aria-label="Candidate indexes" className="overflow-x-auto rounded-lg border border-line">
      <table className="w-full min-w-[720px] text-left text-sm">
        <caption className="sr-only">
          Candidate indexes, the advisor's picks first. Select a measured row to see its timed runs.
        </caption>
        <thead className="bg-surface-2 text-xs text-ink-3">
          <tr>
            <th scope="col" className="px-3 py-2 font-medium">Pick</th>
            <th scope="col" className="px-3 py-2 font-medium">Index</th>
            <th scope="col" className="px-3 py-2 font-medium">From</th>
            <th scope="col" className="px-3 py-2 font-medium">
              HypoPG cost <EstimateTag />
            </th>
            <th scope="col" className="px-3 py-2 font-medium">Ranker score</th>
            <th scope="col" className="px-3 py-2 font-medium">
              Speedup <MeasuredTag />
            </th>
          </tr>
        </thead>
        <tbody>
          {query.candidates.map((c, i) => {
            const active = i === selected;
            return (
              <tr
                key={c.ddl}
                className={cx(
                  "border-t border-line",
                  active ? "bg-accent-wash" : c.recommended_rank ? "bg-surface" : "",
                )}
              >
                <td className="px-3 py-2 font-mono text-xs">
                  {c.recommended_rank ? (
                    <Badge tone="accent">#{c.recommended_rank}</Badge>
                  ) : (
                    <span className="text-ink-3">–</span>
                  )}
                </td>
                <td className="px-3 py-2">
                  <button
                    type="button"
                    onClick={() => onSelect(i)}
                    disabled={!c.measured}
                    aria-pressed={active}
                    className="text-left font-mono text-xs text-ink hover:text-accent-text disabled:cursor-default disabled:hover:text-ink"
                  >
                    {indexLabel(c.index)}
                  </button>
                </td>
                <td className="px-3 py-2">
                  <span className="flex flex-wrap gap-1">
                    <Badge>{ORIGIN_LABELS[c.origin]}</Badge>
                    {c.proposed_by_llm && c.origin !== "llm" && <Badge>LLM too</Badge>}
                  </span>
                </td>
                <td className="px-3 py-2 font-mono text-xs text-ink-2 tabular">
                  {c.estimated_cost_ratio != null ? `×${fixed(c.estimated_cost_ratio, 3)}` : "–"}
                  {c.used_in_hypothetical_plan === false && <span className="ml-1 text-ink-3">(unused)</span>}
                </td>
                <td className="px-3 py-2 font-mono text-xs text-ink-2 tabular">
                  {c.ranker_score != null ? fixed(c.ranker_score, 2) : "–"}
                </td>
                <td className="px-3 py-2 text-xs">
                  <MeasuredCell m={c.measured} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function LiveBenchmark({ query, candidate }: { query: QueryView; candidate: CandidateView }) {
  const [job, setJob] = useState<JobView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = job != null && (job.status === "queued" || job.status === "running");

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      api.job(job.id).then(setJob, (e: Error) => setError(e.message));
    }, 2000);
    return () => clearInterval(timer);
  }, [running, job?.id]);

  const start = async () => {
    setError(null);
    try {
      const created = await api.benchmark(
        { database_id: query.database_id, query_id: query.id },
        candidate.index,
      );
      setJob(await api.job(created.job_id));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="mt-4 rounded-lg border border-dashed border-line-strong p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-ink-2">
          Local mode: measure this index again in your sandbox, with the full protocol.
        </p>
        <Button onClick={start} disabled={running}>
          <FlaskConical className="size-4" aria-hidden="true" />
          {running ? `Measuring (${job?.status})` : "Measure in sandbox"}
        </Button>
      </div>
      <div aria-live="polite" className="mt-2 text-sm">
        {error && <p className="text-bad">{error}</p>}
        {job?.status === "failed" && <p className="text-bad">Benchmark failed: {job.error}</p>}
        {job?.status === "done" && job.result && (
          <p className="text-ink">
            Live measurement: <MeasuredCell m={job.result} /> ({ms(job.result.baseline_ms)} →{" "}
            {ms(job.result.candidate_ms)})
          </p>
        )}
      </div>
    </div>
  );
}

function LiveAdvice({ query }: { query: QueryView }) {
  const [advice, setAdvice] = useState<RecommendResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setAdvice(await api.recommend({ database_id: query.database_id, query_id: query.id }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mt-4 rounded-lg border border-dashed border-line-strong p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-ink-2">Run the frozen advisor live on the API's CPU; this takes several seconds.</p>
        <Button onClick={run} disabled={busy}>
          <Sparkles className="size-4" aria-hidden="true" />
          {busy ? "Running…" : "Run advisor live"}
        </Button>
      </div>
      <div aria-live="polite" className="mt-2 text-sm">
        {error && <p className="text-bad">{error}</p>}
        {advice && (
          <p className="text-ink-2">
            Live picks ({advice.source}):{" "}
            {advice.picks.length ? (
              advice.picks.map((p) => (
                <code key={indexLabel(p)} className="mr-2 font-mono text-xs text-ink">
                  {indexLabel(p)}
                </code>
              ))
            ) : (
              <span className="text-ink">no index</span>
            )}
            {advice.seconds?.total != null && <span className="text-ink-3"> · {advice.seconds.total.toFixed(1)} s</span>}
          </p>
        )}
      </div>
    </div>
  );
}

function summaryLine(query: QueryView) {
  const first = query.candidates.find((c) => c.recommended_rank === 1);
  if (!first) {
    return query.improvable
      ? `The advisor recommended nothing, but a measured index was up to ${speedup(query.best_speedup)} faster.`
      : "The advisor recommended nothing, and no measured index helped.";
  }
  const m = first.measured;
  const result = m?.speedup != null ? `measured ${speedup(m.speedup)}` : "not measured";
  return `First pick ${indexLabel(first.index)}: ${result}${
    query.improvable && !m?.helpful ? `; the best measured index was ${speedup(query.best_speedup)}` : ""
  }.`;
}

function QueryDetail({ query }: { query: QueryView }) {
  const apiState = useApi();
  const defaultIndex = useMemo(() => {
    const first = query.candidates.findIndex((c) => c.recommended_rank === 1 && c.measured);
    if (first >= 0) return first;
    let best = -1;
    query.candidates.forEach((c, i) => {
      const s = c.measured?.speedup ?? -1;
      if (s > (query.candidates[best]?.measured?.speedup ?? -1)) best = i;
    });
    return Math.max(0, best);
  }, [query]);
  const [selected, setSelected] = useState(defaultIndex);
  useEffect(() => {
    setSelected(defaultIndex);
  }, [defaultIndex]);
  const candidate = query.candidates[selected];
  const health = apiState.status === "online" ? apiState.health : null;

  return (
    <div className="min-w-0 space-y-10">
      <section aria-labelledby="query-title">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="query-title" className="font-mono text-base font-semibold text-ink">
            {query.id}
          </h2>
          <Badge>{query.shape.replaceAll("_", " ")}</Badge>
          <VerdictBadge verdict={query.verdict} />
        </div>
        <p className="mt-2 text-sm text-ink-2">{VERDICTS[query.verdict].explain}</p>
        {(query.improvable || query.verdict === "false_positive") && (
          <p className="mt-1 text-sm text-ink">{summaryLine(query)}</p>
        )}
        <CodeBlock code={layoutSql(query.sql)} label="query.sql" className="mt-4" />
        {health?.live_inference && <LiveAdvice query={query} />}
      </section>

      <section aria-labelledby="plan-title">
        <SectionTitle id="plan-title" title="Execution plan">
          EXPLAIN ANALYZE from the labelling run. Bars show each node&apos;s share of the run time;
          amber nodes carry a finding.
        </SectionTitle>
        <PlanTree plan={query.plan} findings={query.findings} />
        {query.findings.length > 0 && (
          <ul className="mt-4 grid gap-2 sm:grid-cols-2">
            {query.findings.map((f) => (
              <li key={`${f.kind}-${f.node_id}`} className="rounded-lg border border-line p-3 text-sm">
                <span className="font-medium text-ink">{findingLabel(f.kind)}</span>
                <span className="ml-2 text-ink-3">node {f.node_id}</span>
                <p className="mt-1 text-xs text-ink-2">
                  {Math.round(f.severity * 100)}% of execution time
                  {typeof f.evidence.relation === "string" && ` on ${f.evidence.relation}`}
                  {typeof f.evidence.filter === "string" && (
                    <code className="mt-1 block font-mono break-words text-ink-3">{f.evidence.filter}</code>
                  )}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="candidates-title">
        <SectionTitle id="candidates-title" title="Candidates">
          Rules, seeded random variations and the fine-tuned model propose; HypoPG estimates
          each; the ranker scores them (threshold {fixed(query.ranker_threshold, 2)}). Only the
          speedup column is measured.
        </SectionTitle>
        <Candidates query={query} selected={selected} onSelect={setSelected} />
        {query.llm_output.length === 0 && (
          <p className="mt-2 text-xs text-ink-3">The fine-tuned model answered &ldquo;no index&rdquo; for this query.</p>
        )}
      </section>

      {candidate?.measured && (
        <section aria-labelledby="runs-title">
          <SectionTitle id="runs-title" title="Measured runs">
            <span className="font-mono">{indexLabel(candidate.index)}</span>: every timed run,
            baseline passes before and after pooled. {candidate.measured.helpful ? "Counts as helpful" : "Does not count as helpful"} (at least 1.2×, interval above 1, at least 5 ms saved).
          </SectionTitle>
          <Card className="p-4 sm:p-5">
            <RunsChart measured={candidate.measured} />
          </Card>
          {health?.benchmarks && <LiveBenchmark query={query} candidate={candidate} />}
        </section>
      )}
    </div>
  );
}

function QueryList({
  db,
  queries,
  current,
  onPick,
}: {
  db: DatabaseView;
  queries: QueryView[];
  current: string;
  onPick: (id: string) => void;
}) {
  return (
    <nav aria-label={`Queries in ${db.name}`}>
      <ul className="flex gap-2 overflow-x-auto pb-2 lg:flex-col lg:overflow-visible lg:pb-0">
        {queries.map((q) => (
          <li key={q.id} className="shrink-0">
            <button
              type="button"
              onClick={() => onPick(q.id)}
              aria-current={q.id === current ? "true" : undefined}
              className={cx(
                "w-52 rounded-lg border px-3 py-2 text-left transition lg:w-full",
                q.id === current ? "border-line-strong bg-surface-2" : "border-transparent hover:bg-surface",
              )}
            >
              <span className="flex items-center justify-between gap-2">
                <span className="truncate font-mono text-xs text-ink">{q.id}</span>
              </span>
              <span className="mt-1 flex items-center justify-between gap-2">
                <span className="truncate text-xs text-ink-3">{q.shape.replaceAll("_", " ")}</span>
                <VerdictBadge verdict={q.verdict} />
              </span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

function Explorer() {
  const dbs = use(databases());
  const [params, setParams] = useSearchParams();
  const db = dbs.find((d) => d.id === params.get("db")) ?? dbs.find((d) => d.dataset === "synthetic") ?? dbs[0]!;
  const set = use(querySet(db.id));
  const query =
    set.queries.find((q) => q.id === params.get("q")) ??
    set.queries.find((q) => q.verdict === "hit") ??
    set.queries[0]!;
  const choose = (next: { db?: string; q?: string }) =>
    setParams({ db: next.db ?? db.id, ...(next.q ? { q: next.q } : {}) }, { replace: true });
  const counts = set.queries.reduce<Record<string, number>>((acc, q) => {
    acc[q.verdict] = (acc[q.verdict] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <div className="grid grid-cols-1 gap-8 lg:grid-cols-[17rem_minmax(0,1fr)]">
      <aside className="min-w-0 space-y-4 lg:sticky lg:top-24 lg:self-start">
        <div>
          <label htmlFor="db" className="text-xs font-medium text-ink-3">Database</label>
          <select
            id="db"
            value={db.id}
            onChange={(e) => choose({ db: e.target.value })}
            className="mt-1.5 h-10 w-full rounded-lg border border-line-strong bg-surface px-3 text-sm text-ink"
          >
            {dbs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
          <p className="mt-2 text-xs/5 text-ink-2">{db.description}</p>
          <p className="mt-1 text-xs text-ink-3">
            {db.tables.length} tables · {db.queries.length} featured queries ·{" "}
            {Object.entries(counts)
              .map(([v, n]) => `${n} ${VERDICTS[v as QueryView["verdict"]].label.toLowerCase()}`)
              .join(", ")}
          </p>
        </div>
        <QueryList db={db} queries={set.queries} current={query.id} onPick={(q) => choose({ q })} />
        {db.attribution && <p className="text-[0.6875rem]/4 text-ink-3">{db.attribution}</p>}
      </aside>
      <QueryDetail key={`${db.id}/${query.id}`} query={query} />
    </div>
  );
}

export default function Playground() {
  const apiState = useApi();
  return (
    <div className="mx-auto max-w-7xl px-4 py-14 sm:px-6">
      <PageHeader eyebrow="Playground" title="Follow one query from plan to proof">
        <p>
          Featured test-split queries, sampled in proportion to how the advisor did on each
          database, failures included. Pick one to see its plan, the candidates the advisor
          weighed, and the runs that decided whether an index helps.
        </p>
        {apiState.status !== "online" && (
          <p className="mt-3 inline-flex items-center gap-2 text-sm text-ink-3">
            <Play className="size-3.5" aria-hidden="true" />
            Showing precomputed results. Live analysis and benchmarks need a local API.
          </p>
        )}
      </PageHeader>
      <Suspense fallback={<Spinner label="Loading queries" />}>
        <Explorer />
      </Suspense>
    </div>
  );
}
