// Static data: the JSON `querydatabase export web` writes to public/data. It is the
// whole demo, so the site works with no API at all. Each file is fetched once.

import type { DatabaseView, QuerySet, Results, WorkloadView } from "../data/types";

const cache = new Map<string, Promise<unknown>>();

export function load<T>(path: string): Promise<T> {
  let found = cache.get(path);
  if (!found) {
    found = fetch(`${import.meta.env.BASE_URL}data/${path}`).then((response) => {
      if (!response.ok) throw new Error(`could not load ${path} (${response.status})`);
      return response.json();
    });
    found.catch(() => cache.delete(path)); // allow a retry after a failure
    cache.set(path, found);
  }
  return found as Promise<T>;
}

export const databases = () => load<DatabaseView[]>("databases.json");
export const querySet = (id: string) => load<QuerySet>(`queries/${id}.json`);
export const workload = (id: string) => load<WorkloadView>(`workloads/${id}.json`);
export const results = () => load<Results>("results.json");

export const REPO_URL = "https://github.com/HimmatToor/QueryDatabase";
