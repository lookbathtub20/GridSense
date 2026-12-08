import type {
  AnomalyDetailOut,
  AnomalyListOut,
  AnswerOut,
  ApiErrorEnvelope,
  BriefingOut,
  BronzeUploadOut,
  ComplaintIn,
  DecisionIn,
  DocListOut,
  DriftReportOut,
  FeedbackIn,
  FeedbackOut,
  ForecastAccuracyOut,
  ForecastOut,
  ForecastSummaryOut,
  ModelListOut,
  PipelineStatusOut,
  QuestionIn,
  RunDetailOut,
  RunListOut,
  RunOut,
  TokenOut,
  UserOut,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") ?? "";
const TOKEN_STORAGE_KEY = "gridsense_jwt";

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;

  constructor(status: number, code: string, message: string, requestId: string) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

let onUnauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null) {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

function makeRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  options: { skipAuth?: boolean; isFormData?: boolean } = {},
): Promise<T> {
  const clientReqId = makeRequestId();
  const headers = new Headers(init.headers ?? {});
  headers.set("X-Request-ID", clientReqId);

  if (!options.isFormData && init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (!options.skipAuth) {
    const token = getStoredToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
    });
  } catch (err) {
    throw new ApiClientError(
      0,
      "NETWORK_ERROR",
      err instanceof Error ? err.message : "Network request failed",
      clientReqId,
    );
  }

  const respReqId = response.headers.get("X-Request-ID") ?? clientReqId;

  if (!response.ok) {
    let code = `HTTP_${response.status}`;
    let message = response.statusText || "Request failed";
    let bodyReqId = respReqId;

    try {
      const errBody = (await response.json()) as Partial<ApiErrorEnvelope> & { detail?: string };
      if (errBody.code) code = errBody.code;
      if (errBody.message) message = errBody.message;
      else if (errBody.detail) message = errBody.detail;
      if (errBody.request_id) bodyReqId = errBody.request_id;
    } catch {
      // keep fallback error details
    }

    if (response.status === 401 && !options.skipAuth && onUnauthorizedHandler) {
      onUnauthorizedHandler();
    }
    throw new ApiClientError(response.status, code, message, bodyReqId);
  }

  return (await response.json()) as T;
}

export const apiClient = {
  // Auth
  login: (username: string, password: string) =>
    request<TokenOut>(
      "/api/v1/auth/login",
      { method: "POST", body: JSON.stringify({ username, password }) },
      { skipAuth: true },
    ),
  me: () => request<UserOut>("/api/v1/auth/me"),

  // Platform & MLOps
  getPipelineStatus: () => request<PipelineStatusOut>("/api/v1/platform/pipeline-status"),
  getDriftReport: () => request<DriftReportOut>("/api/v1/platform/drift"),
  getModels: () => request<ModelListOut>("/api/v1/platform/models"),
  uploadBronzeBlob: (file: File, dataset: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("dataset", dataset);
    return request<BronzeUploadOut>(
      "/api/v1/platform/bronze/upload",
      { method: "POST", body: form },
      { isFormData: true },
    );
  },

  // Anomaly Intelligence
  listAnomalies: (
    params: { feeder_id?: string; category?: string; top_k?: number; since?: string } = {},
  ) => {
    const qs = new URLSearchParams();
    if (params.feeder_id) qs.set("feeder_id", params.feeder_id);
    if (params.category) qs.set("category", params.category);
    if (params.top_k) qs.set("top_k", String(params.top_k));
    if (params.since) qs.set("since", params.since);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<AnomalyListOut>(`/api/v1/anomalies${suffix}`);
  },
  getAnomalyDetail: (meterId: string) =>
    request<AnomalyDetailOut>(`/api/v1/anomalies/${encodeURIComponent(meterId)}`),
  submitAnomalyFeedback: (meterId: string, body: FeedbackIn) =>
    request<FeedbackOut>(`/api/v1/anomalies/${encodeURIComponent(meterId)}/feedback`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // Forecasting
  getForecastSummary: () => request<ForecastSummaryOut>("/api/v1/forecast/summary"),
  getFeederForecast: (feederId: string, horizon = 24) =>
    request<ForecastOut>(`/api/v1/forecast/${encodeURIComponent(feederId)}?horizon=${horizon}`),
  getFeederAccuracy: (feederId: string, window = "7d") =>
    request<ForecastAccuracyOut>(
      `/api/v1/forecast/${encodeURIComponent(feederId)}/accuracy?window=${encodeURIComponent(window)}`,
    ),

  // Knowledge Assistant
  askKnowledge: (body: QuestionIn) =>
    request<AnswerOut>("/api/v1/ask", { method: "POST", body: JSON.stringify(body) }),
  listDocuments: () => request<DocListOut>("/api/v1/documents"),

  // Operations Agent
  startTriage: (body: ComplaintIn) =>
    request<RunOut>("/api/v1/triage", { method: "POST", body: JSON.stringify(body) }),
  listTriageRuns: (status?: string) => {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return request<RunListOut>(`/api/v1/runs${qs}`);
  },
  getTriageRunDetail: (runId: string) =>
    request<RunDetailOut>(`/api/v1/runs/${encodeURIComponent(runId)}`),
  decideTriageRun: (runId: string, body: DecisionIn) =>
    request<RunOut>(`/api/v1/triage/${encodeURIComponent(runId)}/approve`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getBriefing: (zone?: string) =>
    request<BriefingOut>("/api/v1/briefing", {
      method: "POST",
      body: JSON.stringify(zone ? { zone } : {}),
    }),
};
