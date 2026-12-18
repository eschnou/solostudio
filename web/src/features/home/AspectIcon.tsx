import type { Aspect } from "@/api/types";
import { aspectRatio } from "@/lib/format";

export const ASPECTS: { value: Aspect; label: string; hint: string }[] = [
  { value: "16:9", label: "16:9", hint: "Widescreen" },
  { value: "9:16", label: "9:16", hint: "Vertical, for phones and shorts" },
  { value: "1:1", label: "1:1", hint: "Square" },
  { value: "4:5", label: "4:5", hint: "Portrait feed" },
  { value: "21:9", label: "21:9", hint: "Cinemascope" },
];

/** A small outlined rectangle in the format's proportion. */
export function AspectIcon({ aspect, size = 14 }: { aspect: Aspect | string; size?: number }) {
  const r = aspectRatio(aspect);
  const w = r >= 1 ? size : Math.max(4, size * r);
  const h = r >= 1 ? Math.max(4, size / r) : size;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden style={{ flex: "none" }}>
      <rect
        x={(size - w) / 2 + 0.75}
        y={(size - h) / 2 + 0.75}
        width={w - 1.5}
        height={h - 1.5}
        rx={1.5}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.3}
      />
    </svg>
  );
}
