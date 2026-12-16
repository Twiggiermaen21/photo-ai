import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Photo, PhotoStatus } from "../api/types";
import { Print } from "../components/Print";
import { Viewer } from "../components/Viewer";
import { Button, Modal, Notice, useToast } from "../components/ui";
import { count, date, fileName, fromLocal, num } from "../lib/format";
import { usePolling, useToastsAbove } from "../lib/hooks";

const PAGE = 96;
const GOOD: readonly PhotoStatus[] = ["PHOTO", "KEPT", "ANALYZED"];
const CONFIRM_LABEL = "Usuń zaznaczone";

/** null = wszystkie lata, "none" = bez daty */
type YearFilter = number | "none" | null;

interface Props {
  openPhoto: (id: number) => void;
  refresh: () => void;
}

/** Zakładka 7: wszystkie dobre zdjęcia – oglądanie i usuwanie wybranych. */
export function Library({ openPhoto, refresh }: Props) {
  const toast = useToast();
  const summary = usePolling(api.library, 15000);
  const persons = usePolling(api.persons, 30000);
  const [year, setYear] = useState<YearFilter>(null);
  const [personId, setPersonId] = useState<number | null>(null);
  const [newestFirst, setNewestFirst] = useState(true);
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [viewer, setViewer] = useState<number | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const request = useRef(0);
  const loadingRef = useRef(false);
  const barRef = useRef<HTMLDivElement>(null);
  useToastsAbove(barRef, selecting || selected.size > 0);

  const load = useCallback(
    async (offset = 0) => {
      const id = ++request.current;
      setLoading(true);
      loadingRef.current = true;
      try {
        const page = await api.photos({
          status: GOOD,
          person_id: personId,
          year: typeof year === "number" ? year : null,
          undated: year === "none" ? true : null,
          sort: newestFirst ? "taken_desc" : "taken",
          limit: PAGE,
          offset,
        });
        if (id !== request.current) return;
        setPhotos((prev) => (offset ? [...prev, ...page.items] : page.items));
        setTotal(page.total);
      } catch (e) {
        if (id === request.current) toast(e instanceof Error ? e.message : String(e), "error");
      } finally {
        if (id === request.current) {
          setLoading(false);
          loadingRef.current = false;
        }
      }
    },
    [personId, year, newestFirst, toast],
  );

  useEffect(() => {
    setViewer(null);
    load(0);
  }, [load]);

  const loadMore = useCallback(() => {
    if (!loadingRef.current) load(photos.length);
  }, [load, photos.length]);

  const toggle = useCallback((p: Photo) => {
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(p.id)) next.delete(p.id);
      else next.add(p.id);
      return next;
    });
  }, []);

  const remove = async () => {
    setBusy(true);
    try {
      const r = await api.deleteFromLibrary([...selected]);
      const gone = new Set([...selected].filter((id) => !r.failed.some((f) => f.id === id)));
      setPhotos((items) => items.filter((p) => !gone.has(p.id)));
      setTotal((n) => n - r.changed);
      setSelected(new Set(r.failed.map((f) => f.id)));
      setConfirming(false);
      setViewer(null);
      const parts = [`Usunięto ${count(r.changed, "zdjęcie", "zdjęcia", "zdjęć")}.`];
      if (r.duplicates_left)
        parts.push(`${count(r.duplicates_left, "powtórzenie tych zdjęć czeka", "powtórzenia tych zdjęć czekają", "powtórzeń tych zdjęć czeka")} w poczekalni (zakładka 2).`);
      if (r.failed.length) parts.push(`Nie udało się usunąć ${num(r.failed.length)}: ${r.failed[0].reason}`);
      toast(parts.join(" "), r.failed.length ? "error" : "info");
      summary.refresh();
      persons.refresh();
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const years = summary.data?.years ?? [];
  const personList = persons.data ?? [];
  const chip = (active: boolean) =>
    `rounded-lg border px-3 py-1.5 text-sm font-semibold transition-colors ${active ? "border-ink bg-ink text-table-deep" : "border-line bg-field text-ink hover:border-ink/40"}`;
  const chipCount = (active: boolean) => `ml-1.5 font-normal tabular-nums ${active ? "text-table-deep/70" : "text-ink-soft"}`;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <p className="max-w-[62ch] text-lg leading-snug">
          Wszystkie dobre zdjęcia z folderu wyników. Kliknij zdjęcie, żeby je obejrzeć. Żeby się czegoś pozbyć, włącz
          wybieranie, zaznacz zdjęcia i usuń je – znikną z folderów Zdjecia i Posortowane (także z folderów osób).
        </p>
        <Button
          variant={selecting ? "primary" : "secondary"}
          aria-pressed={selecting}
          onClick={() => {
            setSelecting((v) => !v);
            if (selecting) setSelected(new Set());
          }}
        >
          {selecting ? "Zakończ wybieranie" : "Wybieraj do usunięcia"}
        </Button>
      </div>

      <div className="space-y-3">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Rok">
          <button type="button" className={chip(year === null)} aria-pressed={year === null} onClick={() => setYear(null)}>
            Wszystkie<span className={chipCount(year === null)}>{num(summary.data?.total ?? 0)}</span>
          </button>
          {years.map((y) => {
            const key: YearFilter = y.year ?? "none";
            const active = year === key;
            return (
              <button key={String(key)} type="button" className={chip(active)} aria-pressed={active} onClick={() => setYear(key)}>
                {y.year ?? "Bez daty"}
                <span className={chipCount(active)}>{num(y.photos)}</span>
              </button>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {personList.length > 0 && (
            <select
              value={personId ?? ""}
              onChange={(e) => setPersonId(e.target.value ? Number(e.target.value) : null)}
              className="rounded-lg border border-line bg-field px-2.5 py-1.5 text-sm"
              aria-label="Osoba"
            >
              <option value="">Wszystkie osoby</option>
              {personList.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name || p.folder_name.replace("_", " ")}
                </option>
              ))}
            </select>
          )}
          <select
            value={newestFirst ? "new" : "old"}
            onChange={(e) => setNewestFirst(e.target.value === "new")}
            className="rounded-lg border border-line bg-field px-2.5 py-1.5 text-sm"
            aria-label="Kolejność"
          >
            <option value="new">Najnowsze najpierw</option>
            <option value="old">Najstarsze najpierw</option>
          </select>
          <span className="text-sm tabular-nums text-ink-soft">{count(total, "zdjęcie", "zdjęcia", "zdjęć")}</span>
        </div>
      </div>

      {!loading && photos.length === 0 ? (
        <div className="max-w-[60ch]">
          <Notice>
            {summary.data?.total
              ? "W tym widoku nie ma zdjęć."
              : "Biblioteka jest pusta. Dobre zdjęcia pojawią się tu po rozpakowaniu archiwów (zakładka 1) i odsiewie śmieci (zakładka 2)."}
          </Notice>
        </div>
      ) : (
        <ul className="grid grid-cols-[repeat(auto-fill,minmax(10.5rem,1fr))] gap-x-5 gap-y-7">
          {photos.map((p, i) => {
            const isSelected = selected.has(p.id);
            return (
              <li key={p.id}>
                <Print
                  photo={p}
                  selected={selecting ? isSelected : undefined}
                  mark={isSelected ? "reject" : null}
                  drawMark
                  onClick={selecting ? toggle : () => setViewer(i)}
                  caption={
                    <>
                      <span className="block font-semibold text-ink">{p.taken_at ? date(fromLocal(p.taken_at)) : "bez daty"}</span>
                      <span className="block truncate" title={p.path_in_archive}>
                        {p.location_name || p.scene_description || fileName(p.path_in_archive)}
                      </span>
                    </>
                  }
                  footer={
                    selecting ? (
                      <button type="button" className="text-xs text-ink-soft hover:text-ink hover:underline" onClick={() => setViewer(i)}>
                        Powiększ
                      </button>
                    ) : null
                  }
                />
              </li>
            );
          })}
        </ul>
      )}
      {photos.length < total && (
        <div className="flex justify-center">
          <Button disabled={loading} onClick={() => load(photos.length)}>
            Pokaż kolejne {num(Math.min(PAGE, total - photos.length))}
          </Button>
        </div>
      )}

      {(selecting || selected.size > 0) && (
        <div ref={barRef} className="sticky bottom-0 z-20 -mx-4 border-t border-line bg-table/95 px-4 py-3 backdrop-blur sm:-mx-6 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <p className="mr-auto text-sm">
              {selected.size ? (
                <>
                  Zaznaczono <span className="font-bold tabular-nums">{num(selected.size)}</span>
                </>
              ) : (
                <span className="text-ink-soft">Kliknij zdjęcia, które chcesz usunąć</span>
              )}
            </p>
            {selected.size > 0 && (
              <Button variant="quiet" onClick={() => setSelected(new Set())}>
                Wyczyść
              </Button>
            )}
            <Button
              variant="quiet"
              disabled={photos.every((p) => selected.has(p.id))}
              onClick={() => setSelected((s) => new Set([...s, ...photos.map((p) => p.id)]))}
            >
              Zaznacz widoczne ({num(photos.length)})
            </Button>
            <Button variant="danger" disabled={!selected.size || busy} onClick={() => setConfirming(true)}>
              {CONFIRM_LABEL}
            </Button>
          </div>
        </div>
      )}

      {viewer !== null && photos.length > 0 && (
        <Viewer
          items={photos}
          index={viewer}
          total={total}
          onIndex={setViewer}
          onClose={() => setViewer(null)}
          onLoadMore={loadMore}
          onDetails={openPhoto}
          review={{
            selected,
            toggle: (p) => {
              setSelecting(true);
              toggle(p);
            },
            confirmLabel: CONFIRM_LABEL,
          }}
        />
      )}

      {confirming && (
        <Modal
          title={`Usunąć trwale ${count(selected.size, "zdjęcie", "zdjęcia", "zdjęć")}?`}
          onClose={() => !busy && setConfirming(false)}
          actions={
            <>
              <Button disabled={busy} onClick={() => setConfirming(false)}>
                Anuluj
              </Button>
              <Button variant="danger" disabled={busy} onClick={remove}>
                {busy ? "Usuwam…" : `Usuń ${count(selected.size, "zdjęcie", "zdjęcia", "zdjęć")}`}
              </Button>
            </>
          }
        >
          <p>
            Zdjęcia zostaną skasowane z folderów Zdjecia i Posortowane (razem z folderami osób) i nie da się ich przywrócić z
            kosza systemu.
          </p>
          <p className="mt-2">Oryginalne archiwa ZIP zostają bez zmian.</p>
        </Modal>
      )}
    </div>
  );
}
