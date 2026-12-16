import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Archive, PhotoDetail } from "../api/types";
import {
  PHOTO_STATUS_LABEL,
  bytes,
  dateTime,
  duplicateNote,
  fileName,
  fromLocal,
  resolution,
} from "../lib/format";
import { Mark } from "./Mark";
import { Print, useThumb } from "./Print";

interface Props {
  photoId: number;
  archives: Map<number, Archive>;
  onNavigate: (id: number) => void;
  onClose: () => void;
}

/** Lupa: duży podgląd i komplet metadanych jednego zdjęcia. */
export function PhotoDrawer({ photoId, archives, onNavigate, onClose }: Props) {
  const [photo, setPhoto] = useState<PhotoDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const preview = useThumb(photoId, 1280);

  useEffect(() => {
    let alive = true;
    setPhoto(null);
    setError(null);
    api
      .photo(photoId)
      .then((p) => alive && setPhoto(p))
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [photoId]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previous?.focus?.();
    };
  }, [onClose]);

  const archive = photo ? archives.get(photo.archive_id) : undefined;
  const note = photo ? duplicateNote(photo) : null;

  return (
    <div className="drawer-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
        <header className="drawer__head">
          <h2 id="drawer-title">{photo ? fileName(photo.path_in_archive) : "Zdjęcie"}</h2>
          <button ref={closeRef} type="button" className="button button--quiet" onClick={onClose}>
            Zamknij
          </button>
        </header>

        <div className="drawer__preview">
          {preview ? (
            <div className="loupe">
              <img src={preview} alt={photo ? fileName(photo.path_in_archive) : ""} />
              {photo?.status === "DUPLICATE" && <Mark kind="reject" />}
            </div>
          ) : preview === null ? (
            <p className="muted">Tego pliku nie da się wyświetlić w przeglądarce.</p>
          ) : (
            <div className="loupe loupe--loading" />
          )}
          {note && <span className="marker-note marker-note--reject marker-note--large">{note}</span>}
        </div>

        {error && <p className="notice notice--error">{error}</p>}

        {photo && (
          <>
            {photo.duplicate_of_id !== null && (
              <p className="drawer__relation">
                Odłożone jako {photo.duplicate_kind === "EXACT" ? "identyczna kopia" : "podobne zdjęcie"}.{" "}
                <button type="button" className="link" onClick={() => onNavigate(photo.duplicate_of_id!)}>
                  Pokaż zdjęcie, które zostaje
                </button>
              </p>
            )}

            <dl className="facts">
              <dt>Status</dt>
              <dd>{PHOTO_STATUS_LABEL[photo.status]}</dd>
              <dt>Zrobione</dt>
              <dd>
                {photo.taken_at ? (
                  dateTime(fromLocal(photo.taken_at))
                ) : (
                  <span className="muted">
                    brak daty w EXIF
                    {photo.file_modified_at && `, plik z ${dateTime(fromLocal(photo.file_modified_at))}`}
                  </span>
                )}
              </dd>
              <dt>Aparat</dt>
              <dd>{[photo.camera_make, photo.camera_model].filter(Boolean).join(" ") || <span className="muted">nieznany</span>}</dd>
              <dt>Wymiary</dt>
              <dd>
                {resolution(photo) ?? "?"}, {bytes(photo.file_size)}
              </dd>
              <dt>Miejsce</dt>
              <dd>
                {photo.gps_latitude !== null && photo.gps_longitude !== null ? (
                  <a
                    href={`https://www.openstreetmap.org/?mlat=${photo.gps_latitude}&mlon=${photo.gps_longitude}#map=15/${photo.gps_latitude}/${photo.gps_longitude}`}
                    target="_blank"
                    rel="noreferrer noopener"
                  >
                    {photo.gps_latitude.toFixed(5)}, {photo.gps_longitude.toFixed(5)}
                  </a>
                ) : (
                  <span className="muted">brak GPS</span>
                )}
              </dd>
              <dt>Archiwum</dt>
              <dd title={archive?.path}>{archive ? fileName(archive.path) : `#${photo.archive_id}`}</dd>
              <dt>W archiwum</dt>
              <dd className="break">{photo.path_in_archive}</dd>
              <dt>Na dysku</dt>
              <dd className="break">{photo.current_path}</dd>
              <dt>SHA-256</dt>
              <dd className="break hash">{photo.sha256}</dd>
              <dt>pHash</dt>
              <dd className="hash">{photo.phash ?? <span className="muted">nie policzono</span>}</dd>
              {photo.error && (
                <>
                  <dt>Problem</dt>
                  <dd className="error-text">{photo.error}</dd>
                </>
              )}
            </dl>

            {photo.duplicates.length > 0 && (
              <section className="drawer__dups">
                <h3>
                  Odłożone kopie tego zdjęcia ({photo.duplicates.length})
                </h3>
                <div className="strip">
                  {photo.duplicates.map((d) => (
                    <Print key={d.id} photo={d} mark="reject" note={duplicateNote(d)} onOpen={onNavigate} />
                  ))}
                </div>
              </section>
            )}
          </>
        )}
      </aside>
    </div>
  );
}
