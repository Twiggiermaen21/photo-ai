import { useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { FinishPlan } from "../api/types";
import { bytes, count, num } from "../lib/format";
import { Button, Modal, Notice, useToast } from "./ui";

const FOLDER_NOTE: Record<string, string> = {
  Oczekujace: "czeka na odsiew",
  Zdjecia: "kopie robocze",
  Kosz: "decyzja w zakładce 2",
  Powtorzenia: "decyzja w zakładce 2",
  Nieczytelne: "decyzja w zakładce 2",
  Posortowane: "gotowe zdjęcia",
  "Filmy/Wszystkie": "kopie robocze",
  "Filmy/Posortowane": "gotowe filmy",
};

function frees(n: number) {
  return n > 0 ? `zwolni ${bytes(n)}` : "nie zwolni miejsca – w Posortowane to te same pliki (dowiązania), tylko foldery będą czystsze";
}

function Option({ checked, disabled, onChange, title, children }: { checked: boolean; disabled: boolean; onChange: (v: boolean) => void; title: string; children: ReactNode }) {
  return (
    <label className={`flex gap-3 rounded-lg border border-line p-3 ${disabled ? "opacity-50" : "cursor-pointer hover:border-ink/40"}`}>
      <input type="checkbox" className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-marker)]" checked={checked && !disabled} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span className="text-sm">
        <span className="block font-semibold">{title}</span>
        <span className="block text-ink-soft">{children}</span>
      </span>
    </label>
  );
}

/** Porządki na koniec: zostają tylko Posortowane/ i Filmy/Posortowane/. */
export function FinishPanel() {
  const toast = useToast();
  const [plan, setPlan] = useState<FinishPlan | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [choice, setChoice] = useState({ photos: true, videos: true, thumbnails: false });

  const check = async () => {
    setLoading(true);
    try {
      setPlan(await api.finishPlan());
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setLoading(false);
    }
  };

  const chosen = plan
    ? {
        photos: choice.photos && plan.photos_ready > 0,
        videos: choice.videos && plan.videos_ready > 0,
        thumbnails: choice.thumbnails && plan.thumbnails_files > 0,
      }
    : null;
  const anything = !!chosen && (chosen.photos || chosen.videos || chosen.thumbnails);

  const run = async () => {
    if (!chosen) return;
    setBusy(true);
    try {
      const r = await api.finish(chosen);
      const parts = [
        r.photos ? count(r.photos, "kopia zdjęcia", "kopie zdjęć", "kopii zdjęć") : null,
        r.videos ? count(r.videos, "kopia filmu", "kopie filmów", "kopii filmów") : null,
        r.thumbnails ? count(r.thumbnails, "podgląd", "podglądy", "podglądów") : null,
      ].filter(Boolean);
      toast(
        `Usunięto: ${parts.join(", ") || "nic"}. ${r.freed_bytes ? `Zwolniono ${bytes(r.freed_bytes)}.` : ""}${r.failed.length ? ` Nie udało się: ${r.failed[0]}` : ""}`,
        r.failed.length ? "error" : "info",
      );
      setConfirming(false);
      await check();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-xl border border-line bg-sheet p-4" aria-labelledby="finish-title">
      <h2 id="finish-title" className="font-bold font-stretch-[105%]">
        Porządki na koniec
      </h2>
      <p className="mt-1 text-sm text-ink-soft">
        Gdy wszystko jest już w Posortowane i Filmy/Posortowane, możesz usunąć kopie robocze i podglądy. Gotowe foldery zostają
        nietknięte, a oryginalne ZIP-y też.
      </p>

      {!plan ? (
        <Button className="mt-3" disabled={loading} onClick={check}>
          {loading ? "Liczę pliki…" : "Sprawdź, co można posprzątać"}
        </Button>
      ) : (
        <div className="mt-3 space-y-3">
          <table className="w-full text-sm">
            <tbody className="divide-y divide-line">
              {plan.folders.map((f) => (
                <tr key={f.name}>
                  <td className="py-1.5 pr-3 font-semibold font-stretch-[92%]">{f.name}/</td>
                  <td className="py-1.5 pr-3 text-xs text-ink-soft">{FOLDER_NOTE[f.name]}</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">{num(f.files)}</td>
                  <td className="py-1.5 text-right whitespace-nowrap tabular-nums text-ink-soft">{bytes(f.bytes)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {plan.busy && <Notice>Program jeszcze pracuje ({plan.busy}). Posprzątasz, gdy skończy.</Notice>}

          <Option
            checked={choice.photos}
            disabled={!plan.photos_ready}
            onChange={(v) => setChoice((c) => ({ ...c, photos: v }))}
            title={`Kopie robocze w Zdjecia/ (${num(plan.photos_ready)})`}
          >
            {plan.photos_ready ? `Te zdjęcia są już w Posortowane; ${frees(plan.photos_ready_frees)}.` : "Nic do usunięcia."}
            {plan.photos_unsorted > 0 &&
              ` ${count(plan.photos_unsorted, "zdjęcie jeszcze nie jest", "zdjęcia jeszcze nie są", "zdjęć jeszcze nie jest")} w Posortowane – zostają (zakładka 3, „Utwórz foldery”).`}
          </Option>
          <Option
            checked={choice.videos}
            disabled={!plan.videos_ready}
            onChange={(v) => setChoice((c) => ({ ...c, videos: v }))}
            title={`Filmy/Wszystkie (${num(plan.videos_ready)})`}
          >
            {plan.videos_ready ? `Te filmy są już w Filmy/Posortowane; ${frees(plan.videos_ready_frees)}.` : "Nic do usunięcia."}
          </Option>
          <Option
            checked={choice.thumbnails}
            disabled={!plan.thumbnails_files}
            onChange={(v) => setChoice((c) => ({ ...c, thumbnails: v }))}
            title={`Podglądy zdjęć (${bytes(plan.thumbnails_bytes)})`}
          >
            Miniatury w katalogu danych programu. Zwolni {bytes(plan.thumbnails_bytes)}; odtworzą się same, gdy znowu będziesz oglądać zdjęcia.
          </Option>

          {(plan.review_waiting > 0 || plan.pending > 0) && (
            <p className="text-sm text-ink-soft">
              {plan.review_waiting > 0 && (
                <>
                  W Kosz, Powtorzenia i Nieczytelne {count(plan.review_waiting, "czeka plik", "czekają pliki", "czeka plików")} – przejrzyj je i usuń w{" "}
                  <a href="#/odsiew" className="font-semibold text-ink underline underline-offset-4">
                    zakładce 2
                  </a>
                  .{" "}
                </>
              )}
              {plan.pending > 0 && `${count(plan.pending, "zdjęcie czeka", "zdjęcia czekają", "zdjęć czeka")} jeszcze na odsiew (Oczekujace).`}
            </p>
          )}

          <div className="flex flex-wrap gap-2">
            <Button variant="danger" disabled={!anything || !!plan.busy || busy} onClick={() => setConfirming(true)}>
              Posprzątaj
            </Button>
            <Button variant="quiet" disabled={loading} onClick={check}>
              {loading ? "Liczę…" : "Policz jeszcze raz"}
            </Button>
          </div>
        </div>
      )}

      {confirming && chosen && plan && (
        <Modal
          title="Usunąć kopie robocze?"
          onClose={() => !busy && setConfirming(false)}
          actions={
            <>
              <Button disabled={busy} onClick={() => setConfirming(false)}>
                Anuluj
              </Button>
              <Button variant="danger" disabled={busy} onClick={run}>
                {busy ? "Sprzątam…" : "Posprzątaj"}
              </Button>
            </>
          }
        >
          <ul className="list-disc space-y-1 pl-5">
            {chosen.photos && <li>{count(plan.photos_ready, "zdjęcie", "zdjęcia", "zdjęć")} zniknie z Zdjecia/ – zostanie w Posortowane.</li>}
            {chosen.videos && <li>{count(plan.videos_ready, "film", "filmy", "filmów")} zniknie z Filmy/Wszystkie – zostanie w Filmy/Posortowane.</li>}
            {chosen.thumbnails && <li>Podglądy zostaną usunięte i odtworzą się przy oglądaniu.</li>}
          </ul>
          <p className="mt-2">Biblioteka, druk i przeglądanie działają dalej – na plikach z Posortowane.</p>
        </Modal>
      )}
    </section>
  );
}
