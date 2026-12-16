import type { Stage } from "../api/types";
import { clock, fromUtc, num } from "../lib/format";
import { Progress } from "./ui";

export function stageState(stage: Stage, paused: boolean): { text: string; tone: "ok" | "idle" | "warn" } {
  if (!stage.enabled) return { text: "Wyłączony w konfiguracji (.env)", tone: "idle" };
  if (!stage.running) return { text: "Zatrzymany – sprawdź logi serwera", tone: "warn" };
  if (stage.offline_until) return { text: `Serwer AI nie odpowiada, ponowię o ${clock(fromUtc(stage.offline_until))}`, tone: "warn" };
  if (paused) return { text: "Wstrzymany", tone: "idle" };
  if (stage.current) return { text: `Pracuję: ${stage.current}`, tone: "ok" };
  if (stage.queue) return { text: "Zaraz zacznę", tone: "ok" };
  return { text: "Czekam na pliki", tone: "idle" };
}

interface Props {
  title: string;
  stage: Stage | undefined;
  paused: boolean;
  queueLabel: string;
  progress?: { value: number; max: number } | null;
  details?: string | null;
  /** Jednostka szybkości, domyślnie zdjęcia. */
  unit?: string;
}

/** Stan jednego etapu przetwarzania: co robi teraz, ile czeka, jak szybko idzie. */
export function StageCard({ title, stage, paused, queueLabel, progress, details, unit = "zdjęć" }: Props) {
  if (!stage) return null;
  const state = stageState(stage, paused);
  const tone = state.tone === "warn" ? "font-semibold text-marker" : state.tone === "ok" ? "text-ink" : "text-ink-soft";
  return (
    <section className="rounded-xl border border-line bg-sheet p-4" aria-label={title}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 className="font-bold font-stretch-[105%]">{title}</h2>
        <p className="text-sm tabular-nums text-ink-soft">
          {queueLabel}: <span className="font-semibold text-ink">{num(stage.queue)}</span>
          <span className="mx-2 text-line">|</span>
          {stage.per_minute.toLocaleString("pl-PL")} {unit}/min
        </p>
      </div>
      <p className={`mt-2 truncate text-sm ${tone}`} title={state.text}>
        {state.text}
      </p>
      {progress && progress.max > 0 && (
        <div className="mt-3">
          <Progress value={progress.value} max={progress.max} />
        </div>
      )}
      {details && <p className="mt-2 text-xs text-ink-soft">{details}</p>}
      {stage.last_error && !stage.offline_until && <p className="mt-2 text-xs text-marker">Ostatni błąd: {stage.last_error}</p>}
    </section>
  );
}
