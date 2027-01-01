import { Menu, Moon, Sun, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { useApi } from "../lib/api";
import { REPO_URL } from "../lib/data";
import { useTheme } from "../lib/theme";
import { cx } from "./ui";

const NAV = [
  { to: "/playground", label: "Playground" },
  { to: "/workloads", label: "Workloads" },
  { to: "/results", label: "Results" },
  { to: "/how-it-works", label: "How it works" },
];

function GitHubMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" className={className}>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className={className}>
      <path
        d="M16 5 27 16 16 27 5 16Z"
        fill="none"
        stroke="var(--accent)"
        strokeWidth="2.5"
        strokeLinejoin="round"
      />
      <circle cx="16" cy="16" r="3.2" fill="var(--accent)" />
    </svg>
  );
}

function ApiStatus() {
  const api = useApi();
  const online = api.status === "online";
  const label =
    api.status === "checking" ? "Checking API" : online ? `Live API · ${api.health.mode}` : "Precomputed";
  const title = online
    ? "Connected to a QueryDatabase API. Live features are enabled where it allows them."
    : "No API is connected. Everything shown comes from precomputed, measured results.";
  return (
    <span
      title={title}
      className="hidden items-center gap-2 rounded-full border border-line px-2.5 py-1 font-mono text-[0.6875rem] text-ink-2 md:inline-flex"
    >
      <span
        aria-hidden="true"
        className={cx(
          "size-1.5 rounded-full",
          online ? "bg-good shadow-[0_0_8px_var(--good)]" : "bg-ink-3",
          api.status === "checking" && "animate-pulse",
        )}
      />
      <span className="sr-only">API status: </span>
      {label}
    </span>
  );
}

function ThemeToggle() {
  const [theme, toggle] = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={`Switch to ${next} theme`}
      className="rounded-lg p-2 text-ink-2 transition hover:bg-surface-2 hover:text-ink"
    >
      {theme === "dark" ? <Sun className="size-4" /> : <Moon className="size-4" />}
    </button>
  );
}

function Header() {
  const [open, setOpen] = useState(false);
  const location = useLocation();
  useEffect(() => {
    setOpen(false);
  }, [location.pathname]);

  const link = ({ isActive }: { isActive: boolean }) =>
    cx(
      "rounded-lg px-3 py-2 text-sm transition",
      isActive ? "text-ink bg-surface-2" : "text-ink-2 hover:text-ink",
    );

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-[color-mix(in_srgb,var(--bg)_82%,transparent)] backdrop-blur-xl">
      <div className="mx-auto flex h-16 max-w-7xl items-center gap-4 px-4 sm:px-6">
        <Link to="/" className="flex items-center gap-2.5 rounded-md" aria-label="QueryDatabase home">
          <Logo className="size-7" />
          <span className="text-[0.9375rem] font-semibold tracking-tight text-ink">QueryDatabase</span>
        </Link>
        <nav aria-label="Main" className="ml-4 hidden items-center gap-1 md:flex">
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} className={link}>
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-1.5">
          <ApiStatus />
          <ThemeToggle />
          <a
            href={REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="hidden items-center gap-2 rounded-lg border border-line-strong px-3 py-1.5 text-sm text-ink transition hover:bg-surface-2 sm:inline-flex"
          >
            <GitHubMark className="size-4" />
            GitHub
          </a>
          <button
            type="button"
            className="rounded-lg p-2 text-ink-2 hover:bg-surface-2 hover:text-ink md:hidden"
            aria-expanded={open}
            aria-controls="mobile-nav"
            aria-label={open ? "Close menu" : "Open menu"}
            onClick={() => setOpen((v) => !v)}
          >
            {open ? <X className="size-5" /> : <Menu className="size-5" />}
          </button>
        </div>
      </div>
      {open && (
        <nav id="mobile-nav" aria-label="Main" className="border-t border-line px-4 py-3 md:hidden">
          <ul className="flex flex-col gap-1">
            {NAV.map((item) => (
              <li key={item.to}>
                <NavLink to={item.to} className={({ isActive }) => cx(link({ isActive }), "block")}>
                  {item.label}
                </NavLink>
              </li>
            ))}
            <li>
              <a href={REPO_URL} target="_blank" rel="noreferrer" className="block px-3 py-2 text-sm text-ink-2">
                GitHub
              </a>
            </li>
          </ul>
        </nav>
      )}
    </header>
  );
}

function Footer() {
  return (
    <footer className="mt-24 border-t border-line">
      <div className="mx-auto grid max-w-7xl grid-cols-1 gap-10 px-4 py-12 sm:px-6 md:grid-cols-[1.4fr_1fr_1fr]">
        <div>
          <div className="flex items-center gap-2.5">
            <Logo className="size-6" />
            <span className="font-semibold text-ink">QueryDatabase</span>
          </div>
          <p className="mt-3 max-w-sm text-sm/6 text-ink-2">
            PostgreSQL index advice where models propose and Postgres decides. Open source under the
            MIT licence.
          </p>
        </div>
        <div>
          <h2 className="text-sm font-medium text-ink">Explore</h2>
          <ul className="mt-3 space-y-2 text-sm text-ink-2">
            {NAV.map((item) => (
              <li key={item.to}>
                <Link to={item.to} className="hover:text-ink">
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h2 className="text-sm font-medium text-ink">Project</h2>
          <ul className="mt-3 space-y-2 text-sm text-ink-2">
            <li>
              <a href={REPO_URL} target="_blank" rel="noreferrer" className="hover:text-ink">
                Source on GitHub
              </a>
            </li>
            <li>
              <a href={`${REPO_URL}/blob/main/results/phase6/final_report.md`} target="_blank" rel="noreferrer" className="hover:text-ink">
                Final evaluation report
              </a>
            </li>
            <li>
              <a href={`${REPO_URL}/blob/main/docs/decisions.md`} target="_blank" rel="noreferrer" className="hover:text-ink">
                Design decisions
              </a>
            </li>
          </ul>
        </div>
      </div>
      <div className="border-t border-line">
        <p className="mx-auto max-w-7xl px-4 py-5 text-xs/5 text-ink-3 sm:px-6">
          Stack Exchange data from the dba.stackexchange.com dump (April 2024), CC BY-SA 4.0. Join
          Order Benchmark queries by Leis et al. (VLDB 2015); no IMDB data is published here.
        </p>
      </div>
    </footer>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const location = useLocation();
  useEffect(() => {
    // Braces matter: newer browsers return a Promise from scrollTo, which React would
    // take for a cleanup function.
    window.scrollTo(0, 0);
  }, [location.pathname]);
  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#main"
        // Hash routing owns the URL fragment, so move focus instead of navigating.
        onClick={(event) => {
          event.preventDefault();
          document.getElementById("main")?.focus();
        }}
        className="sr-only z-50 rounded-lg bg-accent px-4 py-2 text-accent-ink focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Skip to content
      </a>
      <Header />
      <main id="main" tabIndex={-1} className="flex-1 focus:outline-none">
        {children}
      </main>
      <Footer />
    </div>
  );
}
