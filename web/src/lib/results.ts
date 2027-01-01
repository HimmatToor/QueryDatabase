// Typed view of results.json's `data`, which the export copies from results/phase6
// (test_report.json, *_workloads.json, latency.json). Field names match those files.

import type { Results } from "../data/types";

export interface Metric {
  value: number | null;
  ci95: [number | null, number | null];
}

export interface Summary {
  queries: number;
  improvable: number;
  unknown_picks: number;
  hit_at_1: Metric;
  hit_at_3: Metric;
  regret: Metric;
  speedup_shortfall: Metric;
  false_positive_rate: Metric;
  balanced_score: Metric;
}

export interface MethodSummary {
  all: Summary;
  by_dataset: Record<string, Summary>;
  by_schema: Record<string, Summary>;
}

export type Comparison = Record<keyof Omit<Summary, "queries" | "improvable" | "unknown_picks">, Metric>;

export interface WorkloadMethod {
  instances: number;
  measured_net_ms_total: number;
  verified_gain: number;
  verified_loss: number;
  empty_set: number;
}

export interface WorkloadSummary {
  schemas: string[];
  methods: Record<string, WorkloadMethod>;
  greedy_vs_exact: {
    instances: number;
    same_set: number;
    exact_all_optimal: boolean;
    rows: { same_set: boolean; set_objective_greedy_minus_exact: number }[];
  };
  prediction: { sets: number; median_measured_over_predicted: number };
}

export interface ResultsData {
  split: string;
  queries: number;
  budget: number;
  methods: Record<string, MethodSummary>;
  comparisons: Record<string, Comparison>;
  comparisons_by_dataset: Record<string, Record<string, Comparison>>;
  generators: Record<string, { valid_output_rate: number; predictions: number }>;
  validation_advisor: Summary;
  workloads: Record<string, WorkloadSummary>;
  latency: {
    queries: number;
    seconds: Record<string, { p50: number; p95: number }>;
    peak_rss_mb: number;
  };
  calibration: { train: { exponent: number; pairs: number } };
}

export const resultsData = (r: Results) => r.data as unknown as ResultsData;

export const METHOD_LABELS: Record<string, string> = {
  advisor: "QueryDatabase advisor",
  ranker: "Ranker only (no LLM)",
  generator_finetuned_q4: "Fine-tuned LLM only (no ranker)",
  gated_strict_base_q4: "Advisor with the untuned LLM",
  hypopg_cost_tuned: "HypoPG cost, tuned threshold",
  hypopg_cost: "HypoPG cost, default",
  dexter: "Dexter",
  rules_only: "Rules, first candidate",
  random_measured: "Random candidate",
  no_index: "Never recommend",
};

export const DATASET_LABELS: Record<string, string> = {
  all: "All test queries",
  synthetic: "Synthetic (held-out schemas)",
  stackexchange: "Stack Exchange",
  job: "Join Order Benchmark",
};

export const WORKLOAD_METHOD_LABELS: Record<string, string> = {
  greedy: "Greedy, write-aware",
  exact: "Exact (CP-SAT), write-aware",
  first_picks: "Each query's first pick",
  greedy_ignoring_writes: "Greedy, ignoring writes",
};
