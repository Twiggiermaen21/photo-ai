import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { PipelineState, Video, VideoDateSource, VideoFilter } from "../api/types";
import { StageCard } from "../components/StageCard";
import { Button, Notice, Panel, useToast } from "../components/ui";
import { bytes, count, date, dateTime, fromLocal, num } from "../lib/format";
import { usePolling } from "../lib/hooks";

const PAGE = 100;

const FILTERS: { key: VideoFilter; label: string }[] = [
  { key: "all", label: "Wszystkie" },
  { key: "no_date", label: "Bez daty" },
  { key: "no_place", label: "Bez miejsca" },
  { key: "duplicates", label: "Powtórzenia" },
];

const SOURCE: Record<VideoDateSource, string> = {
  metadata: "z pliku filmu",
  google: "z Google Takeout",
  filename: "z nazwy pliku",
};

function duration(s: number | null): string {
  if (s === null) return "–";
  const total = Math.round(s);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

const placeLabel = (v: Video) =>
  v.location_name
    ? v.location_name.replace(/_/g, " ").replace(/(^|\s)\S/g, (c) => c.toUpperCase())
    : v.gps_latitude !== null && v.gps_longitude !== null
      ? `${v.gps_latitude.toFixed(3)}, ${v.gps_longitude.toFixed(3)}`
      : null;

interface Props {
  pipeline: PipelineState | null;
  refresh: () => void;
}

/** Zakładka 6: filmy z archiwów ZIP w jednym folderze, ułożone wg daty i miejsca – bez AI. */
export function Videos({ pipeline, refresh }: Props) {
  const toast = useToast();
  const summary = usePolling(api.videoSummary, 3000);
  const [filter, setFilter] = useState<VideoFilter>("all");
  const [items, setItems] = useState<Video[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const request = useRef(0);
  const s = summary.data;
  const stage = pipeline?.stages.find((x) => x.name === "videos");

  const load = useCallback(
    async (offset = 0) => {
      const id = ++request.current;
      setLoading(true);
      try {
        const page = await api.videos({ filter, limit: PAGE, offset });
        if (id !== request.current) return;
        setItems((prev) => (offset ? [...prev, ...page.items] : page.items));
        setTotal(page.total);
      } catch (e) {
        if (id === request.current) toast(e instanceof Error ? e.message : String(e), "error");
      } finally {
        if (id === request.current) setLoading(false);
      }
    },
    [filter, toast],
  );

  // Lista odświeża się, gdy przybywa filmów (i po zmianie filtra).
  useEffect(() => {
    load(0);
  }, [load, s?.videos, s?.duplicates]);

  const rescan = async () => {
    setBusy(true);
    try {
      const { queued } = await api.rescanVideos();
      toast(
        queued
          ? `Przeszukuję ${count(queued, "archiwum", "archiwa", "archiwów")}. Filmy już wypakowane zostają, dochodzą tylko brakujące.`
          : "Nie ma jeszcze rozpakowanych archiwów.",
      );
      await summary.refresh();
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const counts: Record<VideoFilter, number> | null = s
    ? { all: s.videos, no_date: s.without_date, no_place: s.videos - s.with_place, duplicates: s.duplicates }
    : null;

  return (
    <div className="space-y-8">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div>
          <p className="max-w-[62ch] text-lg leading-snug">
            Po rozpakowaniu zdjęć przeszukuję te same ZIP-y pod kątem filmów. Każdy film trafia raz do folderu{" "}
            <span className="font-semibold">Filmy/Wszystkie</span>, a potem do{" "}
            <span className="font-semibold">Filmy/Posortowane/Rok/Miesiąc/Miejsce</span>. Datę i miejsce czytam z samego
            pliku, z opisu Google Takeout albo z nazwy pliku – bez modelu AI.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2">
            <Button disabled={busy || !s?.archives_done} onClick={rescan}>
              {busy ? "Dodaję do kolejki…" : "Szukaj jeszcze raz we wszystkich archiwach"}
            </Button>
          </div>
          {s && (
            <p className="mt-3 max-w-[70ch] text-sm text-ink-soft">
              Przeszukano {num(s.archives_scanned)} z {count(s.archives_done, "rozpakowanego archiwum", "rozpakowanych archiwów", "rozpakowanych archiwów")}.
              Czas nagrania przeliczam na strefę {s.timezone} – zmienisz ją w{" "}
              <a href="#/ustawienia" className="font-semibold text-ink underline underline-offset-4">
                Ustawieniach
              </a>
              .
            </p>
          )}
        </div>
        <StageCard
          title="Szukanie filmów"
          stage={stage}
          paused={!!pipeline?.paused}
          queueLabel="Archiwa do przeszukania"
          unit="filmów"
          progress={s && s.archives_waiting ? { value: s.archives_scanned, max: s.archives_done } : null}
          details={s && !s.enabled ? "Wyłączone w Ustawieniach (Filmy)." : "Najpierw rozpakowuję zdjęcia, potem szukam filmów."}
        />
      </div>

      {summary.error && <Notice tone="error">{summary.error}</Notice>}
      {s?.errors.map((e) => (
        <Notice key={e.archive_id} tone="error">
          {e.name}: {e.error}
        </Notice>
      ))}

      {s && s.videos + s.duplicates > 0 && (
        <Panel title="Gdzie są filmy">
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-5">
            {[
              [num(s.videos), "wypakowanych filmów", bytes(s.total_bytes)],
              [num(s.with_date), "z datą", null],
              [num(s.with_place), "z miejscem", null],
              [num(s.without_date), "bez daty", "Posortowane/Bez_daty"],
              [num(s.duplicates), "powtórzeń", "pominięte, już są"],
            ].map(([value, label, sub]) => (
              <div key={label}>
                <dt className="text-sm text-ink-soft">{label}</dt>
                <dd className="text-2xl font-bold tabular-nums font-stretch-[90%]">{value}</dd>
                {sub && <dd className="text-xs text-ink-soft">{sub}</dd>}
              </div>
            ))}
          </dl>
          <ul className="mt-5 space-y-1 border-t border-line pt-4">
            {s.folders.map((f) => (
              <li key={f} className="font-mono text-[0.8rem] break-all">
                {f}
              </li>
            ))}
          </ul>
          {s.moved > 0 && (
            <p className="mt-3 text-sm text-ink-soft">
              Ten dysk nie obsługuje dowiązań twardych (np. pendrive z exFAT), więc {count(s.moved, "film leży", "filmy leżą", "filmów leży")}{" "}
              tylko w Posortowane – przeniosłem je zamiast kopiować, żeby nie zajmowały dwa razy więcej miejsca.
            </p>
          )}
        </Panel>
      )}

      <section aria-labelledby="videos-title">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="videos-title" className="text-xl font-bold font-stretch-[108%]">
            Filmy
            <span className="ml-2 text-base font-normal tabular-nums text-ink-soft">{num(total)}</span>
          </h2>
          <div className="flex flex-wrap gap-2" role="group" aria-label="Filtr">
            {FILTERS.map((f) => (
              <button
                key={f.key}
                type="button"
                aria-pressed={filter === f.key}
                onClick={() => setFilter(f.key)}
                className={`rounded-lg border px-3 py-1.5 text-sm font-semibold transition-colors ${
                  filter === f.key ? "border-ink bg-ink text-table-deep" : "border-line bg-field text-ink hover:border-ink/40"
                }`}
              >
                {f.label}
                {counts && <span className={`ml-1.5 font-normal tabular-nums ${filter === f.key ? "text-table-deep/70" : "text-ink-soft"}`}>{num(counts[f.key])}</span>}
              </button>
            ))}
          </div>
        </div>

        {!loading && items.length === 0 ? (
          <p className="mt-4 max-w-[60ch] text-ink-soft">
            {filter === "all"
              ? s && s.archives_waiting
                ? "Szukam filmów w archiwach – pojawią się tu po kolei."
                : "W rozpakowanych archiwach nie ma filmów. Dodaj ZIP-y w zakładce 1."
              : "Nic tu nie ma."}
          </p>
        ) : (
          <div className="mt-4 overflow-x-auto rounded-xl border border-line">
            <table className="w-full min-w-[56rem] text-left text-sm">
              <thead className="bg-sheet text-xs text-ink-soft">
                <tr>
                  <th className="px-4 py-2.5 font-semibold">Film</th>
                  <th className="px-4 py-2.5 font-semibold">Nagrany</th>
                  <th className="px-4 py-2.5 font-semibold">Miejsce</th>
                  <th className="px-4 py-2.5 text-right font-semibold">Długość</th>
                  <th className="px-4 py-2.5 text-right font-semibold">Rozmiar</th>
                  <th className="px-4 py-2.5 font-semibold">{filter === "duplicates" ? "Taki sam jak" : "Folder w Filmy/"}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {items.map((v) => (
                  <tr key={v.id} className="align-top">
                    <td className="max-w-[18rem] px-4 py-2.5">
                      <span className="block truncate font-semibold" title={v.path_in_archive}>
                        {v.name}
                      </span>
                      <span className="block truncate text-xs text-ink-soft" title={v.archive_name}>
                        {v.archive_name}
                        {v.width && v.height ? `, ${v.width}×${v.height}` : ""}
                      </span>
                      {v.error && <span className="block text-xs text-marker">{v.error}</span>}
                    </td>
                    <td className="px-4 py-2.5 whitespace-nowrap">
                      {v.taken_at ? (
                        <>
                          <span className="block tabular-nums">
                            {/* sama data z nazwy pliku (np. WhatsApp) – bez wymyślonej godziny */}
                            {v.date_source === "filename" && v.taken_at.endsWith("T00:00:00") ? date(fromLocal(v.taken_at)) : dateTime(fromLocal(v.taken_at))}
                          </span>
                          {v.date_source && <span className="block text-xs text-ink-soft">{SOURCE[v.date_source]}</span>}
                        </>
                      ) : (
                        <span className="text-ink-soft">brak daty</span>
                      )}
                    </td>
                    <td className="px-4 py-2.5">{placeLabel(v) ?? <span className="text-ink-soft">–</span>}</td>
                    <td className="px-4 py-2.5 text-right tabular-nums">{duration(v.duration_s)}</td>
                    <td className="px-4 py-2.5 text-right whitespace-nowrap tabular-nums">{bytes(v.file_size)}</td>
                    <td className="px-4 py-2.5 font-mono text-[0.8rem] break-all" title={v.sorted_path ?? undefined}>
                      {filter === "duplicates" ? v.duplicate_of_name ?? "–" : v.folder ?? "–"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {items.length < total && (
          <div className="mt-6 flex justify-center">
            <Button disabled={loading} onClick={() => load(items.length)}>
              Pokaż kolejne {num(Math.min(PAGE, total - items.length))}
            </Button>
          </div>
        )}
      </section>
    </div>
  );
}
