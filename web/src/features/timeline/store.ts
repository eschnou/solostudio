import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { SnapUnit } from "./geometry";

export type TrimMode = "roll" | "ripple";

interface TimelinePrefs {
  /** Retimed cuts snap to this grid when the film has a tempo. */
  snap: SnapUnit;
  setSnap: (snap: SnapUnit) => void;
  /**
   * What dragging a cut does. roll: the cut moves between its two shots and nothing
   * else does. ripple: the shot changes length and everything after it moves.
   */
  trim: TrimMode;
  setTrim: (trim: TrimMode) => void;
}

export const useTimelinePrefs = create<TimelinePrefs>()(
  persist(
    (set) => ({
      snap: "beat",
      setSnap: (snap) => set({ snap }),
      trim: "roll",
      setTrim: (trim) => set({ trim }),
    }),
    { name: "solostudio.timeline" },
  ),
);
