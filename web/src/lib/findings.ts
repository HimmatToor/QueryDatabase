import type { PlanFinding } from "../data/types";

const FINDING_LABELS: Record<PlanFinding["kind"], string> = {
  seq_scan: "Sequential scan",
  row_misestimate: "Row misestimate",
  disk_sort: "Sort spilled to disk",
  nested_loop_blowup: "Nested loop blow-up",
  filter_after_scan: "Filter after scan",
};

export const findingLabel = (kind: PlanFinding["kind"]) => FINDING_LABELS[kind];
