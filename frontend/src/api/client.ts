import type {
  Archive,
  EnqueueResult,
  BrowseResult,
  OrganizeResult,
  Page,
  Person,
  Photo,
  PhotoDetail,
  PhotoStatus,
  PipelineState,
  ReviewFilter,
  ReviewResult,
  RecheckSummary,
  PrintFormat,
  PrintRequest,
  Video,
  VideoFilter,
  LibrarySummary,
  LibraryDeleteResult,
  FinishPlan,
  FinishResult,
  VideoSummary,
  AITarget,
  ConnectionResult,
  SettingValue,
  SettingsData,
  Stats,
} from "./types";

const TOKEN_KEY = "photo-ai.token";
const TOKEN_HEADER = "X-API-Token";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** Treść `detail` z odpowiedzi – np. błędy poszczególnych pól ustawień. */
    public detail: unknown = null,
  ) {
    super(message);
  }
}

let token: string | null = localStorage.getItem(TOKEN_KEY);
const unauthorizedListeners = new Set<() => void>();

export const auth = {
  get token() {
    return token;
  },
  set(value: string) {
    token = value;
    localStorage.setItem(TOKEN_KEY, value);
  },
  clear() {
    token = null;
    localStorage.removeItem(TOKEN_KEY);
    unauthorizedListeners.forEach((fn) => fn());
  },
  onUnauthorized(fn: () => void) {
    unauthorizedListeners.add(fn);
    return () => unauthorizedListeners.delete(fn);
  },
};

function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object" && "message" in detail) return String((detail as { message: unknown }).message);
    if (Array.isArray(detail)) return detail.map((d) => d?.msg ?? String(d)).join("; ");
  }
  return fallback;
}

async function send(path: string, init: RequestInit = {}, withToken = token): Promise<Response> {
  const headers = new Headers(init.headers);
  if (withToken) headers.set(TOKEN_HEADER, withToken);
  if (init.body) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError(0, "Brak połączenia z serwerem. Sprawdź, czy backend działa.");
  }
  if (response.status === 401 && withToken === token) auth.clear();
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body && typeof body === "object" && "detail" in body ? (body as { detail: unknown }).detail : null;
    throw new ApiError(response.status, errorMessage(body, `Serwer odpowiedział kodem ${response.status}`), detail);
  }
  return response;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>;
}

function query(params: Record<string, string | number | boolean | readonly string[] | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (Array.isArray(v)) v.forEach((item) => q.append(k, item));
    else if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const api = {
  /** Sprawdza token bez zapisywania go i bez wylogowania przy 401. */
  async verifyToken(candidate: string): Promise<void> {
    await send("/api/stats", {}, candidate);
  },
  stats: () => json<Stats>("/api/stats"),
  archives: () => json<Archive[]>("/api/archives"),
  enqueue: (paths: string[]) =>
    json<EnqueueResult>("/api/archives", { method: "POST", body: JSON.stringify({ paths }) }),
  retry: (id: number) => json<Archive>(`/api/archives/${id}/retry`, { method: "POST" }),
  removeFromQueue: (id: number) => send(`/api/archives/${id}`, { method: "DELETE" }),
  browse: (path: string | null, recursive = false) =>
    json<BrowseResult>(`/api/browse${query({ path, recursive: recursive ? "true" : null })}`),
  photos: (p: {
    status?: PhotoStatus | readonly PhotoStatus[] | null;
    archive_id?: number | null;
    person_id?: number | null;
    year?: number | null;
    undated?: boolean | null;
    sort?: "added" | "taken" | "taken_desc";
    limit: number;
    offset: number;
  }) => json<Page<Photo>>(`/api/photos${query(p)}`),
  photo: (id: number) => json<PhotoDetail>(`/api/photos/${id}`),

  pipeline: () => json<PipelineState>("/api/pipeline"),
  pause: () => send("/api/pipeline/pause", { method: "POST" }),
  resume: () => send("/api/pipeline/resume", { method: "POST" }),
  organize: () => json<OrganizeResult>("/api/pipeline/organize", { method: "POST" }),
  redetectFaces: () => json<{ queued: number }>("/api/pipeline/redetect-faces", { method: "POST" }),
  recluster: () => json<{ faces: number; persons: number; unassigned: number }>("/api/pipeline/recluster", { method: "POST" }),
  retryFailedTriage: () => json<{ requeued: number }>("/api/pipeline/retry-failed-triage", { method: "POST" }),

  review: (p: { filter: ReviewFilter; limit: number; offset: number }) => json<Page<Photo>>(`/api/review${query(p)}`),
  reviewCounts: () => json<Record<ReviewFilter, number>>("/api/review/counts"),
  reviewIds: (filter: ReviewFilter) => json<{ ids: number[] }>(`/api/review/ids${query({ filter })}`),
  keep: (ids: number[]) => json<ReviewResult>("/api/review/keep", { method: "POST", body: JSON.stringify({ ids }) }),
  deletePermanently: (ids: number[]) =>
    json<ReviewResult>("/api/review/delete", { method: "POST", body: JSON.stringify({ ids, confirm: true }) }),

  persons: () => json<Person[]>("/api/persons"),
  renamePerson: (id: number, name: string) =>
    json<Person>(`/api/persons/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  recheck: () => json<RecheckSummary>("/api/recheck"),
  startRecheck: (only_unchecked: boolean) =>
    json<{ queued: number }>("/api/recheck/start", { method: "POST", body: JSON.stringify({ only_unchecked }) }),
  stopRecheck: () => json<{ cancelled: number }>("/api/recheck/stop", { method: "POST" }),
  settings: () => json<SettingsData>("/api/settings"),
  saveSettings: (changes: Record<string, SettingValue>, reset: string[]) =>
    json<SettingsData>("/api/settings", { method: "PUT", body: JSON.stringify({ changes, reset }) }),
  testConnection: (p: { target: AITarget; host: string; port: number; model?: string; api_key?: string }) =>
    json<ConnectionResult>("/api/settings/test", { method: "POST", body: JSON.stringify(p) }),
  videoSummary: () => json<VideoSummary>("/api/videos/summary"),
  videos: (p: { filter: VideoFilter; limit: number; offset: number }) => json<Page<Video>>(`/api/videos${query(p)}`),
  rescanVideos: () => json<{ queued: number }>("/api/videos/rescan", { method: "POST" }),
  library: () => json<LibrarySummary>("/api/library"),
  deleteFromLibrary: (ids: number[]) =>
    json<LibraryDeleteResult>("/api/library/delete", { method: "POST", body: JSON.stringify({ ids, confirm: true }) }),
  finishPlan: () => json<FinishPlan>("/api/finish"),
  finish: (p: { photos: boolean; videos: boolean; thumbnails: boolean }) =>
    json<FinishResult>("/api/finish", { method: "POST", body: JSON.stringify({ ...p, confirm: true }) }),
  printFormats: () => json<PrintFormat[]>("/api/print/formats"),
  /** PDF z kartkami A4; nazwa pliku z nagłówka Content-Disposition. */
  printPdf: async (body: PrintRequest) => {
    const response = await send("/api/print/pdf", { method: "POST", body: JSON.stringify(body) });
    const name = /filename="?([^";]+)"?/.exec(response.headers.get("Content-Disposition") ?? "")?.[1] ?? "odbitki.pdf";
    return { blob: await response.blob(), name };
  },
  thumbnail: async (id: number, size: number) => (await send(`/api/photos/${id}/thumbnail?size=${size}`)).blob(),
};
