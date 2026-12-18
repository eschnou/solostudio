import clsx from "clsx";
import { useState } from "react";
import { api } from "@/api/client";
import type { Quality, Shot } from "@/api/types";
import { aspectRatio, seconds } from "@/lib/format";
import { assetUrl, num, slotAsset } from "@/lib/media";
import { useSlotJob } from "@/state/jobs";
import { takesOf, useProject } from "@/state/project";
import { toast } from "@/state/toasts";
import { Button } from "@/ui";
import { SlotBadge, slotAction } from "./slot";
import { Takes } from "./Takes";

/** One clip slot (draft or final) of a shot: state, a small player, takes, action. */
export function ClipRow({ shot, quality }: { shot: Shot; quality: Quality }) {
  const view = useProject((s) => s.view);
  const projectId = useProject((s) => s.id);
  const generate = useProject((s) => s.generate);
  const op = useProject((s) => s.op);
  const deleteAsset = useProject((s) => s.deleteAsset);
  const job = useSlotJob(projectId, "clip", shot.id, quality);
  const stillJob = useSlotJob(projectId, "still", shot.id);
  const [pending, setPending] = useState(false);
  if (!view || !projectId) return null;

  const status = view.status.shots[shot.id];
  const slot = status?.[quality];
  const state = slot?.state ?? "missing";
  const asset = slotAsset(view, slot);
  const url = assetUrl(projectId, asset);
  const poster = assetUrl(projectId, slotAsset(view, status?.still));
  const hasStill = (status?.still.state ?? "missing") !== "missing" || !!stillJob;
  const takes = takesOf(view, "clip", shot.id, quality);
  const label = quality === "draft" ? "Draft" : "Final";

  const render = async () => {
    setPending(true);
    try {
      await generate("clips", { ids: [shot.id], quality, force: state === "ready" });
    } catch {
      /* toasted */
    } finally {
      setPending(false);
    }
  };

  const dims = num(asset?.meta, "width") && num(asset?.meta, "height") ? `${num(asset?.meta, "width")}×${num(asset?.meta, "height")}` : null;
  const elapsed = asset?.elapsed_s;

  return (
    <div className={clsx("insp-clip", !hasStill && "insp-clip--disabled")}>
      <div className="insp-clip__head">
        <span className={`insp-clip__dot insp-clip__dot--${quality}`} />
        <span className="insp-clip__label">{label}</span>
        {hasStill ? <SlotBadge state={state} job={job} /> : <span className="faint insp-clip__needs">Needs a still</span>}
        <span className="grow" />
        {job ? (
          <Button size="sm" variant="ghost" onClick={() => void api.cancelJob(job.id).catch(toast.error)}>
            Cancel
          </Button>
        ) : (
          <Button
            size="sm"
            variant={state === "missing" ? "secondary" : state === "stale" ? "secondary" : "ghost"}
            disabled={!hasStill}
            loading={pending}
            onClick={() => void render()}
          >
            {slotAction(state, quality === "draft" ? "Render draft" : "Render final")}
          </Button>
        )}
      </div>
      {url && (
        <div className={clsx("insp-clip__player", state === "stale" && "insp-clip__player--stale")} style={{ aspectRatio: String(aspectRatio(view.film.brief.aspect)), width: `min(100%, calc(40vh * ${aspectRatio(view.film.brief.aspect)}))` }}>
          <video key={url} src={url} poster={poster ?? undefined} controls preload="metadata" playsInline />
        </div>
      )}
      {url && (
        <div className="insp-clip__meta mono">
          {[asset && num(asset.meta, "duration_s") != null ? seconds(num(asset.meta, "duration_s")!) : null, dims, elapsed != null ? `rendered in ${seconds(elapsed)}` : null]
            .filter(Boolean)
            .join(" · ")}
        </div>
      )}
      {takes.length > 1 && (
        <Takes
          takes={takes}
          selectedId={slot?.asset_id ?? null}
          onSelect={(t) => void op("select_take", { id: shot.id, slot: quality, asset_id: t.id, seed: num(t.params, "seed") ?? undefined }).catch(() => {})}
          onDelete={(t) => void deleteAsset(t.id).catch(() => {})}
        />
      )}
    </div>
  );
}
