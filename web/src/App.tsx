import { lazy, Suspense, useEffect, useState } from "react";
import { HashRouter, Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { ButtonLink, ErrorBoundary, PageHeader, Spinner } from "./components/ui";
import { ApiContext, checkHealth, type ApiState } from "./lib/api";
import { Home } from "./pages/Home";

// Heavier pages load on demand; the landing page ships in the first bundle.
const Playground = lazy(() => import("./pages/Playground"));
const Workloads = lazy(() => import("./pages/Workloads"));
const Results = lazy(() => import("./pages/Results"));
const HowItWorks = lazy(() => import("./pages/HowItWorks"));

function NotFound() {
  return (
    <div className="mx-auto max-w-7xl px-4 py-24 sm:px-6">
      <PageHeader eyebrow="404" title="This page does not exist.">
        <p>The link may be out of date.</p>
      </PageHeader>
      <ButtonLink to="/" variant="primary">
        Back to the home page
      </ButtonLink>
    </div>
  );
}

const TITLES: Record<string, string> = {
  "/": "QueryDatabase: PostgreSQL index advice, measured",
  "/playground": "Playground · QueryDatabase",
  "/workloads": "Workload simulator · QueryDatabase",
  "/results": "Results · QueryDatabase",
  "/how-it-works": "How it works · QueryDatabase",
};

function Page({ path, children }: { path: string; children: React.ReactNode }) {
  useEffect(() => {
    document.title = TITLES[path] ?? "QueryDatabase";
  }, [path]);
  return (
    <ErrorBoundary>
      <Suspense fallback={<div className="mx-auto max-w-7xl px-4 sm:px-6"><Spinner /></div>}>{children}</Suspense>
    </ErrorBoundary>
  );
}

export function App() {
  const [api, setApi] = useState<ApiState>({ status: "checking" });
  useEffect(() => {
    void checkHealth().then(setApi);
  }, []);

  return (
    <ApiContext value={api}>
      <HashRouter>
        <Layout>
          <Routes>
            <Route path="/" element={<Page path="/"><Home /></Page>} />
            <Route path="/playground" element={<Page path="/playground"><Playground /></Page>} />
            <Route path="/workloads" element={<Page path="/workloads"><Workloads /></Page>} />
            <Route path="/results" element={<Page path="/results"><Results /></Page>} />
            <Route path="/how-it-works" element={<Page path="/how-it-works"><HowItWorks /></Page>} />
            <Route path="*" element={<Page path="*"><NotFound /></Page>} />
          </Routes>
        </Layout>
      </HashRouter>
    </ApiContext>
  );
}
