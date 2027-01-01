// Optional live API. The site calls it only when VITE_API_URL is set and /health answers;
// otherwise every page runs on the precomputed JSON and says so.

import { createContext, useContext } from "react";
import type {
  AnalyzeResponse,
  Health,
  JobCreated,
  JobView,
  OptimizeResponse,
  RecommendResponse,
} from "../data/types";

export const API_URL: string | undefined = import.meta.env.VITE_API_URL || undefined;
const HEALTH_TIMEOUT_MS = 2500;

export type ApiState =
  | { status: "checking" }
  | { status: "offline" }
  | { status: "online"; health: Health };

export const ApiContext = createContext<ApiState>({ status: "offline" });
export const useApi = () => useContext(ApiContext);

export async function checkHealth(): Promise<ApiState> {
  if (!API_URL) return { status: "offline" };
  try {
    const response = await fetch(`${API_URL}/health`, {
      signal: AbortSignal.timeout(HEALTH_TIMEOUT_MS),
    });
    if (!response.ok) return { status: "offline" };
    return { status: "online", health: (await response.json()) as Health };
  } catch {
    return { status: "offline" };
  }
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(typeof detail.detail === "string" ? detail.detail : `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export interface QueryRef {
  database_id: string;
  query_id: string;
}

export const api = {
  analyze: (ref: QueryRef) => post<AnalyzeResponse>("/analyze", ref),
  recommend: (ref: QueryRef) => post<RecommendResponse>("/recommend", ref),
  benchmark: (ref: QueryRef, candidate: unknown) =>
    post<JobCreated>("/benchmarks", { ...ref, candidate }),
  job: async (id: number): Promise<JobView> => {
    const response = await fetch(`${API_URL}/jobs/${id}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return (await response.json()) as JobView;
  },
  optimize: (body: {
    database_id: string;
    items: { query_id: string; kind: "read" | "write"; weight: number }[];
    storage_budget_bytes: number | null;
  }) => post<OptimizeResponse>("/workloads/optimize", body),
};
