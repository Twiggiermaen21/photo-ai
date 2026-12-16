import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Archive, PhotoDetail } from "../api/types";
import {
  CATEGORY_LABEL,
  PHOTO_STATUS_LABEL,
  bytes,
  dateTime,
  fileName,
  fromLocal,
  resolution,
  reviewNote,
} from "../lib/format";
import { Mark } from "./Mark";
import { Print, useThumb } from "./Print";
import { Button } from "./ui";

interface Props {
  photoId: number;
  archives: Map<number, Archive>;
  onNavigate: (id: number) => void;
  onClose: () => void;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-ink-soft">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

const muted = (text: string) => <span className="text-ink-soft">{text}</span>;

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
    // Faza przechwytywania + stopPropagation: panel bywa otwarty nad przeglądarką zdjęć
    // i to on ma dostać Esc/strzałki, a nie przeglądarka pod spodem.
    const onKey = (e: KeyboardEvent) => {
      e.stopPropagation();
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      previous?.focus?.();
    };
  }, [onClose]);

  const archive = photo ? archives.get(photo.archive_id) : undefined;
  const persons = photo ? [...new Set(photo.faces.map((f) => f.person_id).filter((p): p is number => p !== null))] : [];
  const inReview = photo && (photo.status === "DUPLICATE" || photo.status === "TRASH_CANDIDATE");

  return (
    <div className="fixed inset-0 z-[55] flex justify-end bg-ink/30" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-title"
        className="flex h-full w-full max-w-2xl flex-col overflow-y-auto bg-sheet shadow-[-20px_0_60px_-30px_rgb(31_36_39/0.6)]"
      >
        <header className="sticky top-0 z-10 flex items-center justify-between gap-4 border-b border-line bg-sheet px-6 py-3">
          <h2 id="drawer-title" className="truncate text-lg font-bold font-stretch-[108%]">
            {photo ? fileName(photo.path_in_archive) : "Zdjęcie"}
          </h2>
          <Button ref={closeRef} variant="secondary" onClick={onClose}>
            Zamknij
          </Button>
        </header>

        <div className="bg-table px-6 py-6">
          {preview ? (
            <div className="relative mx-auto w-fit bg-white p-2 shadow-sm">
              <img src={preview} alt={photo ? fileName(photo.path_in_archive) : ""} className="block max-h-[60vh] w-auto" />
              <div className="absolute inset-2">
                {photo?.faces.map((f) => (
                  <div
                    key={f.id}
                    className="absolute border-2 border-white/90 shadow-[0_0_0_1px_rgb(31_36_39/0.5)]"
                    style={{ left: `${f.x1 * 100}%`, top: `${f.y1 * 100}%`, width: `${(f.x2 - f.x1) * 100}%`, height: `${(f.y2 - f.y1) * 100}%` }}
                    title={f.person_id ? `Osoba ${f.person_id}` : "Twarz bez przypisanej osoby"}
                  >
                    {f.person_id && <span className="absolute -top-6 left-0 rounded-sm bg-ink px-1.5 text-xs text-sheet">Osoba {f.person_id}</span>}
                  </div>
                ))}
                {inReview && <Mark kind="reject" />}
              </div>
              {inReview && <span className="marker-note absolute -bottom-3 left-4 text-2xl">{reviewNote(photo)}</span>}
            </div>
          ) : preview === null ? (
            <p className="text-center text-ink-soft">Tego pliku nie da się wyświetlić w przeglądarce.</p>
          ) : (
            <div className="mx-auto aspect-[4/3] max-h-[60vh] w-full max-w-lg bg-table-deep" />
          )}
        </div>

        <div className="space-y-6 px-6 py-6">
          {error && <p className="text-marker">{error}</p>}
          {photo && (
            <>
              {photo.duplicate_of_id !== null && (
                <p>
                  {photo.duplicate_kind === "EXACT" ? "Identyczna kopia innego zdjęcia." : "Bardzo podobne do innego zdjęcia."}{" "}
                  <button type="button" className="font-semibold underline underline-offset-4" onClick={() => onNavigate(photo.duplicate_of_id!)}>
                    Pokaż zdjęcie, które zostaje
                  </button>
                </p>
              )}

              <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-2 text-sm">
                <Fact label="Status">
                  {PHOTO_STATUS_LABEL[photo.status]}
                  {photo.kept_by_user && " (uratowane z poczekalni)"}
                </Fact>
                {photo.category && (
                  <Fact label="Rodzaj (AI)">
                    {CATEGORY_LABEL[photo.category]}
                    {photo.category_confidence !== null && ` – pewność ${Math.round(photo.category_confidence * 100)}%`}
                    {photo.category_reason && <span className="block text-ink-soft">„{photo.category_reason}”</span>}
                  </Fact>
                )}
                <Fact label="Zrobione">
                  {photo.taken_at
                    ? dateTime(fromLocal(photo.taken_at))
                    : muted(`brak daty w EXIF${photo.file_modified_at ? `, plik z ${dateTime(fromLocal(photo.file_modified_at))}` : ""}`)}
                </Fact>
                <Fact label="Miejsce">
                  {photo.gps_latitude !== null && photo.gps_longitude !== null ? (
                    <a
                      className="underline underline-offset-4"
                      href={`https://www.openstreetmap.org/?mlat=${photo.gps_latitude}&mlon=${photo.gps_longitude}#map=15/${photo.gps_latitude}/${photo.gps_longitude}`}
                      target="_blank"
                      rel="noreferrer noopener"
                    >
                      {photo.location_name ?? `${photo.gps_latitude.toFixed(5)}, ${photo.gps_longitude.toFixed(5)}`}
                    </a>
                  ) : photo.scene ? (
                    <>
                      {photo.scene}
                      {photo.scene_description && <span className="block text-ink-soft">{photo.scene_description}</span>}
                    </>
                  ) : (
                    muted("brak GPS")
                  )}
                </Fact>
                <Fact label="Osoby">
                  {photo.faces_count === null
                    ? muted("jeszcze nie analizowano")
                    : photo.faces_count === 0
                      ? muted("brak twarzy")
                      : persons.length
                        ? persons.map((p) => `Osoba ${p}`).join(", ")
                        : `${photo.faces_count} (jeszcze bez przypisania)`}
                </Fact>
                <Fact label="Aparat">{[photo.camera_make, photo.camera_model].filter(Boolean).join(" ") || muted("nieznany")}</Fact>
                <Fact label="Wymiary">
                  {resolution(photo) ?? "?"}, {bytes(photo.file_size)}
                </Fact>
                <Fact label="Archiwum">{archive ? fileName(archive.path) : `#${photo.archive_id}`}</Fact>
                <Fact label="W archiwum">{photo.path_in_archive}</Fact>
                <Fact label="Plik na dysku">{photo.status === "DELETED" ? muted("usunięty") : photo.current_path}</Fact>
                {photo.sorted_path && <Fact label="Posortowane">{photo.sorted_path}</Fact>}
                <Fact label="SHA-256">
                  <span className="font-stretch-[85%]">{photo.sha256}</span>
                </Fact>
                {(photo.error || photo.ai_error) && <Fact label="Problem"><span className="text-marker">{photo.error ?? photo.ai_error}</span></Fact>}
              </dl>

              {photo.duplicates.length > 0 && (
                <section>
                  <h3 className="mb-3 font-bold">Odłożone kopie tego zdjęcia ({photo.duplicates.length})</h3>
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-4">
                    {photo.duplicates.map((d) => (
                      <Print key={d.id} photo={d} mark="reject" note={reviewNote(d)} onClick={(p) => onNavigate(p.id)} />
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
