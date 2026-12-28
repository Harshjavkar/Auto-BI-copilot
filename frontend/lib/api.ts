import type { components } from "./api-types";

type Schemas = components["schemas"];
export type Dataset = Schemas["DatasetMetadata"];
export type DatasetList = Schemas["DatasetList"];
export type DatasetDetail = Schemas["DatasetDetail"];
export type DatasetProfile = Schemas["DatasetProfile"];
export type DatasetPreview = Schemas["DatasetPreview"];
export type UploadResponse = Schemas["DatasetUploadResponse"];
export type QualityIssue = Schemas["QualityIssue"];

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/** Call the backend. Every failure is thrown as an ApiError with a readable message. */
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API_URL + path, init);
  } catch (cause) {
    if (init?.signal?.aborted) throw cause;
    throw new ApiError(
      0,
      "network_error",
      `No response from the backend at ${API_URL}. Check that it is running, then try again.`,
    );
  }
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => null);
  if (!response.ok || body === null) {
    throw new ApiError(
      response.status,
      body?.error?.code ?? "unknown_error",
      body?.error?.message ?? `The backend returned an unexpected response (${response.status}).`,
    );
  }
  return body as T;
}

export function uploadDataset(file: File): Promise<UploadResponse> {
  const form = new FormData();
  form.append("file", file);
  return api<UploadResponse>("/api/datasets", { method: "POST", body: form });
}
