import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { Photo, PipelineState } from "../api/types";
import { Print } from "../components/Print";
import { StageCard } from "../components/StageCard";
import { Button, Notice, Panel, useToast } from "../components/ui";
import { CATEGORY_LABEL, count, fileName, num, reviewNote } from "../lib/format";
import { usePolling } from "../lib/hooks";
import { REVIEW_FILTER_KEY } from "./Cleanup";

const SHOWN = 48;

interface Props {
  pipeline: PipelineState | null;
  refresh: () => void;
}

/** Zakładka 4: dobre zdjęcia z folderu wyników jeszcze raz przez model, nastawiony na śmieci. */
export function Recheck({ pipeline, refresh }: Props) {
  const toast = useToast();
  const summary = usePolling(api.recheck, 2000);
  const [found, setFound] = useState<Photo[]>([]);
  const [foundTotal, setFoundTotal] = useState(0);
  const [busy, setBusy] = useState(false);
  const s = summary.data;
  const stage = pipeline?.stages.find((x) => x.name === "recheck");

  const loadFound = useCallback(async () => {
    try {
      const page = await api.review({ filter: "RECHECK", limit: SHOWN, offset: 0 });
      setFound(page.items);
      setFoundTotal(page.total);
    } catch {
      /* błąd połączenia pokazuje nagłówek aplikacji */
    }
  }, []);

  // Lista znalezionych odświeża się, gdy przybywa śmieci (i raz na starcie).
  useEffect(() => {
    loadFound();
  }, [loadFound, s?.flagged_waiting]);

  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    try {
      toast(await action());
      await summary.refresh();
      refresh();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const start = (onlyUnchecked: boolean) =>
    run(async () => {
      const { queued } = await api.startRecheck(onlyUnchecked);
      return queued ? `Sprawdzam ${count(queued, "zdjęcie", "zdjęcia", "zdjęć")}.` : "Wszystkie zdjęcia są już sprawdzone.";
    });

  const stop = () =>
    run(async () => `Zatrzymano. ${count((await api.stopRecheck()).cancelled, "zdjęcie wróciło", "zdjęcia wróciły", "zdjęć wróciło")} na listę niesprawdzonych.`);

  const keep = (p: Photo) =>
    run(async () => {
      await api.keep([p.id]);
      setFound((items) => items.filter((x) => x.id !== p.id));
      setFoundTotal((n) => n - 1);
      return `${fileName(p.path_in_archive)} wraca do dobrych zdjęć i nie będzie już sprawdzane.`;
    });

  const openReview = () => {
    sessionStorage.setItem(REVIEW_FILTER_KEY, "RECHECK");
    window.location.hash = "/odsiew";
  };

  return (
    <div className="space-y-8">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div>
          <p className="max-w-[62ch] text-lg leading-snug">
            Zdjęcia, które przeszły odsiew, przechodzą jeszcze raz przez model, tym razem ustawiony na wyłapywanie śmieci:
            białych kartek, pustych ekranów, zrzutów ekranu, czatów z Messengera, dużych napisów i memów. Znalezione
            trafiają do poczekalni w zakładce 2. Nic nie jest usuwane bez Twojej decyzji.
          </p>
          {s && (
            <div className="mt-5 flex flex-wrap items-center gap-2">
              <Button variant="primary" disabled={busy || !s.unchecked} onClick={() => start(true)}>
                {s.unchecked ? `Sprawdź niesprawdzone (${num(s.unchecked)})` : "Wszystko sprawdzone"}
              </Button>
              <Button disabled={busy || !s.eligible} onClick={() => start(false)}>
                Sprawdź wszystkie od nowa ({num(s.eligible)})
              </Button>
              {s.pending > 0 && (
                <Button variant="quiet" disabled={busy} onClick={stop}>
                  Zatrzymaj
                </Button>
              )}
            </div>
          )}
          {s && (
            <p className="mt-3 text-sm text-ink-soft">
              Dobrych zdjęć do sprawdzenia: {num(s.eligible)} (zdjęcia, które oznaczyłeś „Zachowaj”, są pomijane).
              Sprawdzono dotąd {num(s.checked)}. Do kosza trafia zdjęcie, gdy model jest pewny co najmniej na{" "}
              {Math.round(s.min_confidence * 100)}% – próg zmienisz w{" "}
              <a href="#/ustawienia" className="font-semibold text-ink underline underline-offset-4">
                Ustawieniach
              </a>
              .
            </p>
          )}
        </div>
        <StageCard
          title="Drugi przegląd"
          stage={stage}
          paused={!!pipeline?.paused}
          queueLabel="Czeka na sprawdzenie"
          details={s ? `Model ${s.model} (ten sam co do scenerii)` : null}
        />
      </div>

      {summary.error && <Notice tone="error">{summary.error}</Notice>}

      <Panel
        title={foundTotal ? `Znalezione śmieci (${num(foundTotal)})` : "Znalezione śmieci"}
        aside={
          foundTotal > 0 ? (
            <Button variant="primary" onClick={openReview}>
              Przejrzyj i usuń w poczekalni
            </Button>
          ) : null
        }
      >
        {foundTotal === 0 ? (
          <p className="text-ink-soft">
            {s && s.checked
              ? `Nic nie czeka na decyzję. ${s.flagged_deleted ? `Usunięto dotąd ${count(s.flagged_deleted, "znalezione zdjęcie", "znalezione zdjęcia", "znalezionych zdjęć")}.` : "Model nie znalazł śmieci wśród dobrych zdjęć."}`
              : "Kliknij „Sprawdź niesprawdzone”, żeby model przejrzał zdjęcia z folderu wyników."}
          </p>
        ) : (
          <>
            <p className="text-sm text-ink-soft">
              Te zdjęcia są już w koszu i zniknęły z folderu Posortowane. Pomyłki przywróć przyciskiem „Zachowaj”, resztę
              usuń w poczekalni.{foundTotal > found.length ? ` Pokazano ${num(found.length)} z ${num(foundTotal)}.` : ""}
            </p>
            <ul className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(10.5rem,1fr))] gap-x-5 gap-y-7">
              {found.map((p) => (
                <li key={p.id}>
                  <Print
                    photo={p}
                    note={reviewNote(p)}
                    caption={
                      <>
                        <span className="block truncate font-semibold text-ink" title={p.path_in_archive}>
                          {fileName(p.path_in_archive)}
                        </span>
                        <span className="line-clamp-2">
                          {p.category ? CATEGORY_LABEL[p.category] : ""}
                          {p.category_reason ? ` – ${p.category_reason.replace(/^Drugi przegląd:\s*/, "")}` : ""}
                        </span>
                      </>
                    }
                    footer={
                      <button type="button" className="text-xs font-semibold text-ok hover:underline" disabled={busy} onClick={() => keep(p)}>
                        Zachowaj
                      </button>
                    }
                  />
                </li>
              ))}
            </ul>
          </>
        )}
      </Panel>
    </div>
  );
}
