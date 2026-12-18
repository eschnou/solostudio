import { create } from "zustand";

/** Which material the monitor prefers for each shot. `auto` = best available. */
export type PreviewSource = "auto" | "final" | "draft" | "stills";

/**
 * Transport state of the film preview.
 *
 * `time` here is the *committed* playhead: it changes on seek, pause and at a low
 * rate while playing (enough for readouts). Components that must follow the
 * playhead every frame (the timeline needle, the monitor) read the live clock in
 * `features/player` (`player.time()` / `player.subscribe`) instead of
 * subscribing to this store 60 times a second.
 *
 * The playback engine (features/player/engine.ts) follows `playing`, `loop`,
 * `source` and `muted`, and binds itself to `seek` so that seeking from anywhere
 * moves the real clock.
 */
interface PlaybackState {
  playing: boolean;
  time: number;
  loop: boolean;
  source: PreviewSource;
  muted: boolean;
  /** The browser refused to start playback with sound; it plays muted until the user clicks. */
  soundBlocked: boolean;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  seek: (time: number) => void;
  /** Engine only: commit the live clock for readouts. */
  setTime: (time: number) => void;
  setLoop: (loop: boolean) => void;
  setSource: (source: PreviewSource) => void;
  setMuted: (muted: boolean) => void;
  setSoundBlocked: (blocked: boolean) => void;
}

let seekHandler: ((time: number) => void) | null = null;

/** Called once by the playback engine so `seek` moves the live clock. */
export function bindSeek(handler: (time: number) => void) {
  seekHandler = handler;
}

export const usePlayback = create<PlaybackState>((set, get) => ({
  playing: false,
  time: 0,
  loop: false,
  source: "auto",
  muted: false,
  soundBlocked: false,
  play: () => set({ playing: true }),
  pause: () => set({ playing: false }),
  toggle: () => set({ playing: !get().playing }),
  seek: (time) => {
    const t = Math.max(0, time);
    if (seekHandler) seekHandler(t);
    else set({ time: t });
  },
  setTime: (time) => set({ time }),
  setLoop: (loop) => set({ loop }),
  setSource: (source) => set({ source }),
  setMuted: (muted) => set({ muted }),
  setSoundBlocked: (soundBlocked) => set({ soundBlocked }),
}));
