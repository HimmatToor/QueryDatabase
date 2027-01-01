import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { cx } from "./ui";

const KEYWORDS = new Set(
  `select from where and or not in is null like ilike between join inner left right full outer
  on group by order having limit offset as distinct exists case when then else end union all
  create index include asc desc with count sum avg min max insert into values update set delete
  returning cross lateral nulls first last any true false`
    .split(/\s+/)
    .filter(Boolean),
);

type Token = { text: string; kind: "keyword" | "string" | "number" | "plain" };

// Tokens are rendered as React text, never as HTML, so query text cannot inject markup.
export function tokenize(sql: string): Token[] {
  const out: Token[] = [];
  const pattern = /('(?:[^']|'')*')|("(?:[^"])*")|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)|(\s+|.)/g;
  for (const match of sql.matchAll(pattern)) {
    const [text, str, quoted, num, word] = match;
    if (str) out.push({ text, kind: "string" });
    else if (quoted) out.push({ text, kind: "plain" });
    else if (num) out.push({ text, kind: "number" });
    else if (word && KEYWORDS.has(word.toLowerCase())) out.push({ text, kind: "keyword" });
    else out.push({ text, kind: "plain" });
  }
  return out;
}

/** Break long single-line SQL before its main clauses, for display only. */
export function layoutSql(sql: string): string {
  if (sql.includes("\n")) return sql;
  return sql.replace(
    /\s+(FROM|WHERE|JOIN|INNER JOIN|LEFT JOIN|GROUP BY|ORDER BY|HAVING|LIMIT|AND)\s+/g,
    (_, clause: string) => (clause === "AND" ? "\n  AND " : `\n${clause} `),
  );
}

const tokenClass: Record<Token["kind"], string> = {
  keyword: "text-[var(--code-keyword)] font-medium",
  string: "text-[var(--code-string)]",
  number: "text-[var(--code-number)]",
  plain: "",
};

export function Sql({ sql, className }: { sql: string; className?: string }) {
  return (
    <code className={cx("font-mono text-[0.8125rem]/6 whitespace-pre-wrap break-words", className)}>
      {tokenize(sql).map((t, i) =>
        t.kind === "plain" ? (
          t.text
        ) : (
          <span key={i} className={tokenClass[t.kind]}>
            {t.text}
          </span>
        ),
      )}
    </code>
  );
}

export function CodeBlock({
  code,
  label,
  sql = true,
  className,
}: {
  code: string;
  label?: string;
  sql?: boolean;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard may be blocked; the text stays selectable
    }
  };
  return (
    <div className={cx("group relative rounded-lg border border-line bg-surface-2", className)}>
      {label && (
        <div className="flex items-center justify-between border-b border-line px-3 py-1.5">
          <span className="font-mono text-xs text-ink-3">{label}</span>
        </div>
      )}
      <pre tabIndex={0} aria-label={label ?? "Code"} className="overflow-x-auto p-3 pr-10">
        {sql ? (
          <Sql sql={code} />
        ) : (
          <code className="font-mono text-[0.8125rem]/6 text-ink">{code}</code>
        )}
      </pre>
      <button
        type="button"
        onClick={copy}
        aria-label={copied ? "Copied" : "Copy to clipboard"}
        className="absolute top-1.5 right-1.5 rounded-md p-1.5 text-ink-3 opacity-70 transition hover:bg-surface-3 hover:text-ink focus-visible:opacity-100 group-hover:opacity-100"
      >
        {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      </button>
    </div>
  );
}
