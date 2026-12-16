import { useEffect, useMemo, useState } from "react";
import { api, auth } from "./api/client";
import type { PipelineState, Stats } from "./api/types";
import { Ledger } from "./components/Ledger";
import { PhotoDrawer } from "./components/PhotoDrawer";
import { Button, Notice, useToast } from "./components/ui";
import { count, num } from "./lib/format";
import { useHashRoute, usePolling } from "./lib/hooks";
import { Cleanup } from "./views/Cleanup";
import { Extract } from "./views/Extract";
import { Library } from "./views/Library";
import { Login } from "./views/Login";
import { Organize } from "./views/Organize";
import { PrintSheets } from "./views/PrintSheets";
import { Recheck } from "./views/Recheck";
import { Settings } from "./views/Settings";
import { Videos } from "./views/Videos";

const TABS = ["rozpakowanie", "odsiew", "porzadkowanie", "przeglad", "druk", "filmy", "biblioteka", "ustawienia"] as const;
type Tab = (typeof TABS)[number];

const TAB_INFO: Record<Tab, { n?: number; title: string; sub: string }> = {
  rozpakowanie: { n: 1, title: "Rozpakowanie", sub: "ZIP-y i kolejka" },
  odsiew: { n: 2, title: "Odsiew śmieci", sub: "zrzuty, kartki, kopie" },
  porzadkowanie: { n: 3, title: "Porządkowanie", sub: "miejsca, twarze, foldery" },
  przeglad: { n: 4, title: "Drugi przegląd", sub: "śmieci po odsiewie" },
  druk: { n: 5, title: "Druk", sub: "odbitki 10×15 na A4" },
  filmy: { n: 6, title: "Filmy", sub: "wg daty i miejsca" },
  biblioteka: { n: 7, title: "Biblioteka", sub: "przegląd i usuwanie" },
  ustawienia: { title: "Ustawienia", sub: "serwery AI, foldery" },
};

function tabBadge(tab: Tab, stats: Stats | null, pipeline: PipelineState | null): { text: string; alert?: boolean } | null {
  const stage = (name: string) => pipeline?.stages.find((s) => s.name === name);
  if (tab === "rozpakowanie") {
    const q = stage("ingest")?.queue ?? 0;
    if (pipeline?.ingest_progress) return { text: "pracuję" };
    return q ? { text: `${num(q)} w kolejce` } : null;
  }
  if (tab === "ustawienia" || tab === "druk" || tab === "biblioteka") return null;
  if (tab === "filmy") {
    const q = stage("videos")?.queue ?? 0;
    return q ? { text: `${count(q, "archiwum", "archiwa", "archiwów")} do przeszukania` } : null;
  }
  if (tab === "przeglad") {
    const q = stage("recheck")?.queue ?? 0;
    return q ? { text: `${num(q)} w kolejce` } : null;
  }
  if (tab === "odsiew") {
    const waiting = stats ? stats.photos_by_status.TRASH_CANDIDATE + stats.photos_by_status.DUPLICATE + stats.unreadable : 0;
    return waiting ? { text: `${num(waiting)} do decyzji`, alert: true } : null;
  }
  const q = stage("analysis")?.queue ?? 0;
  return q ? { text: `${num(q)} w kolejce` } : null;
}

function Workspace({ onLogout }: { onLogout: () => void }) {
  const [tab, navigate] = useHashRoute(TABS, "rozpakowanie");
  const stats = usePolling(api.stats, 2000);
  const pipeline = usePolling(api.pipeline, 1500);
  const archives = usePolling(api.archives, 2000);
  const [photoId, setPhotoId] = useState<number | null>(null);
  const [pausing, setPausing] = useState(false);
  const toast = useToast();

  const archiveMap = useMemo(() => new Map((archives.data ?? []).map((a) => [a.id, a])), [archives.data]);
  const refresh = () => {
    stats.refresh();
    pipeline.refresh();
  };

  const togglePause = async () => {
    if (!pipeline.data) return;
    setPausing(true);
    try {
      if (pipeline.data.paused) await api.resume();
      else await api.pause();
      await pipeline.refresh();
      toast(pipeline.data.paused ? "Przetwarzanie wznowione." : "Przetwarzanie wstrzymane. Bieżące pliki zostaną dokończone.");
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setPausing(false);
    }
  };

  const connection = stats.error ?? pipeline.error;
  const viewProps = { stats: stats.data, pipeline: pipeline.data, openPhoto: setPhotoId, refresh };

  return (
    <div className="min-h-dvh">
      <header className="border-b border-line bg-table-deep">
        <div className="mx-auto max-w-[96rem] px-4 pt-5 sm:px-6">
          <div className="flex flex-wrap items-center gap-x-8 gap-y-4">
            <p className="font-marker text-3xl leading-none text-marker" aria-label="PhotoAI">
              PhotoAI
            </p>
            <div className="min-w-[16rem] flex-1">{stats.data && <Ledger stats={stats.data} />}</div>
            <div className="flex items-center gap-2">
              {pipeline.data && (
                <Button variant={pipeline.data.paused ? "primary" : "secondary"} disabled={pausing} onClick={togglePause}>
                  {pipeline.data.paused ? "Wznów przetwarzanie" : "Wstrzymaj przetwarzanie"}
                </Button>
              )}
              <Button variant="quiet" onClick={onLogout}>
                Wyloguj
              </Button>
            </div>
          </div>

          <nav aria-label="Funkcje programu" className="mt-5 -mb-px flex gap-1 overflow-x-auto">
            {TABS.map((t) => {
              const info = TAB_INFO[t];
              const active = t === tab;
              const badge = tabBadge(t, stats.data, pipeline.data);
              return (
                <a
                  key={t}
                  href={`#/${t}`}
                  onClick={(e) => {
                    e.preventDefault();
                    navigate(t);
                  }}
                  aria-current={active ? "page" : undefined}
                  className={`group relative flex shrink-0 items-start gap-2 rounded-t-lg px-2.5 pt-2.5 pb-3.5 transition-colors sm:gap-2.5 sm:px-3 ${
                    info.n === undefined ? "ml-auto" : ""
                  } ${active ? "text-ink" : "text-ink-soft hover:bg-sheet/60 hover:text-ink"}`}
                >
                  {info.n !== undefined && (
                    <span className={`text-2xl leading-none font-bold tabular-nums font-stretch-[80%] ${active ? "text-marker" : ""}`}>{info.n}</span>
                  )}
                  <span
                    aria-hidden="true"
                    className={`absolute inset-x-2.5 bottom-0 h-[3px] rounded-t-full transition-colors sm:inset-x-3 ${active ? "bg-marker" : "bg-transparent"}`}
                  />
                  <span className="flex flex-col">
                    <span className={`font-bold font-stretch-[106%] ${active ? "text-ink" : ""}`}>{info.title}</span>
                    <span className="hidden text-xs sm:block">{info.sub}</span>
                    {badge && (
                      <span className={`mt-1 text-xs font-semibold tabular-nums ${badge.alert ? "text-marker" : "text-ink"}`}>{badge.text}</span>
                    )}
                  </span>
                </a>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-[96rem] px-4 py-8 sm:px-6">
        {connection && (
          <div className="mb-6">
            <Notice tone="error">{connection}</Notice>
          </div>
        )}
        {pipeline.data?.paused && (
          <div className="mb-6">
            <Notice>Przetwarzanie jest wstrzymane. Kolejka i postęp są zapisane – po wznowieniu praca ruszy od miejsca, w którym stanęła.</Notice>
          </div>
        )}
        {tab === "rozpakowanie" && (
          <Extract stats={stats.data} pipeline={pipeline.data} archives={archives.data ?? []} refreshArchives={archives.refresh} />
        )}
        {tab === "odsiew" && <Cleanup {...viewProps} />}
        {tab === "porzadkowanie" && <Organize {...viewProps} />}
        {tab === "przeglad" && <Recheck pipeline={pipeline.data} refresh={refresh} />}
        {tab === "druk" && <PrintSheets archives={archives.data ?? []} />}
        {tab === "filmy" && <Videos pipeline={pipeline.data} refresh={refresh} />}
        {tab === "biblioteka" && <Library openPhoto={setPhotoId} refresh={refresh} />}
        {tab === "ustawienia" && <Settings onSaved={refresh} />}
      </main>

      {photoId !== null && <PhotoDrawer photoId={photoId} archives={archiveMap} onNavigate={setPhotoId} onClose={() => setPhotoId(null)} />}
    </div>
  );
}

export function App() {
  const [authed, setAuthed] = useState(() => auth.token !== null);
  useEffect(() => {
    const off = auth.onUnauthorized(() => setAuthed(false));
    return () => {
      off();
    };
  }, []);
  if (!authed) return <Login onDone={() => setAuthed(true)} />;
  return (
    <Workspace
      onLogout={() => {
        auth.clear();
        setAuthed(false);
      }}
    />
  );
}
