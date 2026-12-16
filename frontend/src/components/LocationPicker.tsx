import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { BrowseResult, RejectedPath } from "../api/types";
import { ARCHIVE_STATUS_LABEL, bytes, count, date, fromLocal } from "../lib/format";
import { Button, Notice, Panel, useToast } from "./ui";

const LAST_PATH_KEY = "photo-ai.lastPath";

/** Wybór katalogu na serwerze, lista ZIP-ów w nim i dodanie zaznaczonych do kolejki. */
export function LocationPicker({ onQueued, outputFromEnv }: { onQueued: () => void; outputFromEnv: string | null }) {
  const [path, setPath] = useState<string | null>(() => localStorage.getItem(LAST_PATH_KEY));
  const [recursive, setRecursive] = useState(false);
  const [data, setData] = useState<BrowseResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [rejected, setRejected] = useState<RejectedPath[]>([]);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  const load = useCallback(async () => {
    try {
      const result = await api.browse(path, recursive);
      setData(result);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      if (path) {
        // zapamiętany katalog zniknął albo jest poza dozwolonymi – wracamy do listy startowej
        localStorage.removeItem(LAST_PATH_KEY);
        setPath(null);
      }
    }
  }, [path, recursive]);

  useEffect(() => {
    load();
  }, [load]);

  const open = (next: string | null) => {
    setSelected(new Set());
    setRejected([]);
    setPath(next);
    if (next) localStorage.setItem(LAST_PATH_KEY, next);
    else localStorage.removeItem(LAST_PATH_KEY);
  };

  const available = data?.zips.filter((z) => z.archive_id === null) ?? [];
  const allSelected = available.length > 0 && available.every((z) => selected.has(z.path));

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

  const places = data?.places ?? [];
  const inPlace = (p: string) => data?.path === p || data?.path?.startsWith(p.endsWith("/") ? p : `${p}/`);

  return (
    <Panel title="Archiwa ZIP do rozpakowania">
      <section aria-labelledby="places-title" className="mb-5">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <h3 id="places-title" className="text-sm font-bold">
            {places.length === 1 ? "Skąd mogę brać pliki" : `Skąd mogę brać pliki (${places.length} miejsca)`}
          </h3>
          <a href="#/ustawienia" className="text-xs text-ink-soft underline-offset-4 hover:text-ink hover:underline">
            Zmień w Ustawieniach
          </a>
        </div>
        <ul className="mt-2 flex flex-col gap-1.5">
          {places.map((p) => {
            const active = inPlace(p.path);
            return (
              <li key={p.path}>
                <button
                  type="button"
                  disabled={!p.available}
                  onClick={() => open(p.path)}
                  aria-current={active ? "location" : undefined}
                  className={`flex w-full items-center gap-3 rounded-[4px] border px-3 py-2 text-left text-sm transition-colors disabled:cursor-not-allowed ${
                    active ? "border-ink bg-white" : "border-line bg-white/60 hover:border-ink/50 hover:bg-white"
                  }`}
                >
                  <svg aria-hidden="true" viewBox="0 0 20 16" className={`h-3.5 w-4 shrink-0 ${p.available ? "fill-ink" : "fill-line"}`}>
                    <path d="M0 2a2 2 0 0 1 2-2h5l2 2h9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2z" />
                  </svg>
                  <span className={`min-w-0 flex-1 font-mono text-[0.8rem] break-all ${p.available ? "" : "text-ink-soft"}`}>{p.host_path}</span>
                  <span className={`shrink-0 text-xs ${p.available ? "text-ink-soft" : "font-semibold text-marker"}`}>
                    {!p.available
                      ? "niedostępne – podłącz dysk"
                      : p.zips
                        ? count(p.zips, "plik ZIP", "pliki ZIP", "plików ZIP")
                        : "ZIP-y w podfolderach"}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" disabled={!data?.path} onClick={() => open(data?.parent ?? null)}>
          {data?.parent ? "W górę" : "Lista miejsc"}
        </Button>
        <p className="min-w-0 flex-1 truncate text-sm font-semibold font-stretch-[90%]" title={data?.path_host ?? data?.path ?? ""}>
          {data?.path_host ?? data?.path ?? "Wybierz jedno z miejsc powyżej"}
        </p>
      </div>

      {error && <div className="mt-3"><Notice tone="error">{error}</Notice></div>}

      {data?.path && data.dirs.length > 0 && (
        <ul className="mt-3 max-h-56 overflow-y-auto rounded-[4px] border border-line bg-white" aria-label="Podkatalogi">
          {data.dirs.map((d) => (
            <li key={d.path}>
              <button
                type="button"
                onClick={() => open(d.path)}
                className="flex w-full items-center gap-2 border-b border-line/60 px-3 py-1.5 text-left text-sm last:border-b-0 hover:bg-table"
              >
                <svg aria-hidden="true" viewBox="0 0 20 16" className="h-3.5 w-4 shrink-0 fill-ink-soft">
                  <path d="M0 2a2 2 0 0 1 2-2h5l2 2h9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2z" />
                </svg>
                <span className="min-w-0 truncate">{d.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {data?.path && (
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
            <div className="mt-2 rounded-[4px] border border-line bg-white">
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
    </Panel>
  );
}
