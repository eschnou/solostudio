import clsx from "clsx";
import type { CSSProperties } from "react";
import type { Job, ShotStatus } from "@/api/types";
import { aspectRatio, eta } from "@/lib/format";
import { shotStillUrl } from "@/lib/media";
import { jobFor, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { Progress } from "@/ui";
import "./ShotThumb.css";

/** Three pips showing which of still / draft / final a shot has. */
export function SlotPips({ status, shotId, className }: { status: ShotStatus | undefined; shotId: string; className?: string }) {
  const projectId = useProject((s) => s.id);
  const busy = useJobs((s) => {
    const still = jobFor(s.jobs, projectId, "still", shotId);
    const draft = jobFor(s.jobs, projectId, "clip", shotId, "draft");
    const final = jobFor(s.jobs, projectId, "clip", shotId, "final");
    return `${still ? 1 : 0}${draft ? 1 : 0}${final ? 1 : 0}`;
  });
  const slots = ["still", "draft", "final"] as const;
  return (
    <span className={clsx("shot-thumb__slots", className)}>
      {slots.map((slot, i) => (
        <span
          key={slot}
          className={`slot-pip slot-pip--${slot}`}
          data-state={status?.[slot].state ?? "missing"}
          data-busy={busy[i] === "1"}
          title={`${slot}: ${busy[i] === "1" ? "rendering" : (status?.[slot].state ?? "missing")}`}
        />
      ))}
    </span>
  );
}

function busyLabel(job: Job): string {
  if (job.status === "queued") return "Queued";
  return job.message || "Rendering";
}

/**
 * A shot's picture: its still (greyed when stale), a numbered placeholder when
 * there is none, and progress while its still is being generated.
 * Sized by the parent's width; the height follows the film's aspect ratio.
 */
export function ShotThumb({
  shotId,
  index,
  pips = true,
  className,
  style,
}: {
  shotId: string;
  /** 0-based position, shown on the placeholder. */
  index: number;
  pips?: boolean;
  className?: string;
  style?: CSSProperties;
}) {
  const view = useProject((s) => s.view);
  const projectId = useProject((s) => s.id);
  const job = useJobs((s) => jobFor(s.jobs, projectId, "still", shotId));
  if (!view) return null;
  const status = view.status.shots[shotId];
  const url = shotStillUrl(view, shotId);
  return (
    <div
      className={clsx("shot-thumb", status?.still.state === "stale" && "shot-thumb--stale", !url && job && "shimmer", className)}
      style={{ aspectRatio: aspectRatio(view.film.brief.aspect), ...style }}
    >
      {url ? (
        <img className="shot-thumb__img" src={url} alt="" draggable={false} loading="lazy" />
      ) : (
        !job && <div className="shot-thumb__empty">{index + 1}</div>
      )}
      {job && (
        <div className="shot-thumb__busy">
          <div className="shot-thumb__busy-row">
            <span className="truncate">{busyLabel(job)}</span>
            {job.status === "running" && job.eta_s != null && <span className="mono">{eta(job.eta_s)}</span>}
          </div>
          <Progress value={job.status === "running" ? job.progress : null} />
        </div>
      )}
      {pips && !job && <SlotPips status={status} shotId={shotId} />}
    </div>
  );
}
