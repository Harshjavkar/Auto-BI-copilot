import { API_URL, ApiError, api } from "./api";
import type { components } from "./api-types";
import type { ChartSpec, QueryResult } from "./chat";

type Schemas = components["schemas"];
type Shown = { chart_spec: ChartSpec | null };
export type Insight = Omit<Schemas["Insight"], "chart_spec" | "data"> &
  Shown & { data: Pick<QueryResult, "columns" | "rows"> };
export type InsightReport = Omit<Schemas["InsightReport"], "insights"> & { insights: Insight[] };
export type ReportItem = Omit<Schemas["ReportItemOut"], "chart_spec" | "columns" | "rows"> &
  Shown &
  Pick<QueryResult, "columns" | "rows">;
export type Report = Omit<Schemas["ReportOut"], "items"> & { items: ReportItem[] };
export type Pin = Schemas["PinRequest"];

/** Call an endpoint that takes a JSON body. */
export function send<T>(method: "POST" | "PATCH", path: string, body: unknown): Promise<T> {
  return api<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Fetch a file and hand it to the browser as a download. */
export async function download(path: string, name: string): Promise<void> {
  let response: Response;
  try {
    response = await fetch(API_URL + path);
  } catch {
    throw new ApiError(0, "network_error", "No response from the backend. Check that it is running.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      body?.error?.code ?? "unknown_error",
      body?.error?.message ?? "The backend returned an unexpected response.",
    );
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
