import { api } from "../api/client";

// Miniatury wymagają nagłówka z tokenem, więc <img src> nie wystarczy:
// pobieramy je fetch-em i podajemy jako blob: URL. Kolejka ogranicza liczbę
// równoległych żądań, a LRU zwalnia pamięć najdawniej oglądanych podglądów.

const MAX_PARALLEL = 6;
// Małe podglądy (~30 KB) trzymamy masowo, duże (do ~600 KB) tylko kilkanaście najnowszych.
const LARGE_FROM = 1280;
const MAX_CACHED = { small: 600, large: 16 };

type Bucket = keyof typeof MAX_CACHED;
const caches: Record<Bucket, Map<string, string | null>> = { small: new Map(), large: new Map() }; // null = nie da się wyświetlić
const bucketOf = (size: number): Bucket => (size >= LARGE_FROM ? "large" : "small");
const inflight = new Map<string, Promise<string | null>>();
let active = 0;
const waiting: Array<() => void> = [];

async function slot<T>(fn: () => Promise<T>): Promise<T> {
  if (active >= MAX_PARALLEL) await new Promise<void>((resolve) => waiting.push(resolve));
  active++;
  try {
    return await fn();
  } finally {
    active--;
    waiting.shift()?.();
  }
}

function remember(key: string, size: number, url: string | null) {
  const bucket = bucketOf(size);
  const cache = caches[bucket];
  cache.set(key, url);
  while (cache.size > MAX_CACHED[bucket]) {
    const [oldKey, oldUrl] = cache.entries().next().value as [string, string | null];
    cache.delete(oldKey);
    if (oldUrl) URL.revokeObjectURL(oldUrl);
  }
}

export function cachedThumb(id: number, size: number): string | null | undefined {
  const key = `${id}:${size}`;
  const cache = caches[bucketOf(size)];
  if (!cache.has(key)) return undefined;
  const url = cache.get(key)!;
  cache.delete(key); // odśwież pozycję w LRU
  cache.set(key, url);
  return url;
}

export function loadThumb(id: number, size: number): Promise<string | null> {
  const key = `${id}:${size}`;
  const hit = cachedThumb(id, size);
  if (hit !== undefined) return Promise.resolve(hit);
  let pending = inflight.get(key);
  if (!pending) {
    pending = slot(() => api.thumbnail(id, size))
      .then((blob) => URL.createObjectURL(blob))
      .catch(() => null)
      .then((url) => {
        remember(key, size, url);
        inflight.delete(key);
        return url;
      });
    inflight.set(key, pending);
  }
  return pending;
}
