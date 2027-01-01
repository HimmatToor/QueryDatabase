import { CheckCircle2, CircleSlash, XCircle, type LucideIcon } from "lucide-react";
import type { QueryView } from "../data/types";
import { Badge, type Tone } from "./ui";

type Verdict = QueryView["verdict"];

// Status colour always comes with an icon and a label, never colour alone.
export const VERDICTS: Record<Verdict, { label: string; tone: Tone; icon: LucideIcon; explain: string }> = {
  hit: {
    label: "Correct pick",
    tone: "good",
    icon: CheckCircle2,
    explain: "The advisor's first recommendation was measured as a real speedup.",
  },
  miss: {
    label: "Missed",
    tone: "bad",
    icon: XCircle,
    explain: "A helpful index exists, but the advisor's first recommendation is not one of them.",
  },
  no_index_needed: {
    label: "Correctly no index",
    tone: "good",
    icon: CircleSlash,
    explain: "No candidate index helped this query, and the advisor recommended nothing.",
  },
  false_positive: {
    label: "False positive",
    tone: "bad",
    icon: XCircle,
    explain: "No candidate index helped this query, but the advisor recommended one anyway.",
  },
};

export function VerdictBadge({ verdict }: { verdict: Verdict }) {
  const v = VERDICTS[verdict];
  const Icon = v.icon;
  return (
    <Badge tone={v.tone}>
      <Icon className="size-3" aria-hidden="true" />
      {v.label}
    </Badge>
  );
}
