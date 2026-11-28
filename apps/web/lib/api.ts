import type {
  ApiErrorBody,
  ConfigResponse,
  JobResponse,
  ShareResponse,
  TripBrief,
} from "./types";

export class ApiError extends Error {
  status: number;
  nextAction?: string | null;

  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.name = "ApiError";
    this.status = status;
    this.nextAction = body.next_action;
  }
}

async function parseError(response: Response): Promise<ApiErrorBody> {
  try {
    return (await response.json()) as ApiErrorBody;
  } catch {
    return { error: "http_error", message: `HTTP ${response.status}` };
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new ApiError(response.status, await parseError(response));
  }
  return (await response.json()) as T;
}

export const getConfig = () => request<ConfigResponse>("/api/config");

export const getJob = (jobId: string) =>
  request<JobResponse>(`/api/trips/${jobId}`);

export const startResearch = (brief: TripBrief, source: "replay" | "live") =>
  request<{ job_id: string; status: "queued" }>(
    `/api/trips/research?source=${source}`,
    {
      method: "POST",
      body: JSON.stringify(brief),
    },
  );

export const streamUrl = (jobId: string) => `/api/trips/${jobId}/stream`;

export function apiBaseUrl(): string {
  return process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
}

export async function getShare(shareId: string): Promise<ShareResponse> {
  const response = await fetch(`${apiBaseUrl()}/api/share/${shareId}`, {
    cache: "no-store",
  });
  if (!response.ok) {
    throw new ApiError(response.status, await parseError(response));
  }
  return (await response.json()) as ShareResponse;
}
