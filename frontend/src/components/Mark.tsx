import { useLayoutEffect, useRef, useState } from "react";

// Ślady czerwonej kredki, jak na stykówce: kółko = zostaje, krzyżyk = odłożone.
// Ścieżki są celowo nierówne, żeby wyglądały na rysowane ręką (współrzędne 0..100).

const CIRCLE =
  "M 30 9 C 52 2, 88 4, 96 30 C 103 55, 92 88, 60 94 C 30 99, 6 82, 5 55 C 4 30, 18 12, 44 7 C 52 6, 58 7, 63 9";
const CROSS_A = "M 9 11 C 30 32, 62 63, 93 91";
const CROSS_B = "M 91 8 C 70 30, 38 60, 8 93";

export type MarkKind = "keep" | "reject";

/** Przelicza ścieżkę z układu 0..100 na piksele (liczby w ścieżce idą parami x, y). */
function scalePath(d: string, w: number, h: number): string {
  let i = 0;
  return d.replace(/-?\d+(\.\d+)?/g, (n) => ((i++ % 2 === 0 ? (+n * w) / 100 : (+n * h) / 100).toFixed(1)));
}

/*
  Rysujemy w prawdziwych pikselach elementu (viewBox = jego rozmiar), a nie w rozciągniętym
  viewBox 0..100: wtedy grubość kreski jest równa w obu kierunkach bez vector-effect,
  a animacja stroke-dasharray z pathLength=1 działa poprawnie (z non-scaling-stroke
  Chrome rysował krzyżyk w kawałkach).
*/
export function Mark({ kind, draw = false, delay = 0 }: { kind: MarkKind; draw?: boolean; delay?: number }) {
  const ref = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      if (r.width && r.height) setSize((s) => (s && Math.abs(s.w - r.width) < 0.5 && Math.abs(s.h - r.height) < 0.5 ? s : { w: r.width, h: r.height }));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const paths = kind === "keep" ? [CIRCLE] : [CROSS_A, CROSS_B];
  return (
    <svg
      ref={ref}
      className={`mark mark--${kind}${draw ? " mark--draw" : ""}`}
      viewBox={size ? `0 0 ${size.w} ${size.h}` : "0 0 100 100"}
      aria-hidden="true"
      style={{ ["--mark-delay" as string]: `${delay}ms` }}
    >
      {size &&
        paths.map((d, i) => (
          <path
            key={d}
            d={scalePath(d, size.w, size.h)}
            pathLength={1}
            // na miniaturze ~5 px, na dużym podglądzie proporcjonalnie grubiej
            style={{ ["--stroke-index" as string]: i, strokeWidth: `${Math.max(4, Math.min(size.w, size.h) / 60)}px` }}
          />
        ))}
    </svg>
  );
}
