import type { Timeline as TimelineData, Title } from "@/api/types";

export const PAD_L = 10; // px before t=0
export const PAD_R = 28; // px after the end
export const MIN_SHOT = 1;
export const MAX_SHOT = 10;
export const MAX_PPS = 480; // deepest zoom, px per second
export const SNAP_PX = 8;

export interface Placed {
  id: string;
  start: number;
  dur: number;
}

/** Shots laid end to end. */
export function layout(order: string[], dur: (id: string) => number): Placed[] {
  let t = 0;
  return order.map((id) => {
    const d = dur(id);
    const p = { id, start: t, dur: d };
    t += d;
    return p;
  });
}

/** Ruler ticks: a major step that leaves room for a label, and its subdivisions. */
const STEPS: [number, number][] = [
  [0.1, 2],
  [0.25, 5],
  [0.5, 5],
  [1, 4],
  [2, 4],
  [5, 5],
  [10, 5],
  [15, 3],
  [30, 6],
  [60, 4],
  [120, 4],
  [300, 5],
];

export function rulerSteps(pps: number, minLabelPx = 56): { major: number; minor: number } {
  for (const [major, div] of STEPS) {
    if (major * pps >= minLabelPx) return { major, minor: major / div };
  }
  const [major, div] = STEPS[STEPS.length - 1];
  return { major, minor: major / div };
}

export function rulerLabel(t: number, major: number): string {
  const m = Math.floor(t / 60 + 1e-9);
  const s = t - m * 60;
  if (major < 1) {
    const dec = major === 0.25 ? 2 : 1;
    return `${m}:${s.toFixed(dec).padStart(dec + 3, "0")}`;
  }
  return `${m}:${String(Math.round(s)).padStart(2, "0")}`;
}

export type SnapUnit = "off" | "beat" | "bar";

/** Beat grid of the film (film time), or null without a tempo. */
export function beatGrid(tl: TimelineData, unit: "beat" | "bar") {
  if (!tl.bpm || tl.bpm <= 0) return null;
  const beat = 60 / tl.bpm;
  return { step: unit === "bar" ? beat * tl.beats_per_bar : beat, offset: tl.beat_offset_s, beat, perBar: tl.beats_per_bar };
}

/**
 * New duration for a shot whose right edge is dragged so the cut lands at `cut`.
 * Snaps the cut to the beat grid (when given), else to tenths; Alt passes `fine`
 * for frame precision. Always within 1–10 s.
 */
export function snapCut(
  start: number,
  cut: number,
  grid: { step: number; offset: number } | null,
  fps: number,
  fine: boolean,
): { dur: number; snapped: boolean } {
  let dur = cut - start;
  let snapped = false;
  if (grid && !fine) {
    const n = Math.round((cut - grid.offset) / grid.step);
    let c = grid.offset + n * grid.step;
    while (c - start < MIN_SHOT - 1e-6) c += grid.step;
    while (c - start > MAX_SHOT + 1e-6) c -= grid.step;
    if (c - start >= MIN_SHOT - 1e-6) {
      dur = c - start;
      snapped = true;
    }
  } else if (fine) {
    dur = Math.round(dur * fps) / fps;
  } else {
    dur = Math.round(dur * 10) / 10;
  }
  dur = Math.min(MAX_SHOT, Math.max(MIN_SHOT, dur));
  return { dur: Math.round(dur * 1000) / 1000, snapped };
}

/**
 * Rolling a cut: the shot before it takes `dur`, the shot after it what is left of
 * their combined length. Both stay within 1–10 s, so the cut stops where either
 * would leave that range. `snapped` is dropped when the limit moved the cut.
 */
export function rollCut(dur: number, snapped: boolean, total: number): { dur: number; next: number; snapped: boolean } {
  const lo = Math.max(MIN_SHOT, total - MAX_SHOT);
  const hi = Math.min(MAX_SHOT, total - MIN_SHOT);
  if (hi < lo) return { dur: total / 2, next: total / 2, snapped: false }; // cannot happen with shots of 1–10 s
  const d = Math.round(Math.min(hi, Math.max(lo, dur)) * 1000) / 1000;
  return { dur: d, next: Math.round((total - d) * 1000) / 1000, snapped: snapped && Math.abs(d - dur) < 1e-6 };
}

/** Absolute start of a title given shot starts (live layout). */
export function titleStartIn(title: Title, starts: Map<string, number>): number {
  if (title.shot) {
    const s = starts.get(title.shot);
    if (s != null) return s + title.start_s;
  }
  return title.start_s;
}

/** Spread overlapping titles over lanes. */
export function titleLanes(items: { id: string; start: number; end: number }[]): { lanes: Map<string, number>; count: number } {
  const sorted = [...items].sort((a, b) => a.start - b.start);
  const ends: number[] = [];
  const lanes = new Map<string, number>();
  for (const it of sorted) {
    let lane = ends.findIndex((e) => e <= it.start + 1e-6);
    if (lane < 0) {
      lane = ends.length;
      ends.push(it.end);
    } else ends[lane] = it.end;
    lanes.set(it.id, lane);
  }
  return { lanes, count: Math.max(1, ends.length) };
}

/** Nearest snap target within `tol` seconds, or null. */
export function nearest(value: number, targets: number[], tol: number): number | null {
  let best: number | null = null;
  let bestD = tol;
  for (const t of targets) {
    const d = Math.abs(t - value);
    if (d <= bestD) {
      best = t;
      bestD = d;
    }
  }
  return best;
}
