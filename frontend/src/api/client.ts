import type {
  Archive,
  DuplicateGroup,
  DuplicateKind,
  EnqueueResult,
  ImportListing,
  Page,
  Photo,
  PhotoDetail,
  PhotoStatus,
  Stats,
} from "./types";

const TOKEN_KEY = "photo-ai.token";
const TOKEN_HEADER = "X-API-Token";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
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
    throw new ApiError(response.status, errorMessage(body, `Serwer odpowiedział kodem ${response.status}`));
  }
  return response;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>;
}

function query(params: Record<string, string | number | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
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
  imports: () => json<ImportListing>("/api/imports"),
  photos: (p: { status?: PhotoStatus | null; archive_id?: number | null; sort?: "added" | "taken"; limit: number; offset: number }) =>
    json<Page<Photo>>(`/api/photos${query(p)}`),
  photo: (id: number) => json<PhotoDetail>(`/api/photos/${id}`),
  duplicateGroups: (p: { kind?: DuplicateKind | null; limit: number; offset: number }) =>
    json<Page<DuplicateGroup>>(`/api/duplicate-groups${query(p)}`),
  thumbnail: async (id: number, size: number) => (await send(`/api/photos/${id}/thumbnail?size=${size}`)).blob(),
};
