import { api } from "../api/client";
import type { Archive, ArchiveStatus } from "../api/types";
import { ARCHIVE_STATUS_LABEL, count, fileName } from "../lib/format";
import { Button, Panel, Progress, useToast } from "./ui";

const ORDER: Record<ArchiveStatus, number> = { PROCESSING: 0, PENDING: 1, FAILED: 2, DONE: 3 };

function skippedSummary(a: Archive): string | null {
  const entries = Object.entries(a.skipped_extensions);
  if (!entries.length) return null;
  return `Pominięto ${count(a.files_skipped, "plik", "pliki", "plików")}: ${entries.map(([ext, n]) => `${ext} ×${n}`).join(", ")}`;
}

/** Kolejka archiwów: bieżące, czekające (w kolejności), nieudane, gotowe. */
export function QueueList({ archives, onChanged }: { archives: Archive[]; onChanged: () => void }) {
  const toast = useToast();
  const sorted = [...archives].sort((a, b) => ORDER[a.status] - ORDER[b.status] || (a.status === "DONE" ? b.id - a.id : a.id - b.id));
  const pending = archives.filter((a) => a.status === "PENDING").length;

  const act = async (fn: () => Promise<unknown>, done: string) => {
    try {
      await fn();
      toast(done);
      onChanged();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    }
  };

  return (
    <Panel
      title="Kolejka archiwów"
      aside={<span className="text-sm text-ink-soft">{pending ? `czeka: ${pending}` : "nic nie czeka"}</span>}
    >
      {sorted.length === 0 ? (
        <p className="text-ink-soft">Kolejka jest pusta. Wybierz lokalizację i zaznacz archiwa ZIP, które chcesz uporządkować.</p>
      ) : (
        <ol className="-my-3 divide-y divide-line">
          {sorted.map((a) => {
            const position = a.status === "PENDING" ? sorted.filter((x) => x.status === "PENDING").indexOf(a) + 1 : null;
            return (
              <li key={a.id} className="py-3">
                <div className="flex items-baseline justify-between gap-3">
                  <p className="min-w-0 truncate font-semibold" title={a.path}>
                    {position && <span className="mr-2 tabular-nums text-ink-soft">{position}.</span>}
                    {fileName(a.path)}
                  </p>
                  <span className={`shrink-0 text-sm font-semibold ${a.status === "FAILED" ? "text-marker" : a.status === "DONE" ? "text-ok" : ""}`}>
                    {ARCHIVE_STATUS_LABEL[a.status]}
                  </span>
                </div>
                {a.output_dir && (
                  <p className="truncate text-xs text-ink-soft" title={a.output_dir}>
                    → {a.output_dir}
                  </p>
                )}
                {a.status === "PROCESSING" && (
                  <div className="mt-2 space-y-1">
                    <Progress value={a.files_processed} max={a.files_total} />
                    <p className="text-xs tabular-nums text-ink-soft">
                      {a.files_total ? `${a.files_processed} z ${a.files_total} zdjęć` : "Rozpakowuję…"}
                    </p>
                  </div>
                )}
                {a.status === "DONE" && (
                  <p className="mt-1 text-xs text-ink-soft">
                    {count(a.files_total, "zdjęcie", "zdjęcia", "zdjęć")}
                    {skippedSummary(a) && `. ${skippedSummary(a)}`}
                  </p>
                )}
                {a.status === "FAILED" && <p className="mt-1 text-sm text-marker">{a.error}</p>}
                {(a.status === "PENDING" || a.status === "FAILED") && (
                  <div className="mt-2 flex gap-2">
                    {a.status === "PENDING" && (
                      <Button variant="quiet" className="!px-0" onClick={() => act(() => api.removeFromQueue(a.id), `Usunięto z kolejki: ${fileName(a.path)}`)}>
                        Usuń z kolejki
                      </Button>
                    )}
                    {a.status === "FAILED" && (
                      <Button variant="secondary" onClick={() => act(() => api.retry(a.id), `Ponawiam: ${fileName(a.path)}`)}>
                        Ponów
                      </Button>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}
