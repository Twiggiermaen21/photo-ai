import type { ArchiveStatus, Photo, PhotoStatus } from "../api/types";

const numberFmt = new Intl.NumberFormat("pl-PL");
const dateTimeFmt = new Intl.DateTimeFormat("pl-PL", { dateStyle: "medium", timeStyle: "short" });
const dateFmt = new Intl.DateTimeFormat("pl-PL", { day: "numeric", month: "short", year: "numeric" });

export const num = (n: number) => numberFmt.format(n);

export function bytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${new Intl.NumberFormat("pl-PL", { maximumFractionDigits: v < 10 && i > 0 ? 1 : 0 }).format(v)} ${units[i]}`;
}

/** Czasy systemowe z backendu są w UTC bez strefy. */
export const fromUtc = (s: string) => new Date(s.endsWith("Z") ? s : `${s}Z`);
/** Daty EXIF to lokalny czas aparatu – pokazujemy je bez przeliczania. */
export const fromLocal = (s: string) => new Date(s);

export const dateTime = (d: Date) => dateTimeFmt.format(d);
export const date = (d: Date) => dateFmt.format(d);

export function plural(n: number, one: string, few: string, many: string): string {
  if (n === 1) return one;
  const mod10 = n % 10;
  const mod100 = n % 100;
  return mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? few : many;
}

export const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

export const PHOTO_STATUS_LABEL: Record<PhotoStatus, string> = {
  NEW: "Nowe",
  DUPLICATE: "Duplikat",
  TRASH_CANDIDATE: "Do kosza?",
  PHOTO_ANALYZED: "Przeanalizowane",
  KEPT: "Zachowane",
  DELETED: "Usunięte",
};

export const ARCHIVE_STATUS_LABEL: Record<ArchiveStatus, string> = {
  PENDING: "W kolejce",
  PROCESSING: "Przetwarzanie",
  DONE: "Gotowe",
  FAILED: "Błąd",
};

export function duplicateNote(p: Photo): string | null {
  if (p.status !== "DUPLICATE") return null;
  if (p.duplicate_kind === "EXACT") return "kopia 1:1";
  return `podobne (${p.phash_distance ?? "?"})`;
}

export function resolution(p: Photo): string | null {
  return p.width && p.height ? `${p.width}×${p.height}` : null;
}
