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
  note?: string | null;
  drawMark?: boolean;
  markDelay?: number;
  caption?: ReactNode;
  onOpen?: (id: number) => void;
}

/** Odbitka na stole: miniatura w białym passe-partout, opcjonalnie z adnotacją kredką. */
export function Print({ photo, mark, note, drawMark, markDelay, caption, onOpen }: PrintProps) {
  const { ref, inView } = useInView<HTMLButtonElement>();
  const url = useThumb(photo.id, 320, inView);
  const ratio = photo.width && photo.height ? photo.width / photo.height : 4 / 3;
  const name = fileName(photo.path_in_archive);

  return (
    <figure className="print-cell">
      <div className="print-slot">
        <button
          ref={ref}
          type="button"
          className={`print${ratio >= 1 ? " print--landscape" : " print--portrait"}${url === null ? " print--blank" : ""}`}
          style={{ aspectRatio: String(ratio) }}
          onClick={() => onOpen?.(photo.id)}
          aria-label={`Otwórz ${name}`}
        >
          {url ? (
            <img src={url} alt="" draggable={false} />
          ) : url === null ? (
            <span className="print__blank">brak podglądu</span>
          ) : null}
          {mark && <Mark kind={mark} draw={drawMark} delay={markDelay} />}
        </button>
        {note && <span className={`marker-note marker-note--${mark ?? "reject"}`}>{note}</span>}
      </div>
      {caption && <figcaption className="print-caption">{caption}</figcaption>}
    </figure>
  );
}
