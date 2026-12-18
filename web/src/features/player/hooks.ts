import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { api } from "@/api/client";
import type { Peaks } from "@/api/types";
import { getPlayer, type PlayerInfo } from "./engine";

/**
 * Follow the live playhead without re-rendering: `fn` runs every frame while
 * playing, on every seek, and once on mount.
 */
export function useLiveTime(fn: (t: number) => void) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const player = getPlayer();
    ref.current(player.time());
    return player.subscribe((t) => ref.current(t));
  }, []);
}

/** What the monitor is showing for the current shot. */
export function usePlayerInfo(): PlayerInfo {
  const player = getPlayer();
  return useSyncExternalStore(player.subscribeInfo, player.getInfo);
}

// ── waveform peaks (cached per asset; assets are immutable) ─────────────

const peaksCache = new Map<string, Promise<Peaks | null>>();

function loadPeaks(projectId: string, assetId: string): Promise<Peaks | null> {
  const key = `${projectId}/${assetId}`;
  let p = peaksCache.get(key);
  if (!p) {
    p = api.peaks(projectId, assetId).catch(() => {
      peaksCache.delete(key);
      return null;
    });
    peaksCache.set(key, p);
  }
  return p;
}

export function usePeaks(projectId: string | null | undefined, assetId: string | null | undefined): Peaks | null {
  const [state, setState] = useState<{ key: string; peaks: Peaks | null } | null>(null);
  const key = projectId && assetId ? `${projectId}/${assetId}` : "";
  useEffect(() => {
    if (!projectId || !assetId) return;
    let alive = true;
    void loadPeaks(projectId, assetId).then((peaks) => alive && setState({ key: `${projectId}/${assetId}`, peaks }));
    return () => {
      alive = false;
    };
  }, [projectId, assetId]);
  return state && state.key === key ? state.peaks : null;
}

/** Device-pixel-ratio aware canvas sizing; returns the 2D context scaled to CSS px. */
export function fitCanvas(canvas: HTMLCanvasElement, width: number, height: number): CanvasRenderingContext2D | null {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(width * dpr));
  const h = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return ctx;
}

/**
 * Draw a mirrored waveform. `x0..x1` (CSS px) maps to `t0..t1` seconds of the
 * audio; peaks cover `peaks.duration_s`.
 */
export function drawWaveform(
  ctx: CanvasRenderingContext2D,
  peaks: Peaks,
  opts: { x0: number; x1: number; t0: number; t1: number; top: number; height: number; color: string; clipX?: [number, number] },
) {
  const { x0, x1, t0, t1, top, height, color } = opts;
  const n = peaks.peaks.length;
  if (!n || peaks.duration_s <= 0 || x1 <= x0) return;
  const mid = top + height / 2;
  const amp = height / 2;
  const pxPerSec = (x1 - x0) / (t1 - t0);
  const from = Math.max(Math.floor(x0), opts.clipX ? Math.floor(opts.clipX[0]) : -Infinity);
  const to = Math.min(Math.ceil(x1), opts.clipX ? Math.ceil(opts.clipX[1]) : Infinity);
  ctx.fillStyle = color;
  ctx.beginPath();
  for (let x = from; x < to; x++) {
    const ta = t0 + (x - x0) / pxPerSec;
    const tb = t0 + (x + 1 - x0) / pxPerSec;
    if (tb <= 0 || ta >= peaks.duration_s) continue;
    const ia = Math.max(0, Math.floor((ta / peaks.duration_s) * n));
    const ib = Math.min(n, Math.max(ia + 1, Math.ceil((tb / peaks.duration_s) * n)));
    let v = 0;
    for (let i = ia; i < ib; i++) if (peaks.peaks[i] > v) v = peaks.peaks[i];
    const h = Math.max(0.5, v * amp * 0.94);
    ctx.rect(x, mid - h, 1, h * 2);
  }
  ctx.fill();
}

/** Resolve a CSS custom property to a colour string (canvas can't use var()). */
export function cssVar(name: string, el: Element = document.documentElement): string {
  return getComputedStyle(el).getPropertyValue(name).trim() || "#888";
}
