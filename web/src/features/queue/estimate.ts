import type { Job } from "@/api/types";

/** Typical render times on the target machine (docs/ARCHITECTURE.md), used until we have measurements. */
const DEFAULTS: Record<string, number> = {
  still: 17,
  ref: 17,
  music: 40,
  "clip:draft": 30,
  "clip:final": 110,
  export: 20,
};

const key = (j: Job) => (j.kind === "clip" ? `clip:${j.quality ?? "draft"}` : j.kind);

/** Seconds a job is expected to take, from finished jobs of the same kind when there are some. */
export function expectedSeconds(job: Job, all: Job[]): number {
  const k = key(job);
  const done = all.filter((j) => j.status === "done" && key(j) === k && j.started_at && j.finished_at);
  if (done.length) {
    const recent = done.slice(-6);
    return recent.reduce((t, j) => t + (j.finished_at! - j.started_at!), 0) / recent.length;
  }
  return DEFAULTS[k] ?? 30;
}

/** Seconds until the given jobs are all finished (running ETA + estimates for queued ones). */
export function remainingSeconds(jobs: Job[], all: Job[]): number | null {
  let total = 0;
  let known = false;
  for (const j of jobs) {
    if (j.status === "running") {
      known = true;
      total += j.eta_s ?? expectedSeconds(j, all) * (1 - j.progress);
    } else if (j.status === "queued") {
      known = true;
      total += expectedSeconds(j, all);
    }
  }
  return known ? total : null;
}
