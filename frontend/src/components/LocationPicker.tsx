import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { BrowseResult, RejectedPath } from "../api/types";
import { ARCHIVE_STATUS_LABEL, bytes, count, date, fromLocal } from "../lib/format";
import { Button, Notice, Panel, useToast } from "./ui";

type Place = BrowseResult["places"][number];

const LAST_PATH_PREFIX = "photo-ai.lastPath:";

const within = (path: string, root: string) => path === root || path.startsWith(root.endsWith("/") ? root : `${root}/`);

/** „/media/ja/DANE/google drive” -> „DANE / google drive” – nazwa dysku odróżnia podobne foldery. */
function placeTitle(hostPath: string): string {
  const parts = hostPath.split(/[\\/]/).filter(Boolean);
  return parts.slice(-2).join(" / ") || hostPath;
}

function FolderIcon({ className }: { className: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 16" className={className}>
      <path d="M0 2a2 2 0 0 1 2-2h5l2 2h9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2z" />
    </svg>
  );
}

/** Każde miejsce z PHOTOAI_BROWSE_ROOTS / PHOTOS_DIR w osobnym panelu. */
export function LocationPicker({ onQueued, outputFromEnv }: { onQueued: () => void; outputFromEnv: string | null }) {
  const [places, setPlaces] = useState<Place[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadPlaces = useCallback(async () => {
    try {
      setPlaces((await api.browse(null, false)).places);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    localStorage.removeItem("photo-ai.lastPath"); // dawny wspólny klucz
    loadPlaces();
  }, [loadPlaces]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 className="text-base font-bold font-stretch-[108%]">
          {places && places.length !== 1 ? `Skąd mogę brać pliki (${places.length} miejsca)` : "Skąd mogę brać pliki"}
        </h2>
        <a href="#/ustawienia" className="text-xs text-ink-soft underline-offset-4 hover:text-ink hover:underline">
          Zmień w Ustawieniach
        </a>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
      {places?.length === 0 && <Notice>Nie ma żadnego miejsca z archiwami. Dodaj katalog w Ustawieniach albo w PHOTOS_DIR w pliku .env.</Notice>}
      {places?.map((p) => (
        <PlaceBrowser key={p.path} place={p} onQueued={onQueued} outputFromEnv={outputFromEnv} onRecheck={loadPlaces} />
      ))}
    </div>
  );
}

interface PlaceProps {
  place: Place;
  onQueued: () => void;
  outputFromEnv: string | null;
  onRecheck: () => void;
}

/** Przeglądanie jednego miejsca: podkatalogi, ZIP-y w bieżącym katalogu i dodanie zaznaczonych do kolejki. */
function PlaceBrowser({ place, onQueued, outputFromEnv, onRecheck }: PlaceProps) {
  const storageKey = LAST_PATH_PREFIX + place.path;
  const [path, setPath] = useState<string>(() => {
    const saved = localStorage.getItem(storageKey);
    return saved && within(saved, place.path) ? saved : place.path;
  });
  const [recursive, setRecursive] = useState(false);
  const [data, setData] = useState<BrowseResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [rejected, setRejected] = useState<RejectedPath[]>([]);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const load = useCallback(async () => {
    if (!place.available) return;
    try {
      setData(await api.browse(path, recursive));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      if (path !== place.path) {
        // zapamiętany podkatalog zniknął – wracamy do początku miejsca
        localStorage.removeItem(storageKey);
        setPath(place.path);
      }
    }
  }, [path, recursive, place.path, place.available, storageKey]);

  useEffect(() => {
    load();
  }, [load]);

  const open = (next: string) => {
    setSelected(new Set());
    setRejected([]);
    setPath(next);
    if (next === place.path) localStorage.removeItem(storageKey);
    else localStorage.setItem(storageKey, next);
  };

  const available = data?.zips.filter((z) => z.archive_id === null) ?? [];
  const allSelected = available.length > 0 && available.every((z) => selected.has(z.path));
  const atRoot = path === place.path;
  const relative = data?.path && !atRoot ? data.path.slice(place.path.replace(/\/$/, "").length + 1) : null;

  const toggle = (p: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(p)) next.delete(p);
      else next.add(p);
      return next;
    });

  const enqueue = async () => {
    setBusy(true);
    try {
      // kolejność kolejki = kolejność na liście
      const paths = data!.zips.filter((z) => selected.has(z.path)).map((z) => z.path);
      const result = await api.enqueue(paths);
      setRejected(result.rejected);
      if (result.queued.length) toast(`Dodano do kolejki: ${count(result.queued.length, "archiwum", "archiwa", "archiwów")}.`);
      setSelected(new Set());
      onQueued();
      await load();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const summary = !place.available
    ? "niedostępne"
    : place.zips
      ? count(place.zips, "plik ZIP", "pliki ZIP", "plików ZIP")
      : "ZIP-y w podfolderach";

  return (
    <Panel
      title={placeTitle(place.host_path)}
      aside={<span className={`text-xs ${place.available ? "text-ink-soft" : "font-semibold text-marker"}`}>{summary}</span>}
    >
      <p className="flex items-center gap-2 font-mono text-[0.8rem] break-all text-ink-soft">
        <FolderIcon className={`h-3.5 w-4 shrink-0 ${place.available ? "fill-ink" : "fill-line"}`} />
        {place.host_path}
      </p>

      {!place.available ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <p className="text-sm">Nie widzę tego katalogu. Podłącz dysk i sprawdź ponownie.</p>
          <Button variant="secondary" onClick={onRecheck}>
            Sprawdź ponownie
          </Button>
        </div>
      ) : (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Button variant="secondary" disabled={atRoot} onClick={() => open(data?.parent && within(data.parent, place.path) ? data.parent : place.path)}>
              W górę
            </Button>
            <p className="min-w-0 flex-1 truncate text-sm font-semibold font-stretch-[90%]" title={data?.path_host ?? ""}>
              {relative ? `… / ${relative}` : "Początek tego miejsca"}
            </p>
          </div>

          {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}

          {data && data.dirs.length > 0 && (
            <ul className="mt-3 max-h-56 overflow-y-auto rounded-lg border border-line bg-field" aria-label={`Podkatalogi: ${placeTitle(place.host_path)}`}>
              {data.dirs.map((d) => (
                <li key={d.path}>
                  <button
                    type="button"
                    onClick={() => open(d.path)}
                    className="flex w-full items-center gap-2 border-b border-line/60 px-3 py-1.5 text-left text-sm last:border-b-0 hover:bg-table"
                  >
                    <FolderIcon className="h-3.5 w-4 shrink-0 fill-ink-soft" />
                    <span className="min-w-0 truncate">{d.name}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}

          {data && (
            <>
              <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-bold">
                  {data.zips.length ? `Archiwa ZIP w tym katalogu (${data.zips.length})` : "Brak archiwów ZIP w tym katalogu"}
                </h3>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={recursive} onChange={(e) => setRecursive(e.target.checked)} className="accent-ink" />
                  Szukaj też w podkatalogach
                </label>
              </div>

              {data.zips.length > 0 && (
                <div className="mt-2 rounded-lg border border-line bg-field">
                  <label className="flex items-center gap-3 border-b border-line px-3 py-2 text-sm font-semibold">
                    <input
                      type="checkbox"
                      className="accent-ink"
                      checked={allSelected}
                      disabled={!available.length}
                      onChange={() => setSelected(allSelected ? new Set() : new Set(available.map((z) => z.path)))}
                    />
                    Zaznacz wszystkie nowe ({available.length})
                  </label>
                  <ul className="max-h-72 overflow-y-auto">
                    {data.zips.map((z) => {
                      const queued = z.archive_id !== null;
                      return (
                        <li key={z.path} className="border-b border-line/60 last:border-b-0">
                          <label className={`flex items-center gap-3 px-3 py-2 text-sm ${queued ? "text-ink-soft" : "cursor-pointer hover:bg-table"}`}>
                            <input
                              type="checkbox"
                              className="accent-ink"
                              disabled={queued}
                              checked={selected.has(z.path)}
                              onChange={() => toggle(z.path)}
                            />
                            <span className="min-w-0 flex-1 truncate font-medium">{z.name}</span>
                            <span className="shrink-0 tabular-nums font-stretch-[85%]">{bytes(z.size)}</span>
                            <span className="hidden w-24 shrink-0 text-right text-ink-soft sm:block">{date(fromLocal(z.modified_at))}</span>
                            {queued && (
                              <span className="w-24 shrink-0 text-right text-xs font-semibold">{ARCHIVE_STATUS_LABEL[z.archive_status!]}</span>
                            )}
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}

              {data.zips.length > 0 && (
                <>
                  <p className="mt-4 text-sm text-ink-soft">
                    Rozpakuję je do <span className="font-semibold break-all text-ink">{data.helper_dir_host ?? data.helper_dir}</span>
                    {outputFromEnv ? " (folder wyników z Ustawień)" : " (obok archiwów, bo folder wyników w Ustawieniach jest pusty)"}.
                    Oryginalne pliki ZIP zostają bez zmian.
                  </p>
                  <div className="mt-4 flex flex-wrap items-center gap-3">
                    <Button variant="primary" disabled={!selected.size || busy} onClick={enqueue}>
                      {selected.size ? `Dodaj do kolejki (${selected.size})` : "Zaznacz archiwa, żeby dodać je do kolejki"}
                    </Button>
                  </div>
                </>
              )}

              {rejected.length > 0 && (
                <ul className="mt-3 space-y-1 text-sm text-marker">
                  {rejected.map((r) => (
                    <li key={r.path}>
                      {r.path}: {r.reason}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </>
      )}
    </Panel>
  );
}
