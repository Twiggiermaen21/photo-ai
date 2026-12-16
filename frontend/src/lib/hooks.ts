import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

/** Odpytuje `load` co `intervalMs` (wstrzymane, gdy karta jest w tle). */
export function usePolling<T>(load: () => Promise<T>, intervalMs: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;

  const refresh = useCallback(async () => {
    try {
      setData(await loadRef.current());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    let timer: number | undefined;
    let stopped = false;
    const tick = async () => {
      if (!document.hidden) await refresh();
      if (!stopped) timer = window.setTimeout(tick, intervalMs);
    };
    tick();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [refresh, intervalMs]);

  return { data, error, refresh };
}

/** true, gdy element pojawił się w (powiększonym) widoku – do leniwego ładowania. */
export function useInView<T extends Element>(rootMargin = "400px") {
  const ref = useRef<T | null>(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || inView) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setInView(true);
          observer.disconnect();
        }
      },
      { rootMargin },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [inView, rootMargin]);
  return { ref, inView };
}

/** Prosty routing po hashu (#/import, #/photos, ...). */
export function useHashRoute<R extends string>(routes: readonly R[], fallback: R): [R, (r: R) => void] {
  const read = () => {
    const h = window.location.hash.replace(/^#\/?/, "") as R;
    return routes.includes(h) ? h : fallback;
  };
  const [route, setRoute] = useState<R>(read);
  useEffect(() => {
    const onHash = () => setRoute(read());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  });
  const navigate = useCallback((r: R) => {
    window.location.hash = `/${r}`;
  }, []);
  return [route, navigate];
}

/** Powiadomienia nad przyklejonym dolnym paskiem (np. „Usuń zaznaczone”), żeby go nie zasłaniały. */
export function useToastsAbove(bar: RefObject<HTMLElement | null>, active: boolean) {
  useEffect(() => {
    const el = bar.current;
    if (!active || !el) return;
    const root = document.documentElement.style;
    const observer = new ResizeObserver(() => root.setProperty("--toast-bottom", `${el.offsetHeight + 12}px`));
    observer.observe(el);
    return () => {
      observer.disconnect();
      root.removeProperty("--toast-bottom");
    };
  }, [bar, active]);
}
