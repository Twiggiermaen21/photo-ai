import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Photo, PipelineState, ReviewFilter, Stats } from "../api/types";
import { Print } from "../components/Print";
import { StageCard } from "../components/StageCard";
import { Viewer } from "../components/Viewer";
import { Button, Modal, Notice, useToast } from "../components/ui";
import { CATEGORY_LABEL, count, fileName, num, reviewNote } from "../lib/format";
import { usePolling, useToastsAbove } from "../lib/hooks";

const PAGE = 120;

const FILTERS: { key: ReviewFilter; label: string }[] = [
  { key: "all", label: "Wszystko" },
  { key: "SCREENSHOT_CHAT", label: "Zrzuty czatów" },
  { key: "DOCUMENT_NOTE", label: "Kartki i paragony" },
  { key: "MEME_OTHER", label: "Memy i grafiki" },
  { key: "DUPLICATE", label: "Powtórzenia" },
  { key: "UNREADABLE", label: "Nieczytelne" },
  { key: "RECHECK", label: "Z drugiego przeglądu" },
];

/** Zakładka 4 otwiera poczekalnię od razu z filtrem „Z drugiego przeglądu”. */
export const REVIEW_FILTER_KEY = "photo-ai.reviewFilter";

function initialFilter(): ReviewFilter {
  const saved = sessionStorage.getItem(REVIEW_FILTER_KEY);
  sessionStorage.removeItem(REVIEW_FILTER_KEY);
  return FILTERS.some((f) => f.key === saved) ? (saved as ReviewFilter) : "all";
}

function caption(p: Photo) {
  const why =
    p.status === "DUPLICATE"
      ? p.duplicate_kind === "EXACT"
        ? "Identyczna kopia innego pliku"
        : `Prawie takie samo jak inne zdjęcie (różnica ${p.phash_distance ?? "?"})`
      : p.status === "NEW" && p.error
        ? p.error
        : p.category
          ? `${CATEGORY_LABEL[p.category]}${p.category_reason ? `: ${p.category_reason}` : ""}`
          : null;
  return (
    <>
      <span className="block truncate font-semibold text-ink" title={p.path_in_archive}>
        {fileName(p.path_in_archive)}
      </span>
      {why && <span className="line-clamp-2">{why}</span>}
    </>
  );
}

interface Props {
  stats: Stats | null;
  pipeline: PipelineState | null;
  openPhoto: (id: number) => void;
  refresh: () => void;
}

/** Zakładka 2: model odsiewa zrzuty, kartki i memy; użytkownik decyduje, co usunąć na dobre. */
export function Cleanup({ stats, pipeline, openPhoto, refresh }: Props) {
  const toast = useToast();
  const [filter, setFilter] = useState<ReviewFilter>(initialFilter);
  const [items, setItems] = useState<Photo[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const barRef = useRef<HTMLDivElement>(null);
  useToastsAbove(barRef, total > 0);
  const [busy, setBusy] = useState(false);
  const [viewer, setViewer] = useState<number | null>(null);
  const counts = usePolling(api.reviewCounts, 3000);
  const request = useRef(0);
  const loadingRef = useRef(false);

  const load = useCallback(
    async (offset = 0) => {
      const id = ++request.current;
      setLoading(true);
      loadingRef.current = true;
      try {
        const page = await api.review({ filter, limit: PAGE, offset });
        if (id !== request.current) return;
        setItems((prev) => (offset ? [...prev, ...page.items] : page.items));
        setTotal(page.total);
        setError(null);
      } catch (e) {
        if (id === request.current) setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (id === request.current) {
          setLoading(false);
          loadingRef.current = false;
        }
      }
    },
    [filter],
  );

  useEffect(() => {
    setSelected(new Set());
    setViewer(null);
    load(0);
  }, [load]);

  const loadMore = useCallback(() => {
    if (!loadingRef.current) load(items.length);
  }, [load, items.length]);

  const toggle = (p: Photo) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(p.id)) next.delete(p.id);
      else next.add(p.id);
      return next;
    });

  const afterChange = async () => {
    setSelected(new Set());
    await Promise.all([load(0), counts.refresh()]);
    refresh();
  };

  const keep = async (ids: number[]) => {
    setBusy(true);
    try {
      const r = await api.keep(ids);
      toast(`Zachowano ${count(r.changed, "plik", "pliki", "plików")}. Wracają do folderu Zdjecia i przejdą rozpoznanie w zakładce 3.`);
      await afterChange();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  /** Jeden plik (z siatki albo przeglądarki): bez przeładowania listy, żeby nie zgubić miejsca. */
  const keepOne = async (p: Photo) => {
    try {
      await api.keep([p.id]);
      setItems((prev) => prev.filter((x) => x.id !== p.id));
      setTotal((t) => Math.max(0, t - 1));
      setSelected((s) => {
        if (!s.has(p.id)) return s;
        const next = new Set(s);
        next.delete(p.id);
        return next;
      });
      toast(`Zachowano ${fileName(p.path_in_archive)}. Wraca do folderu Zdjecia.`);
      counts.refresh();
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      const r = await api.deletePermanently([...selected]);
      setConfirming(false);
      const failed = r.failed.length ? ` Nie udało się usunąć ${count(r.failed.length, "pliku", "plików", "plików")}: ${r.failed[0].reason}` : "";
      toast(`Usunięto trwale ${count(r.changed, "plik", "pliki", "plików")}.${failed}`, r.failed.length ? "error" : "info");
      await afterChange();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const selectAll = async () => {
    try {
      setSelected(new Set((await api.reviewIds(filter)).ids));
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    }
  };

  const triage = pipeline?.stages.find((s) => s.name === "triage");
  const triaged = stats ? Object.values(stats.categories).reduce((a, b) => a + b, 0) : 0;
  const fresh = counts.data ? counts.data[filter] - total : 0;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <p className="max-w-[62ch] text-lg leading-snug">
          Szybki model przegląda każde zdjęcie i odkłada do kosza zrzuty czatów, zdjęcia kartek, paragonów i pustych stron
          oraz memy. Nic nie znika samo: przejrzyj poczekalnię, zachowaj pomyłki, resztę usuń.
        </p>
        <StageCard
          title="Odsiew śmieci"
          stage={triage}
          paused={!!pipeline?.paused}
          queueLabel="Czeka na odsiew"
          progress={triage?.queue ? { value: triaged, max: triaged + triage.queue } : null}
          details={pipeline ? `Model ${pipeline.triage_ai.model} na ${pipeline.triage_ai.base_url.replace(/^https?:\/\//, "")}` : null}
        />
      </div>

      {stats && stats.triage_failed > 0 && (
        <Notice>
          {count(stats.triage_failed, "plik nie został sklasyfikowany", "pliki nie zostały sklasyfikowane", "plików nie zostało sklasyfikowanych")}, bo model
          zwracał niepoprawną odpowiedź.{" "}
          <button
            type="button"
            className="font-semibold text-ink underline underline-offset-4"
            onClick={async () => {
              try {
                toast(`Ponownie w kolejce: ${num((await api.retryFailedTriage()).requeued)}.`);
                refresh();
              } catch (e) {
                toast(e instanceof Error ? e.message : String(e), "error");
              }
            }}
          >
            Spróbuj ponownie
          </button>
        </Notice>
      )}

      <section aria-labelledby="review-title">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="review-title" className="text-xl font-bold font-stretch-[108%]">
            Poczekalnia do usunięcia
          </h2>
          {fresh > 0 && (
            <Button variant="quiet" onClick={() => load(0)}>
              Pokaż nowe pliki ({num(fresh)})
            </Button>
          )}
        </div>

        <div role="tablist" aria-label="Rodzaj plików" className="mt-3 flex flex-wrap gap-1.5">
          {FILTERS.map((f) => {
            const n = counts.data?.[f.key];
            const active = filter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setFilter(f.key)}
                className={`rounded-full border px-3 py-1 text-sm transition-colors ${active ? "border-ink bg-ink text-sheet" : "border-line bg-sheet text-ink hover:border-ink/50"}`}
              >
                {f.label}
                {n !== undefined && <span className={`ml-1.5 tabular-nums ${active ? "text-sheet/70" : "text-ink-soft"}`}>{num(n)}</span>}
              </button>
            );
          })}
        </div>

        {error && (
          <div className="mt-4">
            <Notice tone="error">{error}</Notice>
          </div>
        )}

        {!loading && !error && items.length === 0 && (
          <p className="mt-10 mb-6 max-w-[50ch] text-ink-soft">
            {filter === "all"
              ? "Poczekalnia jest pusta. Gdy model znajdzie zrzuty ekranu, kartki albo powtórzenia, pojawią się tutaj."
              : "W tej grupie nie ma żadnych plików."}
          </p>
        )}

        {items.length > 0 && (
          <>
            <p className="mt-4 text-sm text-ink-soft">
              Kliknij odbitkę, żeby zaznaczyć ją do usunięcia, albo{" "}
              <button type="button" className="font-semibold text-ink underline underline-offset-4" onClick={() => setViewer(0)}>
                przeglądaj na pełnym ekranie
              </button>
              . Pokazano {num(items.length)} z {num(total)}.
            </p>
            <ul className="mt-3 grid grid-cols-[repeat(auto-fill,minmax(10.5rem,1fr))] gap-x-5 gap-y-7">
              {items.map((p, i) => {
                const isSelected = selected.has(p.id);
                return (
                  <li key={p.id}>
                    <Print
                      photo={p}
                      selected={isSelected}
                      mark={isSelected ? "reject" : null}
                      drawMark
                      note={reviewNote(p)}
                      onClick={toggle}
                      caption={caption(p)}
                      footer={
                        <div className="flex gap-3 text-xs">
                          <button type="button" className="font-semibold text-ok hover:underline" disabled={busy} onClick={() => keepOne(p)}>
                            Zachowaj
                          </button>
                          <button type="button" className="text-ink-soft hover:text-ink hover:underline" onClick={() => setViewer(i)}>
                            Powiększ
                          </button>
                        </div>
                      }
                    />
                  </li>
                );
              })}
            </ul>
            {items.length < total && (
              <div className="mt-8 flex justify-center">
                <Button disabled={loading} onClick={() => load(items.length)}>
                  Pokaż kolejne {num(Math.min(PAGE, total - items.length))}
                </Button>
              </div>
            )}
          </>
        )}
      </section>

      {total > 0 && (
        <div ref={barRef} className="sticky bottom-0 z-20 -mx-4 border-t border-line bg-table/95 px-4 py-3 backdrop-blur sm:-mx-6 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <p className="mr-auto text-sm">
              {selected.size ? (
                <>
                  Zaznaczono <span className="font-bold tabular-nums">{num(selected.size)}</span>
                </>
              ) : (
                <span className="text-ink-soft">Nic nie zaznaczono</span>
              )}
            </p>
            <Button variant="quiet" onClick={selectAll}>
              Zaznacz wszystkie ({num(counts.data?.[filter] ?? total)})
            </Button>
            {selected.size > 0 && (
              <>
                <Button variant="quiet" onClick={() => setSelected(new Set())}>
                  Wyczyść
                </Button>
                <Button disabled={busy} onClick={() => keep([...selected])}>
                  Zachowaj zaznaczone
                </Button>
              </>
            )}
            <Button variant="danger" disabled={!selected.size || busy} onClick={() => setConfirming(true)}>
              Zatwierdź i usuń zaznaczone trwale
            </Button>
          </div>
        </div>
      )}

      {viewer !== null && items.length > 0 && (
        <Viewer
          items={items}
          index={viewer}
          total={total}
          onIndex={setViewer}
          onClose={() => setViewer(null)}
          onLoadMore={loadMore}
          onDetails={openPhoto}
          review={{ selected, toggle, keep: keepOne }}
        />
      )}

      {confirming && (
        <Modal
          title={`Usunąć trwale ${count(selected.size, "plik", "pliki", "plików")}?`}
          onClose={() => !busy && setConfirming(false)}
          actions={
            <>
              <Button disabled={busy} onClick={() => setConfirming(false)}>
                Anuluj
              </Button>
              <Button variant="danger" disabled={busy} onClick={remove}>
                {busy ? "Usuwam…" : `Usuń ${count(selected.size, "plik", "pliki", "plików")}`}
              </Button>
            </>
          }
        >
          <p>Pliki zostaną skasowane z folderu wyników i nie da się ich przywrócić z kosza systemu.</p>
          <p className="mt-2">Oryginalne archiwa ZIP zostają bez zmian.</p>
        </Modal>
      )}
    </div>
  );
}
