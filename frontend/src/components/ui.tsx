import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ComponentPropsWithRef,
  type ReactNode,
} from "react";

// --- Przyciski ---------------------------------------------------------------

type Variant = "primary" | "secondary" | "danger" | "quiet";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-ink text-table-deep hover:bg-white border border-ink",
  secondary: "bg-field text-ink border border-line hover:border-ink/40 hover:bg-[#2e3236]",
  danger: "bg-marker-strong text-white border border-marker-strong hover:brightness-110",
  quiet: "text-ink-soft hover:text-ink underline-offset-4 hover:underline border border-transparent",
};

export function Button({
  variant = "secondary",
  className = "",
  ...props
}: ComponentPropsWithRef<"button"> & { variant?: Variant }) {
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-semibold transition-[color,background-color,border-color,filter] duration-150 disabled:cursor-not-allowed disabled:opacity-40 ${VARIANTS[variant]} ${className}`}
      {...props}
    />
  );
}

// --- Pasek postępu -----------------------------------------------------------

export function Progress({ value, max, tone = "ink" }: { value: number; max: number; tone?: "ink" | "marker" }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-table-deep" role="progressbar" aria-valuenow={value} aria-valuemax={max}>
      <div className={`h-full rounded-full ${tone === "marker" ? "bg-marker" : "bg-ink"}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

// --- Okno modalne ------------------------------------------------------------

export function Modal({
  title,
  children,
  onClose,
  actions,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  actions: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("button")?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previous?.focus?.();
    };
  }, [onClose]);
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div ref={ref} role="alertdialog" aria-modal="true" aria-labelledby="modal-title" className="w-full max-w-md rounded-xl border border-line bg-sheet p-6 shadow-[0_20px_60px_-20px_rgb(0_0_0/0.5)]">
        <h2 id="modal-title" className="text-xl font-bold font-stretch-[108%]">
          {title}
        </h2>
        <div className="mt-3 text-ink-soft">{children}</div>
        <div className="mt-6 flex flex-wrap justify-end gap-2">{actions}</div>
      </div>
    </div>
  );
}

// --- Powiadomienia -----------------------------------------------------------

interface Toast {
  id: number;
  text: string;
  tone: "info" | "error";
}

const ToastContext = createContext<(text: string, tone?: Toast["tone"]) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const push = useCallback((text: string, tone: Toast["tone"] = "info") => {
    const id = nextId.current++;
    setToasts((t) => [...t.slice(-3), { id, text, tone }]);
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), tone === "error" ? 8000 : 4500);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed right-4 bottom-[var(--toast-bottom,1rem)] z-[60] flex max-w-sm flex-col gap-2" aria-live="polite">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`pointer-events-auto rounded-xl px-4 py-3 text-sm shadow-[0_12px_40px_-12px_rgb(0_0_0/0.8)] ${t.tone === "error" ? "bg-marker-strong text-white" : "border border-line bg-field text-ink"}`}
          >
            {t.text}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);

// --- Drobne ------------------------------------------------------------------

export function Notice({ tone = "info", children }: { tone?: "info" | "error"; children: ReactNode }) {
  return (
    <p className={`rounded-lg border px-3 py-2 text-sm ${tone === "error" ? "border-marker/40 bg-marker-wash text-marker" : "border-line bg-sheet text-ink-soft"}`}>
      {children}
    </p>
  );
}

export function Panel({ title, aside, children, className = "" }: { title: string; aside?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-line bg-sheet ${className}`}>
      <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line px-5 py-3.5">
        <h2 className="text-base font-bold font-stretch-[108%]">{title}</h2>
        {aside}
      </header>
      <div className="p-5">{children}</div>
    </section>
  );
}
