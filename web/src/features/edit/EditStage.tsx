import clsx from "clsx";
import { Clapperboard } from "lucide-react";
import { useEffect, useState } from "react";
import type { ProjectView, Quality } from "@/api/types";
import { Monitor } from "@/features/player/Monitor";
import { ShotInspector } from "@/features/shot/ShotInspector";
import { jobFor, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { useUi } from "@/state/ui";
import { Button, EmptyState } from "@/ui";
import { TitlesPanel } from "./TitlesPanel";
import "./Edit.css";

type Tab = "shot" | "titles";

/** The cutting room: monitor in the centre, shot or titles on the right. */
export function EditStage() {
  const view = useProject((s) => s.view);
  const selectedShot = useUi((s) => s.selectedShotId);
  const selectedTitle = useUi((s) => s.selectedTitleId);
  const [tab, setTab] = useState<Tab>(() => (useUi.getState().selectedTitleId ? "titles" : "shot"));

  // Selecting something elsewhere (timeline, assistant) brings its tab forward.
  useEffect(() => {
    if (selectedTitle) setTab("titles");
  }, [selectedTitle]);
  useEffect(() => {
    if (selectedShot) setTab("shot");
  }, [selectedShot]);

  if (!view) return null;
  const shotExists = !!selectedShot && view.film.storyboard.shots.some((s) => s.id === selectedShot);

  return (
    <div className="edit">
      <div className="edit-main">
        <StatusStrip view={view} />
        <Monitor size="large" />
      </div>
      <aside className="edit-side">
        <div className="edit-tabs" role="tablist">
          <button type="button" role="tab" className="edit-tab" aria-selected={tab === "shot"} onClick={() => setTab("shot")}>
            Shot
          </button>
          <button type="button" role="tab" className="edit-tab" aria-selected={tab === "titles"} onClick={() => setTab("titles")}>
            Titles
            {view.film.titles.length > 0 && <span className="edit-tab__count mono">{view.film.titles.length}</span>}
          </button>
        </div>
        <div className="edit-side__body">
          {tab === "shot" ? (
            shotExists ? (
              <ShotInspector key={selectedShot} shotId={selectedShot!} onClose={() => useUi.getState().selectShot(null)} />
            ) : (
              <div className="edit-side__empty">
                <EmptyState icon={<Clapperboard />} title="No shot selected">
                  Click a shot on the timeline to see its takes, prompts and length here.
                </EmptyState>
              </div>
            )
          ) : (
            <TitlesPanel view={view} />
          )}
        </div>
      </aside>
    </div>
  );
}

function StatusStrip({ view }: { view: ProjectView }) {
  const generate = useProject((s) => s.generate);
  const pid = view.film.id;
  const shots = view.film.storyboard.shots;
  const jobs = useJobs((s) => s.jobs);
  const [busy, setBusy] = useState<Quality | null>(null);
  const n = shots.length;

  const count = (slot: "still" | "draft" | "final") => {
    let ready = 0;
    let stale = 0;
    let queued = 0;
    let todo = 0;
    for (const s of shots) {
      const st = view.status.shots[s.id]?.[slot].state ?? "missing";
      const job = slot === "still" ? jobFor(jobs, pid, "still", s.id) : jobFor(jobs, pid, "clip", s.id, slot);
      if (st === "ready") ready++;
      else if (job) queued++;
      else todo++;
      if (st === "stale") stale++;
    }
    return { ready, stale, queued, todo };
  };
  const stills = count("still");
  const drafts = count("draft");
  const finals = count("final");

  const render = async (q: Quality) => {
    setBusy(q);
    try {
      await generate("clips", { quality: q });
    } catch {
      /* toasted */
    } finally {
      setBusy(null);
    }
  };

  const label = (c: ReturnType<typeof count>, noun: string, plural: string) =>
    c.todo > 0
      ? `Render ${c.todo} ${c.todo === 1 ? noun : plural}`
      : c.queued > 0
        ? `${c.queued} queued`
        : `${plural[0].toUpperCase()}${plural.slice(1)} up to date`;

  return (
    <div className="edit-strip">
      <Stat tone="still" label="Stills" c={stills} n={n} />
      <Stat tone="draft" label="Drafts" c={drafts} n={n} />
      <Stat tone="final" label="Finals" c={finals} n={n} />
      <span className="grow" />
      {n > 0 && (
        <>
          <Button
            size="sm"
            variant={drafts.todo > 0 && finals.ready < n ? "primary" : "secondary"}
            disabled={!n || drafts.todo === 0}
            loading={busy === "draft"}
            onClick={() => void render("draft")}
            title="Quick low-resolution clips (about 40 s each)"
          >
            {label(drafts, "draft", "drafts")}
          </Button>
          <Button
            size="sm"
            disabled={!n || finals.todo === 0}
            loading={busy === "final"}
            onClick={() => void render("final")}
            title="Full-resolution clips (about 2 min each)"
          >
            {label(finals, "final", "finals")}
          </Button>
        </>
      )}
    </div>
  );
}

function Stat({
  tone,
  label,
  c,
  n,
}: {
  tone: "still" | "draft" | "final";
  label: string;
  c: { ready: number; stale: number; queued: number };
  n: number;
}) {
  return (
    <span
      className={clsx("edit-stat", `edit-stat--${tone}`, n > 0 && c.ready === n && "edit-stat--done")}
      title={`${label}: ${c.ready} of ${n} ready`}
    >
      <span className="edit-stat__dot" />
      <span className="edit-stat__label">{label}</span>
      <span className="mono">
        {c.ready}/{n}
      </span>
      {c.stale > 0 && <span className="edit-stat__stale">{c.stale} out of date</span>}
      {c.queued > 0 && <span className="edit-stat__queued">{c.queued} rendering</span>}
    </span>
  );
}
