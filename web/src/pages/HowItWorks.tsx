import {
  ArrowDown,
  ArrowRight,
  Boxes,
  Database,
  FileSearch,
  FlaskConical,
  Gauge,
  Layers,
  ShieldCheck,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { Card, cx, EstimateTag, Eyebrow, MeasuredTag, PageHeader, SectionTitle } from "../components/ui";

type Stage = { icon: LucideIcon; title: string; kind: "input" | "estimate" | "measure"; text: string };

const STAGES: Stage[] = [
  { icon: FileSearch, title: "Analyze", kind: "input", text: "Parse the SQL, run EXPLAIN ANALYZE, flag slow plan nodes." },
  { icon: Sparkles, title: "Propose", kind: "input", text: "Rules, random variations and a fine-tuned LLM suggest indexes." },
  { icon: Layers, title: "Estimate & rank", kind: "estimate", text: "HypoPG costs each candidate; LightGBM ranks; LLM and ranker must agree." },
  { icon: FlaskConical, title: "Measure", kind: "measure", text: "Build the picks in a sandbox and time them against repeated baselines." },
  { icon: Boxes, title: "Optimize", kind: "measure", text: "Choose an index set for a read/write workload under a storage budget, then replay it." },
];

function Pipeline() {
  return (
    <figure aria-label="The QueryDatabase pipeline">
      <ol className="grid gap-3 lg:grid-cols-5 lg:gap-0">
        {STAGES.map((s, i) => (
          <li key={s.title} className="relative flex flex-col lg:flex-row lg:items-stretch">
            <Card
              className={cx(
                "flex-1 p-4",
                s.kind === "measure" && "border-[color-mix(in_srgb,var(--accent)_35%,transparent)]",
              )}
            >
              <div className="flex items-center justify-between">
                <span
                  className={cx(
                    "flex size-8 items-center justify-center rounded-lg",
                    s.kind === "measure" ? "bg-accent-wash text-accent-text" : "bg-surface-3 text-ink-2",
                  )}
                >
                  <s.icon className="size-4" aria-hidden="true" />
                </span>
                {s.kind === "estimate" ? <EstimateTag /> : s.kind === "measure" ? <MeasuredTag /> : null}
              </div>
              <p className="mt-3 text-sm font-semibold text-ink">
                <span className="mr-1.5 font-mono text-xs text-ink-3">0{i + 1}</span>
                {s.title}
              </p>
              <p className="mt-1 text-xs/5 text-ink-2">{s.text}</p>
            </Card>
            {i < STAGES.length - 1 && (
              <span className="flex justify-center py-1 text-ink-3 lg:w-6 lg:items-center lg:py-0" aria-hidden="true">
                <ArrowDown className="size-4 lg:hidden" />
                <ArrowRight className="hidden size-4 lg:block" />
              </span>
            )}
          </li>
        ))}
      </ol>
      <figcaption className="mt-4 text-xs text-ink-3">
        Estimates narrow the search; only measurements decide. The public site serves stored
        results of the same pipeline.
      </figcaption>
    </figure>
  );
}

const DETAILS: { title: string; body: string[] }[] = [
  {
    title: "Analyze",
    body: [
      "The analyzer parses the query with sqlglot, reads which columns are filtered, joined, grouped and sorted, and runs EXPLAIN (ANALYZE, BUFFERS) as a read-only role with a statement timeout.",
      "Detectors flag plan nodes that dominate the run time: sequential scans that discard most rows, filters after scans, sorts that spill to disk, nested loops that blow up and badly misestimated row counts.",
    ],
  },
  {
    title: "Propose",
    body: [
      "Rules turn the column usage into B-tree candidates: single-column, composite and covering (INCLUDE) indexes. Seeded random variations keep the labels from inheriting the rules' blind spots.",
      "Qwen2.5-Coder-1.5B-Instruct, fine-tuned with QLoRA on measured labels and served as a 4-bit GGUF on CPU, reads the query, the plan and column statistics and answers in constrained JSON. It never writes SQL: DDL is rendered only from a validated candidate, with identifiers quoted by psycopg.",
    ],
  },
  {
    title: "Estimate and rank",
    body: [
      "HypoPG creates each candidate as a hypothetical index and asks the planner for a new cost. It is fast and often wrong about time, so it only ranks candidates; it never reports a speedup.",
      "A LightGBM LambdaMART ranker scores candidates from structured features such as the cost ratio, selectivity and column roles. The advisor recommends only when the ranker clears its threshold and the LLM proposes an index; the LLM's picks go first. Requiring agreement cuts false positives because the two make different mistakes.",
    ],
  },
  {
    title: "Measure",
    body: [
      "The sandbox is a separate Postgres 18 instance with a fixed configuration. Each candidate is built in a transaction that is always rolled back, and timed in passes B, C, B: two warm-up runs and seven measured runs per pass, with the baselines on both sides pooled.",
      "If the two baselines drift apart the measurement is retried, then marked unstable. Intervals combine a bootstrap over runs with a pass-level noise model fitted from A/A tests, where a decoy index the query cannot use must come out as no change.",
      "An index counts as helpful at 1.2× or more, with its interval above 1 and at least 5 ms saved.",
    ],
  },
  {
    title: "Optimize a workload",
    body: [
      "Read costs come from HypoPG set costs calibrated to measured times; write costs come from timing insert, update and delete batches with and without each index. A write-aware greedy search and an exact CP-SAT model choose sets under a storage budget.",
      "Every chosen set is then replayed over the whole workload, B, S1, B, S2, B, and counted as a gain or loss only when the interval on its net saving excludes zero.",
    ],
  },
];

export default function HowItWorks() {
  return (
    <div className="mx-auto max-w-7xl px-4 py-14 sm:px-6">
      <PageHeader eyebrow="How it works" title="Models propose. Postgres decides.">
        <p>
          Index advisors usually trust the planner&apos;s cost estimates. QueryDatabase uses them
          only to choose what to test, then builds the indexes and times the query. A number
          labelled <EstimateTag /> is a planner estimate; one labelled <MeasuredTag /> came
          from Postgres.
        </p>
      </PageHeader>

      <Pipeline />

      <div className="mt-20 grid gap-12 lg:grid-cols-[14rem_minmax(0,1fr)]">
        <nav aria-label="On this page" className="hidden lg:block">
          <ul className="sticky top-24 space-y-2 text-sm">
            {DETAILS.map((d) => (
              <li key={d.title}>
                <a
                  href={`#/how-it-works`}
                  onClick={(e) => {
                    e.preventDefault();
                    document.getElementById(d.title)?.scrollIntoView({ behavior: "smooth" });
                  }}
                  className="text-ink-2 hover:text-ink"
                >
                  {d.title}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <div className="max-w-3xl space-y-14">
          {DETAILS.map((d) => (
            <section key={d.title} id={d.title} aria-labelledby={`${d.title}-h`} className="scroll-mt-24">
              <h2 id={`${d.title}-h`} className="text-xl font-semibold tracking-tight text-ink">
                {d.title}
              </h2>
              <div className="mt-4 space-y-4 text-base/7 text-ink-2">
                {d.body.map((p) => (
                  <p key={p.slice(0, 24)}>{p}</p>
                ))}
              </div>
            </section>
          ))}

          <section aria-labelledby="safety-h">
            <Eyebrow>Safety</Eyebrow>
            <h2 id="safety-h" className="mt-3 text-xl font-semibold tracking-tight text-ink">
              Nothing a model or a visitor writes is executed
            </h2>
            <ul className="mt-5 grid gap-3 sm:grid-cols-2">
              {[
                { icon: ShieldCheck, text: "The public API accepts database and query IDs, never SQL text." },
                { icon: Database, text: "The sandbox and app databases are separate instances; queries run as a read-only role." },
                { icon: Gauge, text: "Statement timeouts, rate limits and one benchmark at a time, enforced by an advisory lock." },
                { icon: Layers, text: "DDL is rendered from a validated index contract; unknown columns are rejected." },
              ].map((item) => (
                <li key={item.text}>
                  <Card className="flex h-full gap-3 p-4">
                    <item.icon className="mt-0.5 size-4 shrink-0 text-accent-text" aria-hidden="true" />
                    <p className="text-sm/6 text-ink-2">{item.text}</p>
                  </Card>
                </li>
              ))}
            </ul>
          </section>

          <SectionTitle title="Stack">
            Python 3.12, FastAPI, psycopg 3, sqlglot, LightGBM, OR-Tools CP-SAT and llama.cpp on
            PostgreSQL 18 with HypoPG. This site is React and TypeScript, served as static files
            with precomputed results.
          </SectionTitle>
        </div>
      </div>
    </div>
  );
}
