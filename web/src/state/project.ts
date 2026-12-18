import { create } from "zustand";
import { api } from "@/api/client";
import type {
  Asset,
  GenerateKind,
  GenerateOptions,
  Job,
  OpArgs,
  OpName,
  OpResponse,
  ProjectView,
  Quality,
  Shot,
} from "@/api/types";
import { toast } from "./toasts";

interface ProjectState {
  id: string | null;
  view: ProjectView | null;
  loading: boolean;
  error: string | null;

  open: (id: string) => Promise<void>;
  close: () => void;
  refresh: () => Promise<void>;
  /** Called by the event stream and by every mutation. */
  setView: (projectId: string, view: ProjectView) => void;

  /** Apply a film op. Errors are toasted and re-thrown. */
  op: <K extends OpName>(name: K, args: OpArgs[K]) => Promise<OpResponse>;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  generate: (kind: GenerateKind, opts?: GenerateOptions) => Promise<Job[]>;
  produce: () => Promise<Job[]>;
  exportFilm: (quality: Quality) => Promise<Job | null>;
  deleteAsset: (assetId: string) => Promise<void>;
}

export const useProject = create<ProjectState>((set, get) => {
  const guard = async <T>(fn: (id: string) => Promise<T>): Promise<T> => {
    const id = get().id;
    if (!id) throw new Error("No film is open.");
    try {
      return await fn(id);
    } catch (err) {
      toast.error(err);
      throw err;
    }
  };

  return {
    id: null,
    view: null,
    loading: false,
    error: null,

    open: async (id) => {
      if (get().id === id && get().view) return;
      set({ id, view: null, loading: true, error: null });
      try {
        const view = await api.project(id);
        if (get().id === id) set({ view, loading: false });
      } catch (err) {
        if (get().id === id) set({ loading: false, error: err instanceof Error ? err.message : String(err) });
      }
    },
    close: () => set({ id: null, view: null, loading: false, error: null }),
    refresh: async () => {
      const id = get().id;
      if (!id) return;
      try {
        const view = await api.project(id);
        if (get().id === id) set({ view });
      } catch {
        /* the event stream will catch up */
      }
    },
    setView: (projectId, view) => {
      if (get().id === projectId) set({ view });
    },

    op: (name, args) =>
      guard(async (id) => {
        const res = await api.op(id, name, args);
        get().setView(id, res.view);
        return res;
      }),
    undo: () => guard(async (id) => get().setView(id, await api.undo(id))),
    redo: () => guard(async (id) => get().setView(id, await api.redo(id))),
    generate: (kind, opts) => guard(async (id) => (await api.generate(id, kind, opts)).jobs),
    produce: () => guard(async (id) => (await api.produce(id)).jobs),
    exportFilm: (quality) => guard(async (id) => (await api.exportFilm(id, quality)).job),
    deleteAsset: (assetId) => guard(async (id) => get().setView(id, await api.deleteAsset(id, assetId))),
  };
});

// ── selectors (use with useProject(selector)) ─────────────────────────

export const selectFilm = (s: ProjectState) => s.view?.film ?? null;
export const selectShots = (s: ProjectState): Shot[] => s.view?.film.storyboard.shots ?? EMPTY_SHOTS;
export const selectTimeline = (s: ProjectState) => s.view?.timeline ?? null;
const EMPTY_SHOTS: Shot[] = [];

export function assetOf(view: ProjectView | null, assetId: string | null | undefined): Asset | null {
  return (assetId && view?.assets[assetId]) || null;
}

/** All takes of a slot, newest first. */
export function takesOf(
  view: ProjectView | null,
  kind: Asset["kind"],
  owner: string | null,
  quality?: Quality,
): Asset[] {
  if (!view) return [];
  return Object.values(view.assets)
    .filter((a) => a.kind === kind && a.owner === owner && (quality === undefined || a.quality === quality))
    .sort((a, b) => b.created_at - a.created_at);
}
