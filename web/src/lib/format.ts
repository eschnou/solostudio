/** 83.4 → "1:23" */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** 83.416 → "01:23.4" — playhead readout. */
export function timecode(seconds: number): string {
  const t = Math.max(0, seconds);
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  const d = Math.floor((t * 10) % 10);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${d}`;
}

/** 4 → "4s", 4.25 → "4.3s", 75 → "1m 15s" — durations of things. */
export function seconds(value: number): string {
  if (value >= 60) {
    const m = Math.floor(value / 60);
    const s = Math.round(value % 60);
    return s ? `${m}m ${s}s` : `${m}m`;
  }
  const r = Math.round(value * 10) / 10;
  return `${Number.isInteger(r) ? r : r.toFixed(1)}s`;
}

/** Rough remaining time: 8 → "8s", 95 → "1m 35s", 800 → "13 min". */
export function eta(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "";
  if (value < 90) return `${Math.max(1, Math.round(value))}s`;
  if (value < 600) return `${Math.floor(value / 60)}m ${String(Math.round(value % 60)).padStart(2, "0")}s`;
  return `${Math.round(value / 60)} min`;
}

export function ago(epochSeconds: number): string {
  const d = Date.now() / 1000 - epochSeconds;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  if (d < 86400 * 7) return `${Math.floor(d / 86400)} d ago`;
  return new Date(epochSeconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export function aspectRatio(aspect: string): number {
  const [w, h] = aspect.split(":").map(Number);
  return w && h ? w / h : 16 / 9;
}

export function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}
