import clsx from "clsx";
import { Ban, Check, Clock, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type { Job } from "@/api/types";
import { eta } from "@/lib/format";
import { activeJobs, isActive, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { toast } from "@/state/toasts";
import { Button, IconButton, Progress, Spinner } from "@/ui";
import { remainingSeconds } from "./estimate";
import "./queue.css";

function Ring({ value }: { value: number }) {
  const r = 6.5;
  const c = 2 * Math.PI * r;
  return (
    <svg className="queue-ring" viewBox="0 0 16 16" aria-hidden>
      <circle cx="8" cy="8" r={r} className="queue-ring__track" />
      <circle cx="8" cy="8" r={r} className="queue-ring__bar" strokeDasharray={c} strokeDashoffset={c * (1 - Math.min(1, Math.max(0.04, value)))} />
    </svg>
  );
}

/** Toast when a job fails, wherever the user is. */
function useFailureToasts() {
  useEffect(() => {
    const seen = new Map<string, string>(Object.values(useJobs.getState().jobs).map((j) => [j.id, j.status]));
    return useJobs.subscribe((s) => {
      for (const j of Object.values(s.jobs)) {
        const prev = seen.get(j.id);
        if (prev !== j.status) {
          if (j.status === "failed" && prev !== undefined) toast.error(`${j.label} failed${j.error ? `: ${j.error}` : ""}`);
          seen.set(j.id, j.status);
        }
      }
    });
  }, []);
}

function JobRow({ job, otherFilm }: { job: Job; otherFilm: boolean }) {
  const [cancelling, setCancelling] = useState(false);
  const active = isActive(job);
  return (
    <li className={clsx("queue-job", `queue-job--${job.status}`)}>
      <span className="queue-job__icon">
        {job.status === "running" ? (
          <Spinner />
        ) : job.status === "queued" ? (
          <Clock />
        ) : job.status === "done" ? (
          <Check />
        ) : job.status === "failed" ? (
          <X />
        ) : (
          <Ban />
        )}
      </span>
      <div className="queue-job__main">
        <div className="queue-job__line">
          <span className="truncate">{job.label}</span>
          {otherFilm && <span className="queue-job__film truncate">{job.project_id}</span>}
          <span className="grow" />
          {job.status === "running" && (
            <span className="mono queue-job__eta">
              {Math.round(job.progress * 100)}%{job.eta_s != null && job.eta_s > 0 ? ` · ${eta(job.eta_s)}` : ""}
            </span>
          )}
          {job.status === "cancelled" && <span className="queue-job__eta">Cancelled</span>}
        </div>
        {job.status === "running" && (
          <>
            <Progress value={job.progress} />
            {job.message && <div className="queue-job__msg truncate">{job.message}</div>}
          </>
        )}
        {job.status === "failed" && job.error && <div className="queue-job__err selectable">{job.error}</div>}
      </div>
      {active && (
        <IconButton
          label="Cancel"
          size="sm"
          className="queue-job__cancel"
          disabled={cancelling}
          onClick={() => {
            setCancelling(true);
            void api.cancelJob(job.id).catch((e) => {
              toast.error(e);
              setCancelling(false);
            });
          }}
        >
          <X />
        </IconButton>
      )}
    </li>
  );
}

/** The render queue: a pill in the top bar while anything renders, and its list. */
export function QueueButton() {
  useFailureToasts();
  const jobs = useJobs((s) => s.jobs);
  const projectId = useProject((s) => s.id);
  const [open, setOpen] = useState(false);
  const [lingering, setLingering] = useState(false);
  const [cancellingAll, setCancellingAll] = useState(false);
  const batch = useRef<Set<string>>(new Set());
  const ref = useRef<HTMLDivElement>(null);

  const all = Object.values(jobs);
  const active = activeJobs(jobs);
  const idle = active.length === 0;

  // A "batch" is everything queued since the queue was last idle: "2 of 7".
  if (!idle) for (const j of active) batch.current.add(j.id);
  const batchJobs = [...batch.current].map((id) => jobs[id]).filter(Boolean);
  const finished = batchJobs.filter((j) => !isActive(j)).length;
  const running = active.find((j) => j.status === "running");
  const total = batchJobs.length;
  const progress = total ? (finished + (running?.progress ?? 0)) / total : 1;
  const left = remainingSeconds(active, all);

  useEffect(() => {
    if (!idle) {
      setLingering(true);
      return;
    }
    const t = window.setTimeout(() => {
      setLingering(false);
      batch.current = new Set();
    }, 3500);
    return () => window.clearTimeout(t);
  }, [idle]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    if (idle) setCancellingAll(false);
  }, [idle]);

  const recent = all
    .filter((j) => !isActive(j))
    .sort((a, b) => (b.finished_at ?? b.created_at) - (a.finished_at ?? a.created_at))
    .slice(0, 8);
  const failedInBatch = batchJobs.filter((j) => j.status === "failed").length;

  if (idle && !lingering && !open) return null;

  return (
    <div className="queue" ref={ref}>
      <button type="button" className={clsx("queue-pill", idle && "queue-pill--done")} aria-expanded={open} onClick={() => setOpen(!open)} title="Render queue">
        {idle ? (
          failedInBatch ? (
            <X className="queue-pill__icon queue-pill__icon--failed" />
          ) : (
            <Check className="queue-pill__icon" />
          )
        ) : (
          <Ring value={progress} />
        )}
        {idle ? (
          <span>{failedInBatch ? `${failedInBatch} failed` : "Rendered"}</span>
        ) : (
          <span className="tnum queue-pill__text">
            <span className="queue-pill__word">Rendering </span>
            {Math.min(total, finished + 1)} of {total}
            {left != null && left > 0 && <span className="queue-pill__eta"> · {eta(left)}</span>}
          </span>
        )}
      </button>
      {open && (
        <div className="queue-pop" role="dialog" aria-label="Render queue">
          <div className="queue-pop__head">
            <span className="queue-pop__title">Render queue</span>
            <span className="faint mono queue-pop__sum">{idle ? "Idle" : `${active.length} to go${left ? ` · ${eta(left)}` : ""}`}</span>
            <span className="grow" />
            {!idle && (
              <Button
                size="sm"
                variant="ghost"
                loading={cancellingAll}
                onClick={() => {
                  setCancellingAll(true);
                  void api.cancelJobs().catch((e) => {
                    toast.error(e);
                    setCancellingAll(false);
                  });
                }}
              >
                Cancel all
              </Button>
            )}
          </div>
          <div className="queue-pop__body scroll-y">
            {active.length > 0 && (
              <ul className="queue-list">
                {active.map((j) => (
                  <JobRow key={j.id} job={j} otherFilm={!!projectId && j.project_id !== projectId} />
                ))}
              </ul>
            )}
            {recent.length > 0 && (
              <>
                <div className="queue-pop__sep eyebrow">Recently</div>
                <ul className="queue-list queue-list--recent">
                  {recent.map((j) => (
                    <JobRow key={j.id} job={j} otherFilm={!!projectId && j.project_id !== projectId} />
                  ))}
                </ul>
              </>
            )}
            {active.length === 0 && recent.length === 0 && <div className="queue-pop__empty">Nothing has rendered yet.</div>}
          </div>
        </div>
      )}
    </div>
  );
}
