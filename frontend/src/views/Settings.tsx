import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { AITarget, ConnectionResult, SettingField, SettingValue, SettingsData, StageName } from "../api/types";
import { Button, Notice, Panel, useToast } from "../components/ui";

/** Wartość pola w formularzu: tekst (liczby, ścieżki w wierszach, hasła) albo tak/nie. */
type Input = string | boolean;

const STAGE_NAMES: Record<StageName, string> = {
  ingest: "rozpakowanie",
  triage: "odsiew śmieci",
  analysis: "analiza miejsc i twarzy",
  recheck: "drugi przegląd",
  videos: "szukanie filmów",
};

const AI_GROUPS: Record<string, AITarget> = { triage: "triage", analysis: "analysis", faces: "faces" };

function toInput(field: SettingField, value: SettingValue): Input {
  if (field.kind === "bool") return Boolean(value);
  if (field.kind === "secret" || value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join("\n");
  return String(value);
}

function display(field: SettingField, value: SettingValue): string {
  if (field.kind === "bool") return value ? "włączone" : "wyłączone";
  if (value === null || value === "" || (Array.isArray(value) && !value.length)) return "puste";
  if (Array.isArray(value)) return value.join(", ");
  return `${value}${field.unit ? ` ${field.unit}` : ""}`;
}

function payload(field: SettingField, input: Input): SettingValue {
  if (field.kind === "bool") return Boolean(input);
  const text = String(input);
  if (field.kind === "path" && !text.trim()) return null;
  return text;
}

const SOURCE_LABEL = { app: "zmienione w aplikacji", env: "z pliku .env", default: "domyślne" } as const;

function SourceTag({ field, pendingReset }: { field: SettingField; pendingReset: boolean }) {
  const source = pendingReset ? field.fallback_source : field.source;
  return (
    <span
      className={`inline-block rounded-md px-1.5 py-px text-[0.7rem] font-semibold whitespace-nowrap ${
        source === "app" ? "bg-ink text-sheet" : source === "env" ? "border border-ink/30 text-ink" : "text-ink-soft"
      }`}
    >
      {SOURCE_LABEL[source]}
    </span>
  );
}

function Switch({ id, checked, onChange }: { id: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className="group inline-flex items-center gap-2.5 text-sm font-semibold"
    >
      <span className={`relative h-6 w-11 rounded-full border transition-colors ${checked ? "border-ok bg-ok" : "border-line bg-table-deep"}`}>
        <span
          className={`absolute top-0.5 left-0.5 h-[1.125rem] w-[1.125rem] rounded-full bg-field shadow transition-transform motion-reduce:transition-none ${
            checked ? "translate-x-5" : ""
          }`}
        />
      </span>
      {checked ? "Tak" : "Nie"}
    </button>
  );
}

const inputClass = "w-full min-w-0 rounded-lg border bg-field px-2.5 py-1.5 text-sm disabled:opacity-50";

function FieldInput({
  field,
  value,
  error,
  models,
  onChange,
}: {
  field: SettingField;
  value: Input;
  error?: string;
  models?: string[];
  onChange: (v: Input) => void;
}) {
  const id = `s-${field.key}`;
  const border = error ? "border-marker" : "border-line";
  const describedBy = error ? `${id}-err` : `${id}-help`;
  if (field.kind === "bool") return <Switch id={id} checked={Boolean(value)} onChange={onChange} />;
  if (field.kind === "paths")
    return (
      <textarea
        id={id}
        rows={Math.max(2, String(value).split("\n").length)}
        value={String(value)}
        onChange={(e) => onChange(e.target.value)}
        placeholder="Katalog domowy"
        spellCheck={false}
        aria-describedby={describedBy}
        aria-invalid={Boolean(error)}
        className={`${inputClass} ${border} resize-y font-mono text-[0.8rem] leading-relaxed`}
      />
    );
  const numeric = field.kind === "int" || field.kind === "float";
  const placeholder =
    field.kind === "secret"
      ? field.secret_set
        ? "•••••• ustawiony – wpisz nowy, aby zmienić"
        : "nie ustawiony"
      : field.kind === "path"
        ? "obok każdego ZIP-a"
        : undefined;
  return (
    <div className="flex items-center gap-2">
      <input
        id={id}
        type={field.kind === "secret" ? "password" : "text"}
        inputMode={numeric ? (field.kind === "int" ? "numeric" : "decimal") : undefined}
        autoComplete={field.kind === "secret" ? "new-password" : "off"}
        spellCheck={false}
        list={field.kind === "model" && models?.length ? `${id}-models` : undefined}
        value={String(value)}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        aria-describedby={describedBy}
        aria-invalid={Boolean(error)}
        className={`${inputClass} ${border} ${numeric ? "max-w-[9rem] text-right tabular-nums" : ""} ${
          field.kind === "path" || field.kind === "host" || field.kind === "model" ? "font-mono text-[0.8rem]" : ""
        }`}
      />
      {field.unit && <span className="text-sm text-ink-soft">{field.unit}</span>}
      {field.kind === "model" && models?.length ? (
        <datalist id={`${id}-models`}>
          {models.map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
      ) : null}
    </div>
  );
}

function ConnectionCheck({ target, run }: { target: AITarget; run: () => Promise<ConnectionResult> }) {
  const [state, setState] = useState<{ busy: boolean; result: ConnectionResult | null }>({ busy: false, result: null });
  const check = async () => {
    setState({ busy: true, result: null });
    try {
      setState({ busy: false, result: await run() });
    } catch (e) {
      setState({ busy: false, result: { ok: false, message: e instanceof Error ? e.message : String(e) } });
    }
  };
  const r = state.result;
  return (
    <div className="mb-5 flex flex-wrap items-start gap-x-4 gap-y-2 rounded-lg bg-table/70 px-3 py-2.5">
      <Button onClick={check} disabled={state.busy} className="shrink-0">
        {state.busy ? "Sprawdzam…" : "Sprawdź połączenie"}
      </Button>
      <p className={`min-w-0 flex-1 basis-60 self-center text-sm ${r ? (r.ok ? "text-ok" : "text-marker") : "text-ink-soft"}`} aria-live="polite">
        {r ? (
          <>
            <span className="font-semibold">{r.ok ? "Działa. " : "Nie działa. "}</span>
            {r.message}
            {r.models && r.models.length > 0 && target !== "faces" && (
              <span className="mt-1 block text-ink-soft">
                Modele na serwerze: <span className="font-mono text-[0.8rem] text-ink">{r.models.join(", ")}</span>
              </span>
            )}
          </>
        ) : (
          "Użyje adresu wpisanego poniżej, także przed zapisaniem."
        )}
      </p>
    </div>
  );
}

export function Settings({ onSaved }: { onSaved: () => void }) {
  const [data, setData] = useState<SettingsData | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, Input>>({});
  const [resets, setResets] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [models, setModels] = useState<Partial<Record<AITarget, string[]>>>({});
  const toast = useToast();
  const barRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.settings().then(setData, (e) => setLoadError(e instanceof Error ? e.message : String(e)));
  }, []);

  const byKey = useMemo(() => new Map((data?.fields ?? []).map((f) => [f.key, f])), [data]);
  const dirtyKeys = useMemo(() => [...new Set([...Object.keys(draft), ...resets])], [draft, resets]);
  const dirty = dirtyKeys.length > 0;

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    // Powiadomienia nad paskiem zapisu, żeby nie zasłaniały przycisków.
    const root = document.documentElement.style;
    const bar = barRef.current;
    const observer = new ResizeObserver(() => bar && root.setProperty("--toast-bottom", `${bar.offsetHeight + 12}px`));
    if (bar) observer.observe(bar);
    return () => {
      window.removeEventListener("beforeunload", warn);
      observer.disconnect();
      root.removeProperty("--toast-bottom");
    };
  }, [dirty]);

  if (loadError) return <Notice tone="error">{loadError}</Notice>;
  if (!data) return <p className="text-ink-soft">Wczytuję ustawienia…</p>;

  const original = (f: SettingField) => toInput(f, f.value);
  const current = (f: SettingField): Input =>
    f.key in draft ? draft[f.key] : resets.has(f.key) ? toInput(f, f.fallback) : original(f);

  const change = (f: SettingField, v: Input) => {
    setErrors(({ [f.key]: _, ...rest }) => rest);
    setResets((r) => {
      if (!r.has(f.key)) return r;
      const next = new Set(r);
      next.delete(f.key);
      return next;
    });
    setDraft(({ [f.key]: _, ...rest }) => (v === original(f) && f.kind !== "secret" ? rest : f.kind === "secret" && v === "" ? rest : { ...rest, [f.key]: v }));
  };

  const reset = (f: SettingField) => {
    setDraft(({ [f.key]: _, ...rest }) => rest);
    setErrors(({ [f.key]: _, ...rest }) => rest);
    if (f.source === "app") setResets((r) => new Set(r).add(f.key));
  };

  const discard = () => {
    setDraft({});
    setResets(new Set());
    setErrors({});
  };

  const restarts = [...new Set(dirtyKeys.flatMap((k) => byKey.get(k)?.restarts ?? []))];

  const save = async () => {
    const changes: Record<string, SettingValue> = {};
    for (const [key, v] of Object.entries(draft)) {
      const f = byKey.get(key);
      if (f) changes[key] = payload(f, v);
    }
    setSaving(true);
    try {
      const result = await api.saveSettings(changes, [...resets].filter((k) => !(k in changes)));
      setData(result);
      discard();
      onSaved();
      const n = result.changed?.length ?? 0;
      const restarted = (result.restarted ?? []).map((s) => STAGE_NAMES[s]);
      toast(
        n === 0
          ? "Zapisano. Wartości się nie zmieniły."
          : `Zapisano ${n === 1 ? "1 zmianę" : `${n} zmiany`}.${restarted.length ? ` Uruchomiono ponownie: ${restarted.join(", ")}.` : ""}`,
      );
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && e.detail && typeof e.detail === "object" && "errors" in e.detail) {
        const errs = (e.detail as { errors: Record<string, string> }).errors;
        setErrors(errs);
        const first = Object.keys(errs).find((k) => byKey.has(k));
        if (first) document.getElementById(`s-${first}`)?.focus();
        toast("Nie zapisano. Popraw pola zaznaczone na czerwono.", "error");
      } else toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setSaving(false);
    }
  };

  const testConnection = (target: AITarget) => async () => {
    const val = (k: string) => {
      const f = byKey.get(`${target}.${k}`);
      return f ? String(current(f)).trim() : "";
    };
    const keyField = byKey.get(`${target}.api_key`);
    const result = await api.testConnection({
      target,
      host: val("host"),
      port: Number(val("port")),
      model: target === "faces" ? undefined : val("model") || undefined,
      api_key: keyField && keyField.key in draft ? String(draft[keyField.key]) : undefined,
    });
    if (result.models) setModels((m) => ({ ...m, [target]: result.models }));
    return result;
  };

  const sourceCounts = data.fields.reduce(
    (acc, f) => ({ ...acc, [f.source]: (acc[f.source] ?? 0) + 1 }),
    {} as Record<string, number>,
  );

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-8 pb-24 lg:grid-cols-[14rem_minmax(0,1fr)]">
      <aside className="lg:sticky lg:top-6 lg:self-start">
        <h1 className="text-2xl font-bold font-stretch-[108%]">Ustawienia</h1>
        <p className="mt-2 text-sm text-ink-soft">
          Zmiany zapisują się w bazie i mają pierwszeństwo przed plikiem .env. „Przywróć” usuwa zmianę i wraca do wartości z .env albo domyślnej.
        </p>
        <p className="mt-3 text-sm text-ink-soft">
          {sourceCounts.app ?? 0} zmienionych tutaj, {sourceCounts.env ?? 0} z .env.
        </p>
        <nav aria-label="Grupy ustawień" className="mt-5 hidden flex-col gap-0.5 lg:flex">
          {[...data.groups, { id: "env-only", label: "Tylko w pliku .env", help: "" }].map((g) => {
            const pending = data.fields.some((f) => f.group === g.id && dirtyKeys.includes(f.key));
            return (
              <a
                key={g.id}
                href={`#/ustawienia`}
                onClick={(e) => {
                  e.preventDefault();
                  document.getElementById(`group-${g.id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}
                className="flex items-center justify-between rounded-md px-2 py-1.5 text-sm text-ink-soft hover:bg-sheet hover:text-ink"
              >
                {g.label}
                {pending && <span className="h-2 w-2 rounded-full bg-marker" aria-label="niezapisane zmiany" />}
              </a>
            );
          })}
        </nav>
      </aside>

      <div className="flex max-w-4xl flex-col gap-6">
        {data.groups.map((g) => {
          const target = AI_GROUPS[g.id];
          const fields = data.fields.filter((f) => f.group === g.id);
          return (
            <section key={g.id} id={`group-${g.id}`} className="scroll-mt-6">
              <Panel title={g.label} aside={<span className="text-sm text-ink-soft">{g.help}</span>}>
                {target && <ConnectionCheck target={target} run={testConnection(target)} />}
                <ul className="flex flex-col divide-y divide-line/70">
                  {fields.map((f) => {
                    const isDirty = dirtyKeys.includes(f.key);
                    const pendingReset = resets.has(f.key);
                    const canReset = (f.source === "app" && !pendingReset) || f.key in draft;
                    return (
                      <li
                        key={f.key}
                        className={`grid grid-cols-[minmax(0,1fr)] gap-x-6 gap-y-2 py-3.5 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_minmax(0,20rem)] ${
                          isDirty ? "-ml-5 border-l-[3px] border-l-marker pl-[calc(1.25rem-3px)]" : ""
                        }`}
                      >
                        <div>
                          <label htmlFor={`s-${f.key}`} className="font-semibold">
                            {f.label}
                          </label>
                          {f.help && (
                            <p id={`s-${f.key}-help`} className="mt-0.5 max-w-prose text-sm text-ink-soft">
                              {f.help}
                            </p>
                          )}
                          <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-soft">
                            <SourceTag field={f} pendingReset={pendingReset} />
                            <span className="font-mono">{f.env}</span>
                          </p>
                        </div>
                        <div className="flex flex-col gap-1.5">
                          <FieldInput field={f} value={current(f)} error={errors[f.key]} models={target ? models[target] : undefined} onChange={(v) => change(f, v)} />
                          {errors[f.key] && (
                            <p id={`s-${f.key}-err`} className="text-sm font-semibold text-marker">
                              {errors[f.key]}
                            </p>
                          )}
                          {pendingReset && <p className="text-xs text-marker">Po zapisaniu wróci {f.fallback_source === "env" ? "wartość z .env" : "wartość domyślna"}.</p>}
                          {canReset && (
                            <button type="button" onClick={() => reset(f)} className="self-start text-xs text-ink-soft underline-offset-4 hover:text-ink hover:underline">
                              {f.key in draft && f.source !== "app"
                                ? "Cofnij zmianę"
                                : `Przywróć ${f.fallback_source === "env" ? "z .env" : "domyślne"}${f.kind === "secret" ? "" : `: ${display(f, f.fallback)}`}`}
                            </button>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </Panel>
            </section>
          );
        })}

        <section id="group-env-only" className="scroll-mt-6">
          <Panel title="Tylko w pliku .env" aside={<span className="text-sm text-ink-soft">Zmiana wymaga edycji .env i ponownego uruchomienia.</span>}>
            <dl className="grid grid-cols-[minmax(0,1fr)] gap-x-6 gap-y-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]">
              {data.env_only.map((e) => (
                <div key={e.env} className="contents">
                  <dt>
                    <span className="font-semibold">{e.label}</span>
                    <span className="block text-sm text-ink-soft">{e.help}</span>
                    <span className="font-mono text-xs text-ink-soft">{e.env}</span>
                  </dt>
                  <dd className="self-center font-mono text-[0.8rem] break-all">{e.value}</dd>
                </div>
              ))}
            </dl>
          </Panel>
        </section>
      </div>

      {dirty && (
        <div ref={barRef} className="fixed inset-x-0 bottom-0 z-40 border-t border-ink/20 bg-sheet/95 backdrop-blur-sm">
          <div className="mx-auto flex max-w-[96rem] flex-wrap items-center justify-end gap-x-4 gap-y-2 px-4 py-3 sm:px-6">
            <p className="w-full min-w-0 text-sm sm:w-auto sm:flex-1">
              <span className="font-semibold">
                {dirtyKeys.length === 1 ? "1 niezapisana zmiana" : `${dirtyKeys.length} niezapisane zmiany`}
              </span>
              {restarts.length > 0 && (
                <span className="block text-ink-soft sm:inline">
                  {" "}
                  Zapis uruchomi ponownie: {restarts.map((s) => STAGE_NAMES[s]).join(", ")}. Przerwane zdjęcia wrócą do kolejki.
                </span>
              )}
            </p>
            <Button variant="quiet" onClick={discard} disabled={saving}>
              Anuluj
            </Button>
            <Button variant="primary" onClick={save} disabled={saving}>
              {saving ? "Zapisuję…" : "Zapisz zmiany"}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
