import type {
  AuditLog,
  ConfirmResponse,
  Dataset,
  DatasetFirstRow,
  DatasetPreview,
  Health,
  LookupTest,
  Preset,
  Queue,
  RevalidateResponse,
  RunDetail,
  RunSummary,
  Stats,
  Word,
} from "./types";

export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  detail: any;
  constructor(status: number, detail: any) {
    super(typeof detail === "string" ? detail : detail?.message || JSON.stringify(detail));
    this.status = status;
    this.detail = detail;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    let detail: any = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* non-JSON response body */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  health: () => request<Health>("/api/health"),
  presets: () => request<Preset[]>("/api/presets"),

  queues: () => request<Queue[]>("/api/queues"),
  queue: (id: string) => request<Queue>(`/api/queues/${id}`),
  createQueue: (name: string, preset?: string | null) =>
    request<Queue>("/api/queues", json("POST", { name, preset: preset || null })),
  updateQueue: (id: string, body: Partial<Queue>) => request<Queue>(`/api/queues/${id}`, json("PUT", body)),
  deleteQueue: (id: string) => request<void>(`/api/queues/${id}`, { method: "DELETE" }),
  applyPreset: (id: string, preset: string, mode: "replace" | "merge") =>
    request<Queue>(`/api/queues/${id}/apply-preset`, json("POST", { preset, mode })),
  compileExpression: (id: string, expression: string) =>
    request<{ logic: any }>(`/api/queues/${id}/compile-expression`, json("POST", { expression })),

  runs: (queueId: string, status?: string) =>
    request<RunSummary[]>(`/api/queues/${queueId}/runs${status ? `?status=${status}` : ""}`),
  upload: (queueId: string, files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return request<{ run_id: string | null; filename: string; status: string | null; duplicate_of: string | null; error: string | null }[]>(
      `/api/queues/${queueId}/upload`,
      { method: "POST", body: fd },
    );
  },
  nextReview: (queueId: string, after?: string) =>
    request<{ run_id: string | null; position: number; total: number }>(
      `/api/queues/${queueId}/next-review${after ? `?after=${after}` : ""}`,
    ),

  run: (id: string) => request<RunDetail>(`/api/runs/${id}`),
  words: (id: string, page: number) =>
    request<{ page: number; source: string | null; words: Word[] }>(`/api/runs/${id}/pages/${page}/words`),
  pageUrl: (id: string, page: number) => `${API_BASE}/api/runs/${id}/pages/${page}/image`,
  revalidate: (id: string, fields: Record<string, { value: any; page?: number | null; bbox?: number[] | null }>) =>
    request<RevalidateResponse>(`/api/runs/${id}/revalidate`, json("POST", { fields })),
  confirm: (id: string) => request<ConfirmResponse>(`/api/runs/${id}/confirm`, { method: "POST" }),
  reprocess: (id: string) => request<RunDetail>(`/api/runs/${id}/reprocess`, { method: "POST" }),
  purge: (id: string) => request<{ purged: boolean; deletion_receipt: any }>(`/api/runs/${id}/purge`, { method: "POST" }),
  exportUrl: (id: string, format: "json" | "csv") => `${API_BASE}/api/runs/${id}/export?format=${format}`,
  runAudit: (id: string) => request<AuditLog[]>(`/api/runs/${id}/audit`),

  datasets: (queueId: string) => request<Dataset[]>(`/api/queues/${queueId}/datasets`),
  previewDataset: (queueId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<DatasetPreview>(`/api/queues/${queueId}/datasets/preview`, { method: "POST", body: fd });
  },
  commitDataset: (
    queueId: string,
    body: { upload_token: string; name: string; primary_key_column: string; mode: "replace" | "upsert"; dataset_id?: string | null },
  ) =>
    request<{ dataset: Dataset; inserted: number; updated: number; deleted: number; skipped_empty_keys: number; duplicate_keys_collapsed: number }>(
      `/api/queues/${queueId}/datasets/commit`,
      json("POST", body),
    ),
  datasetRows: (id: string, limit = 20, q?: string) =>
    request<{ total: number; rows: Record<string, any>[] }>(
      `/api/datasets/${id}/rows?limit=${limit}${q ? `&q=${encodeURIComponent(q)}` : ""}`,
    ),
  datasetFirstRow: (id: string) => request<DatasetFirstRow>(`/api/datasets/${id}/first-row`),
  testLookup: (id: string, q: string, threshold: number) =>
    request<LookupTest>(`/api/datasets/${id}/test?q=${encodeURIComponent(q)}&threshold=${threshold}`),
  deleteDataset: (id: string) => request<void>(`/api/datasets/${id}`, { method: "DELETE" }),

  stats: (queueId: string) => request<Stats>(`/api/queues/${queueId}/stats`),
  audit: (queueId: string, action?: string, limit = 200) =>
    request<AuditLog[]>(`/api/queues/${queueId}/audit?limit=${limit}${action ? `&action=${action}` : ""}`),
  auditCsvUrl: (queueId: string) => `${API_BASE}/api/queues/${queueId}/audit.csv`,
  verifyReceipt: (logId: string) => request<{ valid: boolean; receipt_id: string }>(`/api/audit/${logId}/verify`, { method: "POST" }),
};

export function downloadText(filename: string, content: string, mime = "application/json") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
