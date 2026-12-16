import { FinishPanel } from "../components/FinishPanel";
import type { Archive, PipelineState, Stats } from "../api/types";
import { LocationPicker } from "../components/LocationPicker";
import { QueueList } from "../components/QueueList";
import { StageCard } from "../components/StageCard";
import { fileName, num } from "../lib/format";

const FOLDERS: { name: string; what: string }[] = [
  { name: "Oczekujace", what: "świeżo rozpakowane, czekają na odsiew" },
  { name: "Zdjecia", what: "prawdziwe zdjęcia po odsiewie" },
  { name: "Kosz", what: "zrzuty ekranu, kartki, memy – do przejrzenia w zakładce 2" },
  { name: "Powtorzenia", what: "kopie i niemal identyczne ujęcia" },
  { name: "Nieczytelne", what: "pliki, których nie da się otworzyć" },
  { name: "Posortowane", what: "rok, miesiąc, miejsce i osoby – z zakładki 3" },
  { name: "Filmy", what: "filmy z ZIP-ów, wg daty i miejsca – z zakładki 6" },
];

interface Props {
  stats: Stats | null;
  pipeline: PipelineState | null;
  archives: Archive[];
  refreshArchives: () => void;
}

/** Zakładka 1: wybór ZIP-ów, kolejka i rozpakowanie do folderu z .env. */
export function Extract({ stats, pipeline, archives, refreshArchives }: Props) {
  const ingest = pipeline?.stages.find((s) => s.name === "ingest");
  const progress = pipeline?.ingest_progress;
  const target = pipeline?.output_dir;

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="space-y-6">
        <p className="max-w-[62ch] text-lg leading-snug">
          Wybierz katalog, zaznacz archiwa ZIP i dodaj je do kolejki. Rozpakuję je po kolei, policzę skróty plików i od
          razu odłożę powtórzenia na bok.
        </p>
        <LocationPicker onQueued={refreshArchives} outputFromEnv={target ?? null} />
      </div>

      <div className="space-y-6">
        <StageCard
          title="Rozpakowanie i wykrywanie powtórzeń"
          stage={ingest}
          paused={!!pipeline?.paused}
          queueLabel="Archiwa w kolejce"
          progress={progress ? { value: progress.processed, max: progress.total } : null}
          details={
            progress
              ? `${fileName(progress.name)}: ${num(progress.processed)} z ${num(progress.total)} plików`
              : stats && stats.duplicates_by_kind
                ? `Dotąd odłożono do Powtorzenia: identyczne kopie ${num(stats.duplicates_by_kind.EXACT)}, niemal identyczne ujęcia ${num(stats.duplicates_by_kind.NEAR)}.`
                : null
          }
        />

        <QueueList archives={archives} onChanged={refreshArchives} />

        <section className="rounded-xl border border-line bg-sheet p-4" aria-labelledby="folders-title">
          <h2 id="folders-title" className="font-bold font-stretch-[105%]">
            Folder wyników
          </h2>
          <p className="mt-1 text-sm break-all">
            {target ?? <span className="text-ink-soft">PhotoAI obok każdego archiwum (ustaw PHOTOAI_OUTPUT_DIR w .env, żeby wybrać jedno miejsce)</span>}
          </p>
          <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
            {FOLDERS.map((f) => (
              <div key={f.name} className="contents">
                <dt className="font-semibold font-stretch-[92%]">{f.name}/</dt>
                <dd className="text-ink-soft">{f.what}</dd>
              </div>
            ))}
          </dl>
        </section>

        <FinishPanel />
      </div>
    </div>
  );
}
