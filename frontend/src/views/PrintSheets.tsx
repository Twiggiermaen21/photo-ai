import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { Archive, Photo, PhotoStatus, PrintFit, PrintFormat, PrintFormatKey } from "../api/types";
import { Print, useThumb } from "../components/Print";
import { Button, Notice, Panel, useToast } from "../components/ui";
import { count, date, fileName, fromLocal, num } from "../lib/format";
import { useInView, usePolling } from "../lib/hooks";

const PAGE = 96;
const SHEETS_SHOWN = 12;
const GOOD: readonly PhotoStatus[] = ["PHOTO", "KEPT", "ANALYZED"];
const LIST_KEY = "photo-ai.printList";
const OPTIONS_KEY = "photo-ai.printOptions";

interface ListItem {
  id: number;
  copies: number;
  name: string;
  taken_at: string | null;
}

interface Options {
  format: PrintFormatKey;
  fit: PrintFit;
  cutMarks: boolean;
}

function stored<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
  } catch {
    return fallback;
  }
}

function storedList(): ListItem[] {
  try {
    const raw = JSON.parse(localStorage.getItem(LIST_KEY) ?? "[]");
    return Array.isArray(raw) ? raw.filter((i) => Number.isInteger(i?.id) && Number.isInteger(i?.copies)) : [];
  } catch {
    return [];
  }
}

// --- Podgląd kartki -----------------------------------------------------------

/** Odbitka w komórce kartki: obrócona do orientacji komórki, przycięta albo z białym marginesem – jak w PDF. */
function SheetCell({ id, cellLandscape, ratio, fit }: { id: number; cellLandscape: boolean; ratio: number; fit: PrintFit }) {
  const { ref, inView } = useInView<HTMLDivElement>();
  const url = useThumb(id, 320, inView);
  const [landscape, setLandscape] = useState<boolean | null>(null);
  const rotate = landscape !== null && landscape !== cellLandscape;
  const style = rotate
    ? { width: `${100 / ratio}%`, height: `${100 * ratio}%`, transform: "translate(-50%, -50%) rotate(-90deg)" }
    : { width: "100%", height: "100%", transform: "translate(-50%, -50%)" };
  return (
    <div ref={ref} className="absolute inset-0 overflow-hidden bg-white">
      {url && (
        <img
          src={url}
          alt=""
          draggable={false}
          onLoad={(e) => {
            const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
            setLandscape(w === h ? cellLandscape : w > h);
          }}
          className={`absolute top-1/2 left-1/2 max-w-none ${fit === "fill" ? "object-cover" : "object-contain"}`}
          style={style}
        />
      )}
    </div>
  );
}

function CutMarks({ f }: { f: PrintFormat }) {
  const [pw, ph] = f.paper;
  const gap = 1.5;
  const len = 7;
  const xs = Array.from({ length: f.cols + 1 }, (_, c) => f.origin_x + c * f.cell_w);
  const ys = Array.from({ length: f.rows + 1 }, (_, r) => f.origin_y + r * f.cell_h);
  const top = ys[0];
  const bottom = ys[ys.length - 1];
  const left = xs[0];
  const right = xs[xs.length - 1];
  const lines = [
    ...xs.flatMap((x) => [
      [x, Math.max(0, top - gap - len), x, top - gap],
      [x, bottom + gap, x, Math.min(ph, bottom + gap + len)],
    ]),
    ...ys.flatMap((y) => [
      [Math.max(0, left - gap - len), y, left - gap, y],
      [right + gap, y, Math.min(pw, right + gap + len), y],
    ]),
  ];
  return (
    <svg viewBox={`0 0 ${pw} ${ph}`} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden="true">
      {lines.map(([x1, y1, x2, y2], i) => (
        <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke="#777" strokeWidth={0.6} />
      ))}
    </svg>
  );
}

function Sheet({ f, ids, n, fit, cutMarks }: { f: PrintFormat; ids: number[]; n: number; fit: PrintFit; cutMarks: boolean }) {
  const [pw, ph] = f.paper;
  const pct = (v: number, of: number) => `${(v / of) * 100}%`;
  return (
    <figure className="w-40 shrink-0 sm:w-44">
      <div className="relative w-full bg-[#f4f3ef] shadow-[0_6px_18px_rgb(0_0_0/0.45)]" style={{ aspectRatio: `${pw} / ${ph}` }}>
        {Array.from({ length: f.per_page }, (_, i) => {
          const row = Math.floor(i / f.cols);
          const col = i % f.cols;
          const id = ids[i];
          return (
            <div
              key={i}
              className={`absolute ${id === undefined ? "border border-dashed border-[#c9c7c0]" : ""}`}
              style={{
                left: pct(f.origin_x + col * f.cell_w, pw),
                top: pct(f.origin_y + row * f.cell_h, ph),
                width: pct(f.cell_w, pw),
                height: pct(f.cell_h, ph),
              }}
            >
              {id !== undefined && <SheetCell id={id} cellLandscape={f.cell_w >= f.cell_h} ratio={f.cell_w / f.cell_h} fit={fit} />}
            </div>
          );
        })}
        {cutMarks && <CutMarks f={f} />}
      </div>
      <figcaption className="mt-2 text-xs tabular-nums text-ink-soft">Kartka {n}</figcaption>
    </figure>
  );
}

// --- Lista do druku -----------------------------------------------------------

function ListThumb({ id }: { id: number }) {
  const { ref, inView } = useInView<HTMLSpanElement>();
  const url = useThumb(id, 320, inView);
  return (
    <span ref={ref} className="block h-12 w-16 shrink-0 overflow-hidden rounded bg-table">
      {url && <img src={url} alt="" className="h-full w-full object-cover" draggable={false} />}
    </span>
  );
}

function Stepper({ value, onChange, label }: { value: number; onChange: (v: number) => void; label: string }) {
  return (
    <span className="inline-flex items-center rounded-lg border border-line bg-field" role="group" aria-label={`Liczba odbitek: ${label}`}>
      <button type="button" className="px-2.5 py-1 text-ink-soft hover:text-ink disabled:opacity-30" disabled={value <= 1} onClick={() => onChange(value - 1)} aria-label="Jedna odbitka mniej">
        −
      </button>
      <span className="min-w-[2ch] text-center text-sm font-semibold tabular-nums">{value}</span>
      <button type="button" className="px-2.5 py-1 text-ink-soft hover:text-ink disabled:opacity-30" disabled={value >= 50} onClick={() => onChange(value + 1)} aria-label="Jedna odbitka więcej">
        +
      </button>
    </span>
  );
}

// --- Zakładka ----------------------------------------------------------------

interface Props {
  archives: Archive[];
}

/** Zakładka 5: odbitki ułożone na kartkach A4 do wydruku na zwykłej drukarce i pocięcia. */
export function PrintSheets({ archives }: Props) {
  const toast = useToast();
  const formats = usePolling(api.printFormats, 600000);
  const persons = usePolling(api.persons, 30000);
  const [list, setList] = useState<ListItem[]>(storedList);
  const [options, setOptions] = useState<Options>(() => stored<Options>(OPTIONS_KEY, { format: "10x15", fit: "fill", cutMarks: true }));
  const [personId, setPersonId] = useState<number | null>(null);
  const [archiveId, setArchiveId] = useState<number | null>(null);
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [making, setMaking] = useState(false);
  const [pdf, setPdf] = useState<{ url: string; name: string; sheets: number } | null>(null);
  const request = useRef(0);

  useEffect(() => localStorage.setItem(LIST_KEY, JSON.stringify(list)), [list]);
  useEffect(() => localStorage.setItem(OPTIONS_KEY, JSON.stringify(options)), [options]);
  useEffect(() => () => {
    if (pdf) URL.revokeObjectURL(pdf.url);
  }, [pdf]);

  const load = useCallback(
    async (offset = 0) => {
      const id = ++request.current;
      setLoading(true);
      try {
        const page = await api.photos({ status: GOOD, person_id: personId, archive_id: archiveId, sort: "taken", limit: PAGE, offset });
        if (id !== request.current) return;
        setPhotos((prev) => (offset ? [...prev, ...page.items] : page.items));
        setTotal(page.total);
      } catch (e) {
        if (id === request.current) toast(e instanceof Error ? e.message : String(e), "error");
      } finally {
        if (id === request.current) setLoading(false);
      }
    },
    [personId, archiveId, toast],
  );

  useEffect(() => {
    load(0);
  }, [load]);

  const format = formats.data?.find((f) => f.key === options.format) ?? null;
  const inList = useMemo(() => new Set(list.map((i) => i.id)), [list]);
  const prints = list.reduce((n, i) => n + i.copies, 0);
  const sequence = useMemo(() => list.flatMap((i) => Array.from({ length: i.copies }, () => i.id)), [list]);
  const sheets = useMemo(() => {
    if (!format) return [];
    const out: number[][] = [];
    for (let i = 0; i < sequence.length; i += format.per_page) out.push(sequence.slice(i, i + format.per_page));
    return out;
  }, [sequence, format]);
  const freeSlots = format && sheets.length ? sheets.length * format.per_page - prints : 0;

  const changed = () => setPdf(null);
  const setOption = <K extends keyof Options>(key: K, value: Options[K]) => {
    setOptions((o) => ({ ...o, [key]: value }));
    changed();
  };
  const toItem = (p: Photo): ListItem => ({ id: p.id, copies: 1, name: fileName(p.path_in_archive), taken_at: p.taken_at });
  const toggle = (p: Photo) => {
    setList((l) => (l.some((i) => i.id === p.id) ? l.filter((i) => i.id !== p.id) : [...l, toItem(p)]));
    changed();
  };
  const addVisible = () => {
    setList((l) => {
      const have = new Set(l.map((i) => i.id));
      return [...l, ...photos.filter((p) => !have.has(p.id)).map(toItem)];
    });
    changed();
  };
  const setCopies = (id: number, copies: number) => {
    setList((l) => l.map((i) => (i.id === id ? { ...i, copies } : i)));
    changed();
  };
  const remove = (ids: number[]) => {
    const drop = new Set(ids);
    setList((l) => l.filter((i) => !drop.has(i.id)));
    changed();
  };

  const make = async () => {
    setMaking(true);
    try {
      const { blob, name } = await api.printPdf({
        items: list.map(({ id, copies }) => ({ id, copies })),
        format: options.format,
        fit: options.fit,
        cut_marks: options.cutMarks,
      });
      const url = URL.createObjectURL(blob);
      setPdf({ url, name, sheets: sheets.length });
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.click();
    } catch (e) {
      const missing = e instanceof ApiError && e.detail && typeof e.detail === "object" && "missing" in e.detail ? (e.detail as { missing: number[] }).missing : [];
      if (missing.length) {
        remove(missing);
        toast(`${e instanceof Error ? e.message : ""} Usunąłem ${count(missing.length, "zdjęcie", "zdjęcia", "zdjęć")} z listy – spróbuj jeszcze raz.`, "error");
      } else toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setMaking(false);
    }
  };

  const personList = persons.data ?? [];
  const archiveList = archives.filter((a) => a.status === "DONE");
  const choice = (active: boolean) =>
    `rounded-lg border px-3 py-1.5 text-sm font-semibold transition-colors ${active ? "border-ink bg-ink text-table-deep" : "border-line bg-field text-ink hover:border-ink/40"}`;

  return (
    <div className="space-y-8">
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div>
          <p className="max-w-[62ch] text-lg leading-snug">
            Wybierz zdjęcia, a ułożę je na kartkach A4 tak, żeby po wydruku na zwykłej drukarce wystarczyło je pociąć. Odbitki
            stykają się krawędziami, więc jedno cięcie rozdziela dwa zdjęcia, a kreski na marginesach pokazują, gdzie ciąć.
          </p>

          <div className="mt-6 space-y-5">
            <fieldset>
              <legend className="text-sm font-semibold">Rozmiar odbitki</legend>
              <div className="mt-2 flex flex-wrap gap-2">
                {(formats.data ?? []).map((f) => (
                  <button key={f.key} type="button" className={choice(f.key === options.format)} aria-pressed={f.key === options.format} onClick={() => setOption("format", f.key)}>
                    {f.label}
                    <span className={`ml-2 font-normal ${f.key === options.format ? "text-table-deep/70" : "text-ink-soft"}`}>
                      {f.per_page} na kartce
                    </span>
                  </button>
                ))}
              </div>
            </fieldset>

            <fieldset>
              <legend className="text-sm font-semibold">Kadrowanie</legend>
              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" className={choice(options.fit === "fill")} aria-pressed={options.fit === "fill"} onClick={() => setOption("fit", "fill")}>
                  Przytnij do formatu
                </button>
                <button type="button" className={choice(options.fit === "fit")} aria-pressed={options.fit === "fit"} onClick={() => setOption("fit", "fit")}>
                  Całe zdjęcie z białym paskiem
                </button>
              </div>
              <p className="mt-2 max-w-[62ch] text-xs text-ink-soft">
                Zdjęcia z telefonu mają zwykle proporcje 4:3, a odbitka 10 × 15 – 3:2. Przycięcie zabiera kawałek góry i dołu, tak jak w
                fotolabie; druga opcja zostawia całe zdjęcie i wąski biały pasek.
              </p>
            </fieldset>

            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={options.cutMarks} onChange={(e) => setOption("cutMarks", e.target.checked)} className="h-4 w-4 accent-[var(--color-marker)]" />
              Kreski do cięcia na marginesach
            </label>
          </div>
        </div>

        <Panel
          title="Do druku"
          aside={
            list.length > 0 && (
              <Button variant="quiet" onClick={() => remove(list.map((i) => i.id))}>
                Wyczyść listę
              </Button>
            )
          }
        >
          {list.length === 0 ? (
            <p className="text-sm text-ink-soft">Lista jest pusta. Kliknij zdjęcia poniżej, żeby je dodać.</p>
          ) : (
            <>
              <p className="text-sm">
                <span className="font-semibold">{count(prints, "odbitka", "odbitki", "odbitek")}</span> na{" "}
                <span className="font-semibold">{count(sheets.length, "kartce", "kartkach", "kartkach")} A4</span>
                {freeSlots > 0 && <span className="text-ink-soft">; na ostatniej zostaje miejsce na {freeSlots}</span>}
              </p>
              <ul className="mt-3 max-h-80 space-y-2 overflow-y-auto pr-1">
                {list.map((i) => (
                  <li key={i.id} className="flex items-center gap-3">
                    <ListThumb id={i.id} />
                    <span className="min-w-0 flex-1 text-xs leading-snug">
                      <span className="block truncate font-semibold text-ink" title={i.name}>
                        {i.name}
                      </span>
                      <span className="text-ink-soft">{i.taken_at ? date(fromLocal(i.taken_at)) : "bez daty"}</span>
                    </span>
                    <Stepper value={i.copies} onChange={(v) => setCopies(i.id, v)} label={i.name} />
                    <Button variant="quiet" className="px-1.5" onClick={() => remove([i.id])} aria-label={`Usuń z listy: ${i.name}`}>
                      ✕
                    </Button>
                  </li>
                ))}
              </ul>
            </>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-4">
            <Button variant="primary" disabled={!list.length || making || prints > 500} onClick={make}>
              {making ? "Przygotowuję PDF…" : `Pobierz PDF do druku${sheets.length ? ` (${count(sheets.length, "kartka", "kartki", "kartek")})` : ""}`}
            </Button>
            {pdf && (
              <a href={pdf.url} target="_blank" rel="noreferrer" className="text-sm font-semibold underline underline-offset-4 hover:text-white">
                Otwórz {pdf.name}
              </a>
            )}
          </div>
          {prints > 500 && <p className="mt-2 text-xs text-marker">Jeden PDF mieści najwyżej 500 odbitek – podziel listę.</p>}
          <p className="mt-3 text-xs leading-relaxed text-ink-soft">
            W oknie drukowania wybierz papier A4 i skalę <span className="font-semibold text-ink">100% / Rzeczywisty rozmiar</span>, nie
            „Dopasuj do strony” – inaczej odbitki wyjdą mniejsze niż {format?.label ?? "zaplanowane"}. Na papierze fotograficznym A4
            wyjdą najładniej.
          </p>
        </Panel>
      </div>

      {format && sheets.length > 0 && (
        <section aria-labelledby="sheets-title">
          <h2 id="sheets-title" className="text-xl font-bold font-stretch-[108%]">
            Ułożenie na kartkach
            <span className="ml-2 text-base font-normal tabular-nums text-ink-soft">{num(sheets.length)}</span>
          </h2>
          <div className="mt-4 flex flex-wrap gap-6">
            {sheets.slice(0, SHEETS_SHOWN).map((ids, i) => (
              <Sheet key={i} f={format} ids={ids} n={i + 1} fit={options.fit} cutMarks={options.cutMarks} />
            ))}
            {sheets.length > SHEETS_SHOWN && (
              <p className="self-center text-sm text-ink-soft">i {count(sheets.length - SHEETS_SHOWN, "kolejna kartka", "kolejne kartki", "kolejnych kartek")}</p>
            )}
          </div>
        </section>
      )}

      <section aria-labelledby="pick-title">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="pick-title" className="text-xl font-bold font-stretch-[108%]">
            Wybierz zdjęcia
            <span className="ml-2 text-base font-normal tabular-nums text-ink-soft">{num(total)}</span>
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            {personList.length > 0 && (
              <select
                value={personId ?? ""}
                onChange={(e) => setPersonId(e.target.value ? Number(e.target.value) : null)}
                className="rounded-lg border border-line bg-field px-2.5 py-1.5 text-sm"
                aria-label="Osoba"
              >
                <option value="">Wszystkie osoby</option>
                {personList.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name || p.folder_name.replace("_", " ")}
                  </option>
                ))}
              </select>
            )}
            {archiveList.length > 1 && (
              <select
                value={archiveId ?? ""}
                onChange={(e) => setArchiveId(e.target.value ? Number(e.target.value) : null)}
                className="max-w-[16rem] rounded-lg border border-line bg-field px-2.5 py-1.5 text-sm"
                aria-label="Archiwum"
              >
                <option value="">Wszystkie archiwa</option>
                {archiveList.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.label || fileName(a.path)}
                  </option>
                ))}
              </select>
            )}
            <Button disabled={!photos.length || photos.every((p) => inList.has(p.id))} onClick={addVisible}>
              Dodaj widoczne ({num(photos.filter((p) => !inList.has(p.id)).length)})
            </Button>
          </div>
        </div>
        {!loading && photos.length === 0 ? (
          <div className="mt-4 max-w-[60ch]">
            <Notice>Nie ma tu jeszcze dobrych zdjęć. Pojawią się po rozpakowaniu archiwów (zakładka 1) i odsiewie śmieci (zakładka 2).</Notice>
          </div>
        ) : (
          <ul className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(9.5rem,1fr))] gap-x-5 gap-y-6">
            {photos.map((p) => (
              <li key={p.id}>
                <Print
                  photo={p}
                  selected={inList.has(p.id)}
                  selectLabel="Dodaj do druku"
                  onClick={toggle}
                  caption={<span className="block font-semibold text-ink">{p.taken_at ? date(fromLocal(p.taken_at)) : "bez daty"}</span>}
                />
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
    </div>
  );
}
