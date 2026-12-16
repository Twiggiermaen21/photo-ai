import { useEffect, useState, type ReactNode } from "react";
import type { Photo } from "../api/types";
import { fileName } from "../lib/format";
import { useInView } from "../lib/hooks";
import { cachedThumb, loadThumb } from "../lib/thumbs";
import { Mark, type MarkKind } from "./Mark";

/** Hook: blob URL podglądu (undefined = ładowanie, null = brak podglądu). */
export function useThumb(id: number, size: number, enabled = true) {
  const [url, setUrl] = useState<string | null | undefined>(() => cachedThumb(id, size));
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    setUrl(cachedThumb(id, size));
    loadThumb(id, size).then((u) => alive && setUrl(u));
    return () => {
      alive = false;
    };
  }, [id, size, enabled]);
  return url;
}

interface PrintProps {
  photo: Photo;
  mark?: MarkKind | null;
  drawMark?: boolean;
  note?: string | null;
  /** Tryb zaznaczania (poczekalnia): kliknięcie przełącza, zamiast otwierać. */
  selected?: boolean;
  onClick?: (photo: Photo) => void;
  /** Co robi kliknięcie w trybie zaznaczania, np. „Dodaj do druku”. */
  selectLabel?: string;
  caption?: ReactNode;
  footer?: ReactNode;
}

/** Odbitka na stole: miniatura w białym passe-partout, opcjonalnie ze śladem kredki. */
export function Print({ photo, mark, drawMark, note, selected, onClick, selectLabel = "Zaznacz do usunięcia", caption, footer }: PrintProps) {
  const { ref, inView } = useInView<HTMLButtonElement>();
  const url = useThumb(photo.id, 320, inView);
  const ratio = photo.width && photo.height ? photo.width / photo.height : 4 / 3;
  const name = fileName(photo.path_in_archive);
  const selectable = selected !== undefined;

  return (
    <figure className="flex min-w-0 flex-col">
      <div className="relative flex h-48 items-center justify-center">
        <button
          ref={ref}
          type="button"
          className={`print ${ratio >= 1 ? "print--landscape" : "print--portrait"}`}
          style={{ aspectRatio: String(ratio) }}
          onClick={() => onClick?.(photo)}
          aria-pressed={selectable ? selected : undefined}
          aria-label={selectable ? `${selected ? "Odznacz" : selectLabel}: ${name}` : `Otwórz ${name}`}
        >
          {url ? (
            <img src={url} alt="" draggable={false} />
          ) : url === null ? (
            <span className="flex h-full w-full items-center justify-center bg-table text-xs text-ink-soft">brak podglądu</span>
          ) : (
            <span className="block h-full w-full bg-table" />
          )}
          {mark && <Mark kind={mark} draw={drawMark} />}
        </button>
        {note && <span className="marker-note absolute -bottom-1 left-1">{note}</span>}
      </div>
      {caption && <figcaption className="mt-2 min-w-0 text-xs leading-snug text-ink-soft">{caption}</figcaption>}
      {footer && <div className="mt-1.5">{footer}</div>}
    </figure>
  );
}
