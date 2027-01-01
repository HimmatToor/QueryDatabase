import type { IndexCandidate } from "../data/types";

/** Compact display form, e.g. `orders (customer_id, status) INCLUDE (total)`. */
export function indexLabel(index: IndexCandidate): string {
  const include = index.include?.length ? ` INCLUDE (${index.include.join(", ")})` : "";
  return `${index.table} (${index.columns.join(", ")})${include}`;
}

export const ORIGIN_LABELS = { rule: "Rule", random: "Random", llm: "LLM" } as const;
