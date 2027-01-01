import { Component, type ComponentProps, type ErrorInfo, type ReactNode } from "react";
import { Link } from "react-router";

const cx = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(" ");
export { cx };

type ButtonVariant = "primary" | "secondary" | "ghost";

const buttonStyles: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-accent-ink hover:brightness-110 shadow-[0_0_0_1px_var(--accent),0_8px_24px_-8px_color-mix(in_srgb,var(--accent)_50%,transparent)]",
  secondary: "bg-surface-2 text-ink border border-line-strong hover:bg-surface-3",
  ghost: "text-ink-2 hover:text-ink hover:bg-surface-2",
};

const buttonBase =
  "inline-flex items-center justify-center gap-2 rounded-lg px-4 h-10 text-sm font-medium transition-[background,filter,color] disabled:opacity-50 disabled:pointer-events-none whitespace-nowrap";

export function Button({
  variant = "secondary",
  className,
  ...props
}: ComponentProps<"button"> & { variant?: ButtonVariant }) {
  return <button className={cx(buttonBase, buttonStyles[variant], className)} {...props} />;
}

export function ButtonLink({
  variant = "secondary",
  className,
  ...props
}: ComponentProps<typeof Link> & { variant?: ButtonVariant }) {
  return <Link className={cx(buttonBase, buttonStyles[variant], className)} {...props} />;
}

export function ExternalButton({
  variant = "secondary",
  className,
  ...props
}: ComponentProps<"a"> & { variant?: ButtonVariant }) {
  return (
    <a
      className={cx(buttonBase, buttonStyles[variant], className)}
      target="_blank"
      rel="noreferrer"
      {...props}
    />
  );
}

export function Card({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      className={cx("rounded-xl border border-line bg-surface shadow-card", className)}
      {...props}
    />
  );
}

export function Eyebrow({ children }: { children: ReactNode }) {
  return (
    <p className="font-mono text-xs font-medium tracking-[0.14em] text-accent-text uppercase">
      {children}
    </p>
  );
}

export function PageHeader({
  eyebrow,
  title,
  children,
}: {
  eyebrow: string;
  title: string;
  children?: ReactNode;
}) {
  return (
    <header className="mb-10 max-w-3xl">
      <Eyebrow>{eyebrow}</Eyebrow>
      <h1 className="mt-3 text-3xl font-semibold tracking-tight text-balance text-ink sm:text-4xl">
        {title}
      </h1>
      {children && <div className="mt-4 text-base/7 text-pretty text-ink-2">{children}</div>}
    </header>
  );
}

export function SectionTitle({
  title,
  id,
  children,
}: {
  title: string;
  id?: string;
  children?: ReactNode;
}) {
  return (
    <div className="mb-5">
      <h2 id={id} className="text-lg font-semibold tracking-tight text-ink">
        {title}
      </h2>
      {children && <p className="mt-1 max-w-3xl text-sm/6 text-ink-2">{children}</p>}
    </div>
  );
}

export type Tone = "neutral" | "good" | "bad" | "warn" | "accent";

const toneStyles: Record<Tone, string> = {
  neutral: "bg-surface-2 text-ink-2 border-line",
  good: "bg-good-wash text-good border-[color-mix(in_srgb,var(--good)_30%,transparent)]",
  bad: "bg-bad-wash text-bad border-[color-mix(in_srgb,var(--bad)_30%,transparent)]",
  warn: "bg-warn-wash text-warn border-[color-mix(in_srgb,var(--warn)_30%,transparent)]",
  accent:
    "bg-accent-wash text-accent-text border-[color-mix(in_srgb,var(--accent)_30%,transparent)]",
};

export function Badge({
  tone = "neutral",
  className,
  children,
}: {
  tone?: Tone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs font-medium whitespace-nowrap",
        toneStyles[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Stat({
  label,
  value,
  detail,
  className,
}: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("flex flex-col gap-1", className)}>
      <dt className="text-sm text-ink-2">{label}</dt>
      <dd className="text-2xl font-semibold tracking-tight text-ink tabular">{value}</dd>
      {detail && <dd className="text-xs/5 text-ink-3">{detail}</dd>}
    </div>
  );
}

/** Label for a number that is an estimate, never a measurement (CLAUDE.md). */
export function EstimateTag({ children = "Estimate" }: { children?: ReactNode }) {
  return (
    <span className="rounded border border-dashed border-line-strong px-1 text-[0.6875rem] font-medium tracking-wide text-ink-3 uppercase">
      {children}
    </span>
  );
}

export function MeasuredTag({ children = "Measured" }: { children?: ReactNode }) {
  return (
    <span className="rounded border border-[color-mix(in_srgb,var(--accent)_40%,transparent)] px-1 text-[0.6875rem] font-medium tracking-wide text-accent-text uppercase">
      {children}
    </span>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-3 py-16 text-sm text-ink-3">
      <span className="size-4 animate-spin rounded-full border-2 border-line-strong border-t-accent" />
      {label}…
    </div>
  );
}

export class ErrorBoundary extends Component<
  { children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(error, info.componentStack);
  }
  render() {
    if (this.state.error) {
      return (
        <Card className="my-10 p-6" role="alert">
          <p className="font-medium text-ink">This section could not load.</p>
          <p className="mt-1 text-sm text-ink-2">{this.state.error.message}</p>
        </Card>
      );
    }
    return this.props.children;
  }
}
