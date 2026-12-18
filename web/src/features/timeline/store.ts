import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { SnapUnit } from "./geometry";

interface TimelinePrefs {
  /** Retimed cuts snap to this grid when the film has a tempo. */
  snap: SnapUnit;
  setSnap: (snap: SnapUnit) => void;
}

export const useTimelinePrefs = create<TimelinePrefs>()(
  persist(
    (set) => ({
      snap: "beat",
      setSnap: (snap) => set({ snap }),
    }),
    { name: "solostudio.timeline" },
  ),
);
