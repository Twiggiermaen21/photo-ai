import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { OrganizeResult, Person, Photo, PipelineState, Stats } from "../api/types";
import { Print, useThumb } from "../components/Print";
import { StageCard } from "../components/StageCard";
import { Viewer } from "../components/Viewer";
import { Button, Notice, Panel, useToast } from "../components/ui";
import { count, date, fromLocal, num } from "../lib/format";
import { useInView, usePolling } from "../lib/hooks";

const PAGE = 96;

const host = (url: string) => url.replace(/^https?:\/\//, "").replace(/\/v1$/, "");

function FaceThumb({ id }: { id: number }) {
  const { ref, inView } = useInView<HTMLSpanElement>();
  const url = useThumb(id, 320, inView);
  return (
    <span ref={ref} className="block aspect-square overflow-hidden rounded bg-table">
      {url && <img src={url} alt="" className="h-full w-full object-cover" draggable={false} />}
    </span>
  );
}

function PersonCard({ person, active, onSelect, onRenamed }: { person: Person; active: boolean; onSelect: () => void; onRenamed: () => void }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(person.name ?? "");
  const toast = useToast();
  const label = person.name || person.folder_name.replace("_", " ");

  const save = async () => {
    try {
      await api.renamePerson(person.id, name.trim());
      setEditing(false);
      onRenamed();
      toast("Zapisano. Nazwa folderu zmieni się przy następnym tworzeniu folderów.");
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    }
  };

  return (
    <li className={`rounded-md border bg-sheet p-2.5 ${active ? "border-ink" : "border-line"}`}>
      <button type="button" onClick={onSelect} className="grid w-full grid-cols-2 gap-1" aria-pressed={active} aria-label={`Pokaż zdjęcia: ${label}`}>
        {person.sample_photo_ids.slice(0, 4).map((id) => (
          <FaceThumb key={id} id={id} />
        ))}
      </button>
      {editing ? (
        <form
          className="mt-2 flex gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Imię"
            maxLength={80}
            className="min-w-0 flex-1 rounded-md border border-line bg-field px-2 py-1 text-sm"
            onKeyDown={(e) => e.key === "Escape" && setEditing(false)}
          />
          <Button type="submit" variant="primary" className="px-2.5 py-1">
            OK
          </Button>
        </form>
      ) : (
        <div className="mt-2 flex items-baseline justify-between gap-2">
          <button type="button" onClick={() => setEditing(true)} className="min-w-0 truncate text-left text-sm font-semibold hover:underline" title="Zmień nazwę">
            {label}
          </button>
          <span className="shrink-0 text-xs tabular-nums text-ink-soft">{count(person.photos, "zdjęcie", "zdjęcia", "zdjęć")}</span>
        </div>
      )}
    </li>
  );
}

function photoCaption(p: Photo) {
  const when = p.taken_at ? date(fromLocal(p.taken_at)) : "bez daty";
  const where = p.location_name || p.scene_description || p.scene;
  return (
    <>
      <span className="block font-semibold text-ink">{when}</span>
      {where && <span className="block truncate" title={where}>{where}</span>}
      {!!p.faces_count && <span className="block">{count(p.faces_count, "twarz", "twarze", "twarzy")}</span>}
    </>
  );
}

interface Props {
  stats: Stats | null;
  pipeline: PipelineState | null;
  openPhoto: (id: number) => void;
  refresh: () => void;
}

/** Zakładka 3: rozpoznanie miejsc, twarzy i dat, potem segregacja do folderów. */
export function Organize({ stats, pipeline, openPhoto, refresh }: Props) {
  const toast = useToast();
  const persons = usePolling(api.persons, 10000);
  const [personId, setPersonId] = useState<number | null>(null);
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState<"organize" | "recluster" | "redetect" | null>(null);
  const [result, setResult] = useState<OrganizeResult | null>(null);
  const [viewer, setViewer] = useState<number | null>(null);
  const request = useRef(0);
  const loadingRef = useRef(false);

  const load = useCallback(
    async (offset = 0) => {
      const id = ++request.current;
      setLoading(true);
      loadingRef.current = true;
      try {
        const page = await api.photos({ status: "ANALYZED", person_id: personId, sort: "taken", limit: PAGE, offset });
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
    [personId, toast],
  );

  useEffect(() => {
    setViewer(null);
    load(0);
  }, [load]);

  const loadMore = useCallback(() => {
    if (!loadingRef.current) load(photos.length);
  }, [load, photos.length]);

  const analyzed = stats?.photos_by_status.ANALYZED ?? 0;
  const analysis = pipeline?.stages.find((s) => s.name === "analysis");

  const organize = async () => {
    setWorking("organize");
    try {
      const r = await api.organize();
      setResult(r);
      toast(`Rozłożono ${count(r.sorted_new, "nowe zdjęcie", "nowe zdjęcia", "nowych zdjęć")} do folderów.`);
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setWorking(null);
    }
  };

  const recluster = async () => {
    setWorking("recluster");
    try {
      const r = await api.recluster();
      toast(`Rozpoznano ${count(r.persons, "osobę", "osoby", "osób")} na podstawie ${count(r.faces, "twarzy", "twarzy", "twarzy")}.`);
      await persons.refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setWorking(null);
    }
  };

  const redetect = async () => {
    setWorking("redetect");
    try {
      const r = await api.redetectFaces();
      toast(
        r.queued
          ? `Szukam twarzy na ${count(r.queued, "zdjęciu", "zdjęciach", "zdjęciach")}. Miejsca i sceneria zostają bez zmian; postęp widać w kolejce powyżej.`
          : "Nie ma jeszcze przeanalizowanych zdjęć.",
      );
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setWorking(null);
    }
  };

  const personList = persons.data ?? [];
  const activePerson = personList.find((p) => p.id === personId);

  return (
    <div className="space-y-8">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div>
          <p className="max-w-[62ch] text-lg leading-snug">
            Dla każdego czystego zdjęcia odczytuję datę z EXIF, miejsce z GPS (a gdy go brak, dokładny model nazywa
            scenerię) i rozpoznaję twarze. Potem układam kopie w folderach <span className="font-semibold">Posortowane/Rok/Miesiąc/Miejsce</span> i{" "}
            <span className="font-semibold">Posortowane/Osoby/Osoba_N</span>.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2">
            <Button variant="primary" disabled={!!working || !analyzed} onClick={organize}>
              {working === "organize" ? "Tworzę foldery…" : `Utwórz foldery (${count(analyzed, "zdjęcie", "zdjęcia", "zdjęć")})`}
            </Button>
            <Button disabled={!!working || !pipeline?.faces.enabled} onClick={recluster}>
              {working === "recluster" ? "Grupuję…" : "Pogrupuj twarze od nowa"}
            </Button>
            <Button
              disabled={!!working || !pipeline?.faces.enabled}
              onClick={redetect}
              title="Wykrywa twarze jeszcze raz na wszystkich przeanalizowanych zdjęciach, np. po włączeniu serwera twarzy albo zmianie progów"
            >
              {working === "redetect" ? "Dodaję do kolejki…" : "Znajdź twarze od nowa"}
            </Button>
          </div>
          {result && (
            <div className="mt-4">
              <Notice>
                Gotowe: {count(result.sorted_new, "nowe zdjęcie", "nowe zdjęcia", "nowych zdjęć")}, {num(result.already_sorted)} było już na miejscu
                {result.persons ? `, ${count(result.persons, "folder osoby", "foldery osób", "folderów osób")}` : ""}
                {result.missing_files ? `, ${num(result.missing_files)} plików nie znaleziono na dysku` : ""}.{" "}
                {result.hardlinks ? "Foldery zawierają twarde dowiązania, więc nie zajmują dodatkowego miejsca." : "Pliki zostały skopiowane."}{" "}
                <span className="break-all">{result.sorted_dirs.join(", ")}</span>
              </Notice>
            </div>
          )}
        </div>
        <StageCard
          title="Miejsca, twarze i daty"
          stage={analysis}
          paused={!!pipeline?.paused}
          queueLabel="Czeka na analizę"
          progress={analysis?.queue ? { value: analyzed, max: analyzed + analysis.queue } : null}
          details={
            pipeline
              ? `Sceneria: ${pipeline.analysis_ai.model} na ${host(pipeline.analysis_ai.base_url)}. Twarze: ${
                  !pipeline.faces.enabled
                    ? "wyłączone w .env"
                    : `serwer ${host(pipeline.faces.url ?? "")}, ${count(stats?.faces ?? 0, "twarz", "twarze", "twarzy")}, ${count(stats?.persons ?? 0, "osoba", "osoby", "osób")}`
                }.`
              : null
          }
        />
      </div>

      <Panel
        title="Osoby"
        aside={
          personId !== null && (
            <Button variant="quiet" onClick={() => setPersonId(null)}>
              Pokaż wszystkie zdjęcia
            </Button>
          )
        }
      >
        {personList.length ? (
          <ul className="grid grid-cols-[repeat(auto-fill,minmax(8.5rem,1fr))] gap-3">
            {personList.map((p) => (
              <PersonCard
                key={p.id}
                person={p}
                active={p.id === personId}
                onSelect={() => setPersonId(p.id === personId ? null : p.id)}
                onRenamed={persons.refresh}
              />
            ))}
          </ul>
        ) : (
          <p className="text-sm text-ink-soft">
            {pipeline && !pipeline.faces.enabled
              ? "Rozpoznawanie twarzy jest wyłączone (PHOTOAI_FACES_ENABLED w .env)."
              : pipeline && !pipeline.faces.available
              ? `Serwer twarzy ${host(pipeline.faces.url ?? "")} jest niedostępny: ${pipeline.faces.reason ?? ""}. Analiza poczeka, aż wróci.`
              : "Osoby pojawią się, gdy ta sama twarz zostanie znaleziona na co najmniej dwóch zdjęciach."}
          </p>
        )}
      </Panel>

      <section aria-labelledby="gallery-title">
        <h2 id="gallery-title" className="text-xl font-bold font-stretch-[108%]">
          {activePerson ? `Zdjęcia: ${activePerson.name || activePerson.folder_name}` : "Przeanalizowane zdjęcia"}
          <span className="ml-2 text-base font-normal tabular-nums text-ink-soft">{num(total)}</span>
        </h2>
        {!loading && photos.length === 0 ? (
          <p className="mt-4 max-w-[55ch] text-ink-soft">
            Jeszcze nic tu nie ma. Zdjęcia pojawią się po rozpakowaniu archiwów (zakładka 1) i odsiewie śmieci (zakładka 2).
          </p>
        ) : (
          <ul className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(10.5rem,1fr))] gap-x-5 gap-y-7">
            {photos.map((p, i) => (
              <li key={p.id}>
                <Print photo={p} onClick={() => setViewer(i)} caption={photoCaption(p)} />
              </li>
            ))}
          </ul>
        )}
        {photos.length < total && (
          <div className="mt-8 flex justify-center">
            <Button disabled={loading} onClick={() => load(photos.length)}>
              Pokaż kolejne {num(Math.min(PAGE, total - photos.length))}
            </Button>
          </div>
        )}
      </section>

      {viewer !== null && photos.length > 0 && (
        <Viewer
          items={photos}
          index={viewer}
          total={total}
          onIndex={setViewer}
          onClose={() => setViewer(null)}
          onLoadMore={loadMore}
          onDetails={openPhoto}
        />
      )}
    </div>
  );
}
