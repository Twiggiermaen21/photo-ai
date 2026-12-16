import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Photo } from "../api/types";
import { CATEGORY_LABEL, bytes, count, dateTime, fileName, fromLocal, num, resolution } from "../lib/format";
import { loadThumb } from "../lib/thumbs";
import { Mark } from "./Mark";
import { useThumb } from "./Print";

const BIG = 2048;
const MEDIUM = 1280;

/** Najlepszy dostępny podgląd: od razu 1280 (zwykle już w pamięci), potem 2048. */
function useBestImage(id: number) {
  const medium = useThumb(id, MEDIUM);
  const big = useThumb(id, BIG);
  if (big) return big;
  if (big === null && medium === null) return null;
  return medium;
}

export interface ReviewActions {
  selected: Set<number>;
  toggle: (photo: Photo) => void;
  /** „Zachowaj” – tylko w poczekalni. */
  keep?: (photo: Photo) => Promise<void>;
  /** Nazwa przycisku, którym na koniec usuwa się zaznaczone. */
  confirmLabel?: string;
}

interface Props {
  items: Photo[];
  index: number;
  total: number;
  onIndex: (index: number) => void;
  onClose: () => void;
  onLoadMore?: () => void;
  onDetails?: (id: number) => void;
  /** Tryb poczekalni: zaznaczanie do usunięcia i „Zachowaj”. */
  review?: ReviewActions;
}

function describe(p: Photo): string | null {
  if (p.status === "DUPLICATE") {
    return p.duplicate_kind === "EXACT" ? "Identyczna kopia innego zdjęcia" : `Prawie takie samo jak inne zdjęcie (różnica ${p.phash_distance ?? "?"})`;
  }
  if (p.status === "NEW" && p.error) return `Nieczytelny plik: ${p.error}`;
  if (p.status === "TRASH_CANDIDATE" && p.category) {
    const sure = p.category_confidence !== null ? `, pewność ${Math.round(p.category_confidence * 100)}%` : "";
    return `${CATEGORY_LABEL[p.category]}${sure}${p.category_reason ? `: ${p.category_reason}` : ""}`;
  }
  return null;
}

function facts(p: Photo): string {
  const parts = [
    p.taken_at ? dateTime(fromLocal(p.taken_at)) : "bez daty",
    p.location_name || p.scene,
    p.faces_count ? count(p.faces_count, "twarz", "twarze", "twarzy") : null,
    resolution(p),
    bytes(p.file_size),
  ];
  return parts.filter(Boolean).join(", ");
}

function Picture({ photo, zoomed, onZoom, overlay }: { photo: Photo; zoomed: boolean; onZoom: (point: { x: number; y: number } | null) => void; overlay?: ReactNode }) {
  const url = useBestImage(photo.id);
  if (url === null) return <p className="text-ink/70">Tego pliku nie da się wyświetlić w przeglądarce.</p>;
  if (!url) return <div className="h-[40vh] w-[50vw] max-w-full animate-pulse rounded-sm bg-field/5" />;
  return (
    <div className={`relative ${zoomed ? "" : "max-h-full max-w-full"}`}>
      <img
        src={url}
        alt={fileName(photo.path_in_archive)}
        draggable={false}
        onClick={(e) => {
          if (zoomed) return onZoom(null);
          const r = e.currentTarget.getBoundingClientRect();
          onZoom({ x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height });
        }}
        className={
          zoomed
            ? "block max-w-none cursor-zoom-out select-none"
            : "block max-h-[100cqh] max-w-[100cqw] cursor-zoom-in object-contain select-none"
        }
      />
      {overlay}
    </div>
  );
}

/** Przeglądarka pełnoekranowa: strzałki/gesty, powiększenie, w poczekalni decyzje bez wychodzenia. */
export function Viewer({ items, index, total, onIndex, onClose, onLoadMore, onDetails, review }: Props) {
  const photo = items[Math.min(index, items.length - 1)];
  const [zoom, setZoom] = useState<{ x: number; y: number } | null>(null);
  const [compare, setCompare] = useState<Photo | null>(null);
  const [comparing, setComparing] = useState(false);
  const [busy, setBusy] = useState(false);
  const stage = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const touch = useRef<{ x: number; y: number } | null>(null);

  const go = useCallback(
    (delta: number) => {
      const next = index + delta;
      if (next < 0 || next >= items.length) return;
      onIndex(next);
    },
    [index, items.length, onIndex],
  );

  // nowe zdjęcie: bez powiększenia, bez porównania
  useEffect(() => {
    setZoom(null);
    setComparing(false);
    setCompare(null);
  }, [photo?.id]);

  // gdy lista się skończyła (np. ostatnie zachowane) – zamknij; gdy indeks wypadł poza – cofnij
  useEffect(() => {
    if (!items.length) onClose();
    else if (index >= items.length) onIndex(items.length - 1);
  }, [items.length, index, onClose, onIndex]);

  // doczytaj kolejną stronę listy i podglądy sąsiadów
  useEffect(() => {
    if (onLoadMore && index >= items.length - 3 && items.length < total) onLoadMore();
    for (const d of [1, -1, 2]) {
      const p = items[index + d];
      if (p) loadThumb(p.id, BIG);
    }
  }, [index, items, total, onLoadMore]);

  // powiększenie: przewiń tak, by kliknięty punkt był na środku
  useLayoutEffect(() => {
    const el = stage.current;
    const img = el?.querySelector("img");
    if (!el || !img || !zoom) return;
    const center = () => {
      el.scrollLeft = zoom.x * img.scrollWidth - el.clientWidth / 2;
      el.scrollTop = zoom.y * img.scrollHeight - el.clientHeight / 2;
    };
    if (img.complete) center();
    else img.addEventListener("load", center, { once: true });
  }, [zoom]);

  const isDuplicate = photo?.status === "DUPLICATE" && photo.duplicate_of_id !== null;
  const toggleCompare = useCallback(async () => {
    if (!photo || photo.duplicate_of_id === null) return;
    if (comparing) return setComparing(false);
    setComparing(true);
    if (compare?.id !== photo.duplicate_of_id) {
      try {
        setCompare(await api.photo(photo.duplicate_of_id));
      } catch {
        setComparing(false);
      }
    }
  }, [photo, comparing, compare]);

  const keep = useCallback(async () => {
    if (!review?.keep || !photo || busy) return;
    setBusy(true);
    try {
      await review.keep(photo); // lista się skraca – pod tym samym indeksem pojawia się następne
    } finally {
      setBusy(false);
    }
  }, [review, photo, busy]);

  useEffect(() => {
    closeRef.current?.focus();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const key = e.key.toLowerCase();
      if (key === "escape") {
        if (zoom) setZoom(null);
        else onClose();
      } else if (key === "arrowright") go(1);
      else if (key === "arrowleft") go(-1);
      else if (key === "i" && onDetails && photo) onDetails(photo.id);
      else if (key === "c" && isDuplicate) toggleCompare();
      else if (review && key === "x" && photo) review.toggle(photo);
      else if (review?.keep && key === "z") keep();
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, onClose, onDetails, photo, review, keep, isDuplicate, toggleCompare, zoom]);

  if (!photo) return null;
  const selected = review?.selected.has(photo.id) ?? false;
  const why = describe(photo);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Przeglądarka zdjęć: ${fileName(photo.path_in_archive)}`}
      className="fixed inset-0 z-50 flex flex-col bg-[#0d0e0f] text-ink"
      onTouchStart={(e) => (touch.current = { x: e.touches[0].clientX, y: e.touches[0].clientY })}
      onTouchEnd={(e) => {
        const start = touch.current;
        touch.current = null;
        if (!start || zoom) return;
        const dx = e.changedTouches[0].clientX - start.x;
        const dy = e.changedTouches[0].clientY - start.y;
        if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
      }}
    >
      <header className="flex items-center gap-3 px-4 py-2.5 sm:px-6">
        <p className="shrink-0 text-sm tabular-nums text-ink/70">
          {num(index + 1)} z {num(total)}
        </p>
        <p className="min-w-0 flex-1 truncate text-sm font-semibold" title={photo.path_in_archive}>
          {fileName(photo.path_in_archive)}
        </p>
        {isDuplicate && (
          <button type="button" onClick={toggleCompare} aria-pressed={comparing} className={`rounded-lg border px-3 py-1 text-sm ${comparing ? "border-ink bg-ink text-table-deep" : "border-ink/30 hover:border-ink/70"}`}>
            Porównaj z zachowanym
          </button>
        )}
        {onDetails && (
          <button type="button" onClick={() => onDetails(photo.id)} className="rounded-lg border border-ink/30 px-3 py-1 text-sm hover:border-ink/70">
            Szczegóły
          </button>
        )}
        <button ref={closeRef} type="button" onClick={onClose} className="rounded-lg border border-ink/30 px-3 py-1 text-sm hover:border-ink/70">
          Zamknij
        </button>
      </header>

      <div className="relative min-h-0 flex-1">
        <div
          ref={stage}
          // container-type: size – obraz mieści się w wolnym miejscu między paskami (cqh/cqw), niezależnie od ich wysokości
          className={`absolute inset-0 [container-type:size] ${zoom ? "overflow-auto" : "flex items-center justify-center gap-6 px-4 py-2 sm:px-16"}`}
        >
          {comparing && compare && !zoom ? (
            <div className="grid h-full w-full grid-cols-2 items-center gap-6">
              {[
                { p: photo, label: "Do usunięcia", tone: "text-[#ff8a96]" },
                { p: compare, label: "Zostaje", tone: "text-[#9fd6b8]" },
              ].map(({ p, label, tone }) => (
                <figure key={p.id} className="flex h-full min-w-0 flex-col items-center justify-center gap-2">
                  <div className="flex min-h-0 w-full flex-1 items-center justify-center [&_img]:max-h-[calc(100cqh-4rem)] [&_img]:max-w-full">
                    <Picture photo={p} zoomed={false} onZoom={() => {}} />
                  </div>
                  <figcaption className="text-center text-sm">
                    <span className={`font-semibold ${tone}`}>{label}</span>
                    <span className="block text-ink/70">{[resolution(p), bytes(p.file_size), p.taken_at ? "z datą" : "bez daty"].filter(Boolean).join(", ")}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
          ) : (
            <Picture
              photo={photo}
              zoomed={!!zoom}
              onZoom={setZoom}
              overlay={selected && !zoom ? <Mark kind="reject" draw /> : null}
            />
          )}
        </div>

        {!zoom && (
          <>
            <button
              type="button"
              aria-label="Poprzednie zdjęcie"
              disabled={index === 0}
              onClick={() => go(-1)}
              className="absolute inset-y-0 left-0 hidden w-14 items-center justify-center text-4xl text-ink/60 hover:bg-field/5 hover:text-ink disabled:invisible sm:flex"
            >
              ‹
            </button>
            <button
              type="button"
              aria-label="Następne zdjęcie"
              disabled={index >= items.length - 1}
              onClick={() => go(1)}
              className="absolute inset-y-0 right-0 hidden w-14 items-center justify-center text-4xl text-ink/60 hover:bg-field/5 hover:text-ink disabled:invisible sm:flex"
            >
              ›
            </button>
          </>
        )}
      </div>

      <footer className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 sm:px-6">
        <div className="min-w-0 flex-1 text-sm">
          {why && <p className="font-semibold">{why}</p>}
          <p className="truncate text-ink/70">{facts(photo)}</p>
        </div>
        {review ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="mr-2 text-sm tabular-nums text-ink/70">do usunięcia: {num(review.selected.size)}</span>
            {review.keep && (
              <button type="button" disabled={busy} onClick={keep} className="rounded-lg border border-[#9fd6b8]/60 px-3.5 py-1.5 text-sm font-semibold text-[#9fd6b8] hover:bg-[#9fd6b8]/10 disabled:opacity-40">
                Zachowaj <kbd className="ml-1 text-xs opacity-60">Z</kbd>
              </button>
            )}
            <button
              type="button"
              aria-pressed={selected}
              onClick={() => review.toggle(photo)}
              className={`rounded-lg border px-3.5 py-1.5 text-sm font-semibold ${selected ? "border-marker-strong bg-marker-strong text-white" : "border-[#ff8a96]/60 text-[#ff8a96] hover:bg-marker/20"}`}
            >
              {selected ? "Zaznaczone do usunięcia" : "Do usunięcia"} <kbd className="ml-1 text-xs opacity-60">X</kbd>
            </button>
          </div>
        ) : null}
        <p className="hidden w-full text-xs text-ink/50 lg:block">
          ← → kolejne zdjęcie, kliknięcie powiększa{review?.keep ? ", Z zachowuje" : ""}{review ? ", X zaznacza do usunięcia" : ""}
          {isDuplicate ? ", C porównuje" : ""}
          {onDetails ? ", I szczegóły" : ""}, Esc zamyka.{review ? ` Zaznaczone usuwasz po zamknięciu przyciskiem „${review.confirmLabel ?? "Zatwierdź i usuń zaznaczone trwale"}”.` : ""}
        </p>
      </footer>
    </div>
  );
}
