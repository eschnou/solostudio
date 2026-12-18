import { AlertTriangle, Check, Circle } from "lucide-react";
import type { Job, SlotState } from "@/api/types";
import { eta } from "@/lib/format";
import { Badge, Spinner } from "@/ui";

/** Honest one-word state of a slot: missing / queued / rendering / ready / out of date. */
export function SlotBadge({ state, job, className }: { state: SlotState; job: Job | null; className?: string }) {
  if (job) {
    if (job.status === "queued") {
      return (
        <Badge className={className} title="Waiting for the renderer">
          <Spinner className="slot-badge__spin" />
          Queued
        </Badge>
      );
    }
    const pct = Math.round(job.progress * 100);
    return (
      <Badge tone="accent" className={className} title={job.message || "Rendering"}>
        <Spinner className="slot-badge__spin" />
        <span className="mono">{pct > 0 ? `${pct}%` : "Starting"}</span>
        {job.eta_s != null && job.eta_s > 0 && <span className="mono slot-badge__eta">{eta(job.eta_s)}</span>}
      </Badge>
    );
  }
  if (state === "ready")
    return (
      <Badge tone="ok" className={className}>
        <Check />
        Ready
      </Badge>
    );
  if (state === "stale")
    return (
      <Badge tone="stale" className={className} title="Its inputs changed since it was rendered">
        <AlertTriangle />
        Out of date
      </Badge>
    );
  return (
    <Badge className={className}>
      <Circle />
      Missing
    </Badge>
  );
}

/** The verb for a slot's render button. */
export function slotAction(state: SlotState, missing = "Generate"): string {
  return state === "ready" ? "New take" : state === "stale" ? "Re-render" : missing;
}

/** 8k+1 frames covering the duration (mirrors timing.frames_for). */
export function framesFor(duration: number, fps: number): number {
  const needed = Math.max(1, Math.ceil(duration * fps - 1e-6));
  return 8 * Math.ceil((needed - 1) / 8) + 1;
}
