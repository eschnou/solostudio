import { create } from "zustand";
import type { Job, JobKind, Quality } from "@/api/types";

interface JobsState {
  jobs: Record<string, Job>;
  setAll: (jobs: Job[]) => void;
  upsert: (job: Job) => void;
}

export const useJobs = create<JobsState>((set, get) => ({
  jobs: {},
  setAll: (jobs) => set({ jobs: Object.fromEntries(jobs.map((j) => [j.id, j])) }),
  upsert: (job) => set({ jobs: { ...get().jobs, [job.id]: job } }),
}));

export const isActive = (job: Job) => job.status === "queued" || job.status === "running";

/** Active jobs in run order: the running one first, then queued by creation. */
export function activeJobs(jobs: Record<string, Job>, projectId?: string | null): Job[] {
  return Object.values(jobs)
    .filter((j) => isActive(j) && (!projectId || j.project_id === projectId))
    .sort((a, b) => Number(b.status === "running") - Number(a.status === "running") || a.created_at - b.created_at);
}

/** The active job (if any) producing a given slot: a shot's still, its draft clip… */
export function jobFor(
  jobs: Record<string, Job>,
  projectId: string | null | undefined,
  kind: JobKind,
  target?: string | null,
  quality?: Quality | null,
): Job | null {
  for (const job of Object.values(jobs)) {
    if (!isActive(job) || job.project_id !== projectId || job.kind !== kind) continue;
    if (target !== undefined && job.target !== target) continue;
    if (quality != null && job.quality !== quality) continue;
    return job;
  }
  return null;
}

/** Hook: the active job for a slot of the open project. */
export function useSlotJob(
  projectId: string | null | undefined,
  kind: JobKind,
  target?: string | null,
  quality?: Quality | null,
): Job | null {
  return useJobs((s) => jobFor(s.jobs, projectId, kind, target, quality));
}
