import { ArrowRight, Boxes, Gauge, GitCompareArrows, Layers, Sparkles, Terminal } from "lucide-react";
import { Suspense, use } from "react";
import { Link } from "react-router";
import { CodeBlock, Sql, layoutSql } from "../components/Code";
import { VerdictBadge } from "../components/Verdict";
import {
  ButtonLink,
  Card,
  ErrorBoundary,
  Eyebrow,
  ExternalButton,
  MeasuredTag,
  Spinner,
  Stat,
} from "../components/ui";
import type { CandidateView, QueryView } from "../data/types";
import { databases, querySet, REPO_URL, results } from "../lib/data";
import { findingLabel } from "../lib/findings";
import { count, fixed, ms, speedup } from "../lib/format";
import { resultsData } from "../lib/results";

/** The featured correct pick with the median measured speedup (JOB aside): a typical
 * win, not the best one. */
async function loadExample(): Promise<{ query: QueryView; pick: CandidateView; db: string } | null> {
  const dbs = (await databases()).filter((d) => d.dataset !== "job");
  const sets = await Promise.all(dbs.map((d) => querySet(d.id)));
  const wins = sets
    .flatMap((s, i) =>
      s.queries
        .filter((q) => q.verdict === "hit")
        .map((q) => ({ query: q, pick: q.candidates.find((c) => c.recommended_rank === 1)!, db: dbs[i]!.name })),
    )
    .filter((w) => w.pick?.measured?.speedup != null)
    .sort((a, b) => a.pick.measured!.speedup! - b.pick.measured!.speedup!);
  return wins[Math.floor(wins.length / 2)] ?? null;
}

let examplePromise: ReturnType<typeof loadExample> | null = null;
const example = () => (examplePromise ??= loadExample());

function HeroExample() {
  const found = use(example());
  if (!found) return null;
  const { query, pick, db } = found;
  const m = pick.measured!;
  const finding = query.findings[0];
  const ratio = m.candidate_ms && m.baseline_ms ? m.candidate_ms / m.baseline_ms : 0;
  return (
    <Card className="relative overflow-hidden text-left">
      <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
        <div className="flex items-center gap-2">
          <span className="flex gap-1.5" aria-hidden="true">
            <span className="size-2.5 rounded-full bg-surface-3" />
            <span className="size-2.5 rounded-full bg-surface-3" />
            <span className="size-2.5 rounded-full bg-surface-3" />
          </span>
          <span className="ml-2 font-mono text-xs text-ink-3">{db} · {query.id}</span>
        </div>
        <VerdictBadge verdict={query.verdict} />
      </div>
      <div className="space-y-4 p-4">
        <pre tabIndex={0} aria-label="Example query" className="overflow-x-auto rounded-lg bg-surface-2 p-3">
          <Sql sql={layoutSql(query.sql)} />
        </pre>
        {finding && (
          <p className="flex items-center gap-2 text-xs text-ink-2">
            <span className="rounded bg-warn-wash px-1.5 py-0.5 font-medium text-warn">Finding</span>
            {findingLabel(finding.kind)} takes {Math.round(finding.severity * 100)}% of the run time
          </p>
        )}
        <div>
          <p className="mb-1.5 text-xs text-ink-3">Recommended index</p>
          <code tabIndex={0} aria-label="Recommended index" className="block overflow-x-auto rounded-lg border border-line px-3 py-2 font-mono text-xs whitespace-nowrap text-accent-text">
            {pick.ddl}
          </code>
        </div>
        <div className="rounded-lg border border-line p-3">
          <div className="flex items-center justify-between">
            <span className="text-xs text-ink-3">Measured in Postgres</span>
            <MeasuredTag />
          </div>
          <div className="mt-3 space-y-2">
            <Bar label="Before" value={ms(m.baseline_ms)} width={1} tone="muted" />
            <Bar label="After" value={ms(m.candidate_ms)} width={ratio} tone="accent" />
          </div>
          <p className="mt-3 text-sm text-ink">
            <span className="text-xl font-semibold tabular">{speedup(m.speedup)}</span>{" "}
            <span className="text-ink-2">faster</span>
            {m.ci95 && (
              <span className="ml-2 text-xs text-ink-3 tabular">
                95% interval {speedup(m.ci95[0])} – {speedup(m.ci95[1])}
              </span>
            )}
          </p>
        </div>
      </div>
    </Card>
  );
}

function Bar({ label, value, width, tone }: { label: string; value: string; width: number; tone: "muted" | "accent" }) {
  return (
    <div className="grid grid-cols-[3.5rem_1fr_4.5rem] items-center gap-3 text-xs">
      <span className="text-ink-2">{label}</span>
      <span className="h-2 overflow-hidden rounded-full bg-surface-3">
        <span
          className="block h-full rounded-full"
          style={{
            width: `${Math.max(1.5, width * 100)}%`,
            background: tone === "accent" ? "var(--series-1)" : "var(--series-muted)",
          }}
        />
      </span>
      <span className="text-right font-mono text-ink tabular">{value}</span>
    </div>
  );
}

function Headlines() {
  const r = resultsData(use(results()));
  const syn = (m: string) => r.methods[m]?.by_dataset.synthetic?.balanced_score.value ?? null;
  const test = r.workloads[r.split]!.methods;
  const total = r.latency.seconds.total!;
  return (
    <dl className="grid grid-cols-1 gap-8 sm:grid-cols-2 lg:grid-cols-4">
      <Stat
        label="Balanced score, unseen schemas"
        value={fixed(syn("advisor"))}
        detail={`Dexter ${fixed(syn("dexter"))} · tuned HypoPG ${fixed(syn("hypopg_cost_tuned"))}`}
      />
      <Stat
        label="Verified losses, workload replays"
        value={`${test.greedy!.verified_loss} / ${test.greedy!.instances}`}
        detail={`${test.first_picks!.verified_loss} for per-query picks, ${test.greedy_ignoring_writes!.verified_loss} when writes are ignored`}
      />
      <Stat
        label="Test queries, all measured"
        value={count(r.queries)}
        detail="Held-out schemas, Stack Exchange and JOB"
      />
      <Stat
        label="Advisor latency on CPU, p95"
        value={`${total.p95.toFixed(1)} s`}
        detail={`${(r.latency.peak_rss_mb / 1024).toFixed(1)} GB memory, no GPU`}
      />
    </dl>
  );
}

function Loss() {
  const r = resultsData(use(results()));
  const job = (m: string) => r.methods[m]?.by_dataset.job;
  return (
    <p>
      On the Join Order Benchmark, the fine-tuned model has never seen anything like IMDB&apos;s
      schema, and the advisor&apos;s hit rate drops to{" "}
      <strong className="font-semibold text-ink tabular">{fixed(job("advisor")?.hit_at_1.value, 2)}</strong>{" "}
      against <strong className="font-semibold text-ink tabular">{fixed(job("ranker")?.hit_at_1.value, 2)}</strong>{" "}
      for the ranker alone. It is on the results page, with every other loss.
    </p>
  );
}

const STEPS = [
  {
    icon: Sparkles,
    title: "Propose",
    text: "Rules read the query and its EXPLAIN ANALYZE plan; a fine-tuned 1.5B code model suggests indexes as constrained JSON, never SQL.",
  },
  {
    icon: Layers,
    title: "Rank",
    text: "HypoPG estimates every candidate. A LightGBM ranker orders them, and the model and ranker must agree before anything is recommended.",
  },
  {
    icon: Gauge,
    title: "Prove",
    text: "The best candidates are built in a sandbox and timed against repeated baselines, with intervals from an A/A-calibrated noise model.",
  },
];

export function Home() {
  return (
    <>
      <section className="relative overflow-hidden border-b border-line">
        <div className="hero-grid pointer-events-none absolute inset-0" aria-hidden="true" />
        <div className="glow pointer-events-none absolute inset-0" aria-hidden="true" />
        <div className="relative mx-auto grid max-w-7xl grid-cols-1 items-center gap-12 px-4 pt-16 pb-20 sm:px-6 lg:grid-cols-[1.05fr_1fr] lg:pt-24 lg:pb-28">
          <div>
            <Link
              to="/results"
              className="inline-flex items-center gap-2 rounded-full border border-line bg-surface px-3 py-1 text-xs text-ink-2 transition hover:border-line-strong hover:text-ink"
            >
              <span className="rounded-full bg-accent px-1.5 py-px text-[0.625rem] font-semibold text-accent-ink uppercase">New</span>
              Final evaluation on held-out schemas
              <ArrowRight className="size-3" aria-hidden="true" />
            </Link>
            <h1 className="mt-6 text-4xl font-semibold tracking-tight text-balance text-ink sm:text-5xl lg:text-6xl">
              Index advice <span className="text-accent-text">you can prove.</span>
            </h1>
            <p className="mt-6 max-w-xl text-lg/8 text-pretty text-ink-2">
              QueryDatabase finds the PostgreSQL indexes worth building. A fine-tuned model and
              rules propose them, a ranker orders them, and Postgres measures whether they help.
              Every speedup on this site is a measurement, unless it says otherwise.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <ButtonLink to="/playground" variant="primary">
                Open the playground
                <ArrowRight className="size-4" aria-hidden="true" />
              </ButtonLink>
              <ExternalButton href={REPO_URL} variant="secondary">
                <Terminal className="size-4" aria-hidden="true" />
                Run it locally
              </ExternalButton>
            </div>
            <p className="mt-6 font-mono text-xs text-ink-3">Models propose. Postgres decides.</p>
          </div>
          <ErrorBoundary>
            <Suspense fallback={<Spinner label="Loading example" />}>
              <HeroExample />
            </Suspense>
          </ErrorBoundary>
        </div>
      </section>

      <section aria-label="Headline results" className="border-b border-line bg-surface">
        <div className="mx-auto max-w-7xl px-4 py-12 sm:px-6">
          <ErrorBoundary>
            <Suspense fallback={<Spinner />}>
              <Headlines />
            </Suspense>
          </ErrorBoundary>
          <p className="mt-8 text-xs text-ink-3">
            Balanced score averages the hit rate on queries an index can speed up and the rate of
            correctly recommending nothing on those it cannot. All figures are from the single
            test-split run in <code className="font-mono">results/phase6</code>.
          </p>
        </div>
      </section>

      <section className="mx-auto max-w-7xl px-4 py-24 sm:px-6">
        <div className="max-w-2xl">
          <Eyebrow>How it works</Eyebrow>
          <h2 className="mt-3 text-3xl font-semibold tracking-tight text-balance text-ink">
            Estimates pick the candidates. Measurements pick the index.
          </h2>
        </div>
        <ol className="mt-12 grid grid-cols-1 gap-4 md:grid-cols-3">
          {STEPS.map((step, i) => (
            <li key={step.title}>
              <Card className="h-full p-6">
                <div className="flex items-center justify-between">
                  <span className="flex size-9 items-center justify-center rounded-lg bg-accent-wash text-accent-text">
                    <step.icon className="size-4.5" aria-hidden="true" />
                  </span>
                  <span className="font-mono text-xs text-ink-3">0{i + 1}</span>
                </div>
                <h3 className="mt-5 font-semibold text-ink">{step.title}</h3>
                <p className="mt-2 text-sm/6 text-ink-2">{step.text}</p>
              </Card>
            </li>
          ))}
        </ol>
        <Link to="/how-it-works" className="mt-6 inline-flex items-center gap-1.5 text-sm font-medium text-accent-text hover:underline">
          Read the full pipeline
          <ArrowRight className="size-4" aria-hidden="true" />
        </Link>
      </section>

      <section className="border-y border-line bg-surface">
        <div className="mx-auto grid max-w-7xl grid-cols-1 gap-12 px-4 py-24 sm:px-6 lg:grid-cols-2">
          <div>
            <span className="flex size-9 items-center justify-center rounded-lg bg-accent-wash text-accent-text">
              <Boxes className="size-4.5" aria-hidden="true" />
            </span>
            <h2 className="mt-5 text-2xl font-semibold tracking-tight text-ink">
              Whole workloads, not single queries
            </h2>
            <p className="mt-3 text-base/7 text-ink-2">
              An index that speeds up a read slows every write to its table and takes disk. The
              optimizer chooses a set of indexes for a weighted mix of reads and writes under a
              storage budget, then replays the whole workload to check the gain is real.
            </p>
            <ButtonLink to="/workloads" className="mt-6">
              Try the workload simulator
              <ArrowRight className="size-4" aria-hidden="true" />
            </ButtonLink>
          </div>
          <div>
            <span className="flex size-9 items-center justify-center rounded-lg bg-accent-wash text-accent-text">
              <GitCompareArrows className="size-4.5" aria-hidden="true" />
            </span>
            <h2 className="mt-5 text-2xl font-semibold tracking-tight text-ink">Built to be checked</h2>
            <div className="mt-3 text-base/7 text-ink-2">
              <p className="mb-3">
                The results page compares the advisor with Dexter, HypoPG cost thresholds and its
                own ablations, with confidence intervals, and shows where it loses.
              </p>
              <ErrorBoundary>
                <Suspense fallback={null}>
                  <Loss />
                </Suspense>
              </ErrorBoundary>
            </div>
            <ButtonLink to="/results" className="mt-6">
              See every result
              <ArrowRight className="size-4" aria-hidden="true" />
            </ButtonLink>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-7xl px-4 py-24 sm:px-6">
        <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-2">
          <div>
            <Eyebrow>Open source</Eyebrow>
            <h2 className="mt-3 text-3xl font-semibold tracking-tight text-ink">Run it on your machine</h2>
            <p className="mt-4 text-base/7 text-ink-2">
              Two Postgres instances in Docker, one Python package. Local mode adds live analysis
              and benchmarks of your own candidates; the public site is read-only by design.
            </p>
          </div>
          <CodeBlock
            sql={false}
            label="terminal"
            code={`git clone ${REPO_URL}.git
cd QueryDatabase
make up      # app and sandbox Postgres in Docker
make load    # TPC-H and fixture schemas
uv run querydatabase analyze --sql query.sql --schema tpch`}
          />
        </div>
      </section>
    </>
  );
}
