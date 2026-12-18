import { create } from "zustand";
import { persist } from "zustand/middleware";

interface UiState {
  /** The shot the user is working on. Shared by storyboard, timeline, inspector and the assistant's focus. */
  selectedShotId: string | null;
  selectedTitleId: string | null;
  chatOpen: boolean;
  timelineOpen: boolean;
  chatWidth: number;
  timelineHeight: number;

  selectShot: (id: string | null) => void;
  selectTitle: (id: string | null) => void;
  toggleChat: () => void;
  toggleTimeline: () => void;
  setChatWidth: (px: number) => void;
  setTimelineHeight: (px: number) => void;
}

export const useUi = create<UiState>()(
  persist(
    (set, get) => ({
      selectedShotId: null,
      selectedTitleId: null,
      chatOpen: true,
      timelineOpen: true,
      chatWidth: 380,
      timelineHeight: 190,

      selectShot: (id) => set({ selectedShotId: id, selectedTitleId: id ? null : get().selectedTitleId }),
      selectTitle: (id) => set({ selectedTitleId: id }),
      toggleChat: () => set({ chatOpen: !get().chatOpen }),
      toggleTimeline: () => set({ timelineOpen: !get().timelineOpen }),
      setChatWidth: (px) => set({ chatWidth: Math.round(Math.min(640, Math.max(300, px))) }),
      setTimelineHeight: (px) => set({ timelineHeight: Math.round(Math.min(420, Math.max(120, px))) }),
    }),
    {
      name: "solostudio.ui",
      partialize: (s) => ({
        chatOpen: s.chatOpen,
        timelineOpen: s.timelineOpen,
        chatWidth: s.chatWidth,
        timelineHeight: s.timelineHeight,
      }),
    },
  ),
);
