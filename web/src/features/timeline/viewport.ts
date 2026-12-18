import { createContext, useContext, useEffect, useRef } from "react";
import { PAD_L } from "./geometry";

/**
 * Shared time ↔ pixel mapping of the timeline. `pps` (zoom) changes through
 * React; the horizontal scroll changes imperatively (`sx()` + `onScroll`) so
 * scrolling never re-renders the tracks.
 */
export interface Viewport {
  pps: number;
  /** Visible width of the track area, px. */
  width: number;
  /** Seconds shown (the film, or the brief's target when empty). */
  duration: number;
  sx: () => number;
  setScroll: (x: number) => void;
  onScroll: (fn: () => void) => () => void;
  /** Film time → x in the track area (px, scroll applied). */
  toView: (t: number) => number;
  /** Client x → film time (unclamped). */
  timeAt: (clientX: number) => number;
}

export const ViewportContext = createContext<Viewport | null>(null);

export function useViewport(): Viewport {
  const v = useContext(ViewportContext);
  if (!v) throw new Error("useViewport outside the timeline");
  return v;
}

/** Content x of a time (no scroll). */
export const contentX = (t: number, pps: number) => PAD_L + t * pps;

/** Run `fn` on every scroll change and whenever deps change. */
export function useOnScroll(vp: Viewport, fn: () => void, deps: unknown[]) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    ref.current();
    return vp.onScroll(() => ref.current());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vp, ...deps]);
}
