// Ślady czerwonej kredki, jak na stykówce: kółko = zostaje, krzyżyk = odłożone.
// Ścieżki są celowo nierówne, żeby wyglądały na rysowane ręką.

const CIRCLE =
  "M 30 9 C 52 2, 88 4, 96 30 C 103 55, 92 88, 60 94 C 30 99, 6 82, 5 55 C 4 30, 18 12, 44 7 C 52 6, 58 7, 63 9";
const CROSS_A = "M 9 11 C 30 32, 62 63, 93 91";
const CROSS_B = "M 91 8 C 70 30, 38 60, 8 93";

export type MarkKind = "keep" | "reject";

export function Mark({ kind, draw = false, delay = 0 }: { kind: MarkKind; draw?: boolean; delay?: number }) {
  const paths = kind === "keep" ? [CIRCLE] : [CROSS_A, CROSS_B];
  return (
    <svg
      className={`mark mark--${kind}${draw ? " mark--draw" : ""}`}
      viewBox="0 0 100 100"
      preserveAspectRatio="none"
      aria-hidden="true"
      style={{ ["--mark-delay" as string]: `${delay}ms` }}
    >
      {paths.map((d, i) => (
        <path
          key={d}
          d={d}
          pathLength={1}
          vectorEffect="non-scaling-stroke"
          style={{ ["--stroke-index" as string]: i }}
        />
      ))}
    </svg>
  );
}
