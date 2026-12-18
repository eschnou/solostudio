import { fileUrl } from "@/api/client";
import type { Asset, ProjectView, Quality, Slot, SlotState } from "@/api/types";
import type { PreviewSource } from "@/state/playback";

/** The asset a slot resolves to (ready or stale), or null. */
export function slotAsset(view: ProjectView | null, slot: Slot | undefined): Asset | null {
  return (slot?.asset_id && view?.assets[slot.asset_id]) || null;
}

export function assetUrl(projectId: string, asset: Asset | null | undefined): string | null {
  return asset ? fileUrl(projectId, asset.file) : null;
}

/** URL of a shot's current still, if it has one. */
export function shotStillUrl(view: ProjectView | null, shotId: string): string | null {
  if (!view) return null;
  return assetUrl(view.film.id, slotAsset(view, view.status.shots[shotId]?.still));
}

export interface ShotMedia {
  /** What the monitor shows for the shot. */
  kind: "clip" | "still" | "none";
  url: string | null;
  asset: Asset | null;
  quality: Quality | null;
  state: SlotState;
  /** Still to show while a clip loads (and for `kind: "still"`). */
  posterUrl: string | null;
}

/**
 * Best material for a shot under a preview preference:
 * auto = final clip > draft clip > still; final/draft prefer that clip but fall
 * back to the other, then the still; stills = always the still.
 */
export function shotMedia(view: ProjectView | null, shotId: string, source: PreviewSource = "auto"): ShotMedia {
  const none: ShotMedia = { kind: "none", url: null, asset: null, quality: null, state: "missing", posterUrl: null };
  const status = view?.status.shots[shotId];
  if (!view || !status) return none;
  const pid = view.film.id;
  const still = slotAsset(view, status.still);
  const posterUrl = assetUrl(pid, still);
  const order: Quality[] = source === "stills" ? [] : source === "draft" ? ["draft", "final"] : ["final", "draft"];
  for (const q of order) {
    const asset = slotAsset(view, status[q]);
    if (asset) return { kind: "clip", url: assetUrl(pid, asset), asset, quality: q, state: status[q].state, posterUrl };
  }
  if (still) return { kind: "still", url: posterUrl, asset: still, quality: null, state: status.still.state, posterUrl };
  return none;
}

export function num(meta: Record<string, unknown> | undefined, key: string): number | null {
  const v = meta?.[key];
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export function str(meta: Record<string, unknown> | undefined, key: string): string | null {
  const v = meta?.[key];
  return typeof v === "string" && v ? v : null;
}
