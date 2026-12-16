import type { Stats } from "../api/types";
import { num } from "../lib/format";

/** Bilans całego archiwum: ile wszystkiego, ile czystych, śmieci i powtórzeń. */
export function Ledger({ stats }: { stats: Stats }) {
  const s = stats.photos_by_status;
  const clean = s.PHOTO + s.ANALYZED + s.KEPT;
  const parts = [
    { key: "clean", label: "Czyste zdjęcia", value: clean, bar: "bg-ink" },
    { key: "pending", label: "Czeka na odsiew", value: s.NEW, bar: "hatch" },
    { key: "trash", label: "Śmieci", value: s.TRASH_CANDIDATE, bar: "bg-marker" },
    { key: "dups", label: "Duplikaty", value: s.DUPLICATE, bar: "hatch-marker" },
    { key: "deleted", label: "Usunięte", value: s.DELETED, bar: "bg-line" },
  ];
  const total = Math.max(1, stats.photos_total);
  const counters = [
    { label: "Wszystkie", value: stats.photos_total, swatch: "border border-ink/50 bg-white" },
    { label: "Czyste zdjęcia", value: clean, swatch: "bg-ink" },
    { label: "Śmieci", value: s.TRASH_CANDIDATE, swatch: "bg-marker" },
    { label: "Duplikaty", value: s.DUPLICATE, swatch: "hatch-marker" },
  ];
  return (
    <div>
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        {counters.map((c) => (
          <div key={c.label} className="flex items-baseline gap-2">
            <dt className="order-2 flex items-center gap-1.5 text-sm text-ink-soft">
              <span className={`inline-block h-2.5 w-2.5 rounded-[2px] ${c.swatch}`} aria-hidden="true" />
              {c.label}
            </dt>
            <dd className="order-1 text-2xl font-bold tabular-nums font-stretch-[88%]">{num(c.value)}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-2 flex h-2 w-full overflow-hidden rounded-[2px] bg-table-deep" aria-hidden="true">
        {parts.map((p) => (p.value ? <div key={p.key} className={p.bar} style={{ width: `${(p.value / total) * 100}%` }} title={`${p.label}: ${num(p.value)}`} /> : null))}
      </div>
    </div>
  );
}
