import clsx from "clsx";
import { AlertTriangle, Check, Circle, Download, FolderOpen, Minus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import { api, fileUrl } from "@/api/client";
import type { Asset, Job, ProjectView } from "@/api/types";
import { expectedSeconds, remainingSeconds } from "@/features/queue/estimate";
import { ago, aspectRatio, clock, eta, seconds } from "@/lib/format";
import { num } from "@/lib/media";
import { activeJobs, isActive, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { toast } from "@/state/toasts";
import { Button, ConfirmModal, IconButton, Progress, Segmented } from "@/ui";
import "./deliver.css";

/** Pixel sizes per format and tier (mirrors timing.RESOLUTIONS). */
const SIZES: Record<string, { standard: [number, number]; high: [number, number] }> = {
  "16:9": { standard: [768, 448], high: [1024, 576] },
  "9:16": { standard: [448, 768], high: [576, 1024] },
  "1:1": { standard: [640, 640], high: [768, 768] },
  "4:5": { standard: [576, 704], high: [704, 896] },
  "21:9": { standard: [896, 384], high: [1344, 576] },
};

/** The production started from this screen, per film; kept across reloads so its progress comes back. */
const useProduction = create<{ byProject: Record<string, string[]>; set: (pid: string, ids: string[] | null) => void }>()(
  persist(
    (set, get) => ({
      byProject: {},
      set: (pid, ids) => {
        const next = { ...get().byProject };
        if (ids) next[pid] = ids;
        else delete next[pid];
        set({ byProject: next });
      },
    }),
    { name: "solostudio.production" },
  ),
);

type Tone = "ok" | "todo" | "stale" | "optional";

function CheckRow({ tone, label, detail, count }: { tone: Tone; label: string; detail: string; count?: string }) {
  return (
    <li className={clsx("deliver-check", `deliver-check--${tone}`)}>
      <span className="deliver-check__icon">
        {tone === "ok" ? <Check /> : tone === "stale" ? <AlertTriangle /> : tone === "optional" ? <Minus /> : <Circle />}
      </span>
      <span className="deliver-check__label">{label}</span>
      <span className="deliver-check__detail">{detail}</span>
      {count && <span className="deliver-check__count mono">{count}</span>}
    </li>
  );
}

function slotCounts(view: ProjectView, slot: "still" | "final") {
  const shots = view.film.storyboard.shots;
  let ready = 0;
  let stale = 0;
  for (const s of shots) {
    const st = view.status.shots[s.id]?.[slot].state;
    if (st === "ready") ready++;
    else if (st === "stale") stale++;
  }
  return { ready, stale, missing: shots.length - ready - stale, total: shots.length };
}

function describe(c: { ready: number; stale: number; missing: number; total: number }, noun: string): { tone: Tone; detail: string } {
  if (c.total === 0) return { tone: "todo", detail: "No shots yet" };
  if (c.ready === c.total) return { tone: "ok", detail: `All ${noun} ready` };
  const parts = [c.missing && `${c.missing} missing`, c.stale && `${c.stale} out of date`].filter(Boolean);
  return { tone: c.stale && !c.missing ? "stale" : "todo", detail: parts.join(" · ") };
}

function Checklist({ view }: { view: ProjectView }) {
  const film = view.film;
  const stills = slotCounts(view, "still");
  const finals = slotCounts(view, "final");
  const s = describe(stills, "stills");
  const f = describe(finals, "final clips");
  const music = view.status.music;
  const take = music.asset_id ? view.assets[music.asset_id] : null;
  const takeLen = num(take?.meta, "duration_s");
  const short = takeLen != null && takeLen + 0.05 < view.timeline.duration_s;
  const hasPrompt = film.soundtrack.prompt.trim().length > 0;
  const m: { tone: Tone; detail: string } = !hasPrompt
    ? { tone: "optional", detail: "Not written. The film exports without music." }
    : music.state === "ready"
      ? short
        ? { tone: "stale", detail: `Ready, but ${seconds(takeLen!)} is shorter than the film` }
        : { tone: "ok", detail: "Ready" }
      : music.state === "stale"
        ? { tone: "stale", detail: "Out of date" }
        : { tone: "todo", detail: "Not rendered yet" };
  const titles = film.titles.length;
  return (
    <ul className="deliver-checks">
      <CheckRow tone={s.tone} label="Stills" detail={s.detail} count={`${stills.ready}/${stills.total}`} />
      <CheckRow tone={f.tone} label="Final clips" detail={f.detail} count={`${finals.ready}/${finals.total}`} />
      <CheckRow tone={m.tone} label="Soundtrack" detail={m.detail} />
      <CheckRow
        tone={titles ? "ok" : "optional"}
        label="Titles"
        detail={titles ? film.titles.map((t) => t.text).filter(Boolean).slice(0, 3).join(", ") : "None. Add them in Edit if you want them."}
        count={titles ? String(titles) : undefined}
      />
    </ul>
  );
}

function ProductionBlock({ jobs, all, onCancel, cancelling }: { jobs: Job[]; all: Job[]; onCancel: () => void; cancelling: boolean }) {
  const done = jobs.filter((j) => !isActive(j)).length;
  const current = jobs.find((j) => j.status === "running") ?? jobs.find((j) => j.status === "queued");
  const running = jobs.find((j) => j.status === "running");
  const progress = jobs.length ? (done + (running?.progress ?? 0)) / jobs.length : 0;
  const left = remainingSeconds(jobs, all);
  return (
    <div className="deliver-prod">
      <div className="deliver-prod__row">
        <span className="spinner" />
        <span className="deliver-prod__step truncate">{current ? current.label : "Finishing"}</span>
        <span className="grow" />
        <span className="mono deliver-prod__count">
          {Math.min(jobs.length, done + 1)} of {jobs.length}
        </span>
        {left != null && left > 0 && <span className="mono deliver-prod__left">{eta(left)} left</span>}
        <Button size="sm" variant="ghost" loading={cancelling} onClick={onCancel}>
          Cancel
        </Button>
      </div>
      <Progress value={progress} />
      {running?.message && <div className="deliver-prod__msg truncate">{running.message}</div>}
    </div>
  );
}

function ExportRow({ asset, view, onDelete }: { asset: Asset; view: ProjectView; onDelete: () => void }) {
  const url = fileUrl(view.film.id, asset.file);
  const name = asset.file.split("/").pop() ?? asset.file;
  const size = num(asset.meta, "size_bytes");
  const dur = num(asset.meta, "duration_s");
  const w = num(asset.meta, "width");
  const h = num(asset.meta, "height");
  const ratio = w && h ? w / h : aspectRatio(view.film.brief.aspect);
  return (
    <li className="deliver-export">
      <div className="deliver-export__player" style={{ aspectRatio: String(ratio), width: `min(100%, ${Math.round(200 * ratio)}px)` }}>
        <video src={url} controls preload="metadata" playsInline />
      </div>
      <div className="deliver-export__info">
        <div className="deliver-export__name truncate selectable" title={name}>
          {name}
        </div>
        <div className="deliver-export__meta mono">
          {[asset.quality === "draft" ? "Draft" : "Final", w && h ? `${w}×${h}` : null, dur != null ? clock(dur) : null, size != null ? `${(size / 1e6).toFixed(1)} MB` : null]
            .filter(Boolean)
            .join(" · ")}
        </div>
        <div className="deliver-export__when">{ago(asset.created_at)}</div>
        <div className="deliver-export__actions">
          <Button size="sm" icon={<FolderOpen />} onClick={() => void api.reveal(view.film.id, asset.file).catch(toast.error)}>
            Show in Finder
          </Button>
          <a className="btn btn--sm" href={url} download={name}>
            <Download />
            Download
          </a>
          <span className="grow" />
          <IconButton label="Delete export" size="sm" onClick={onDelete}>
            <Trash2 />
          </IconButton>
        </div>
      </div>
    </li>
  );
}

/** Checklist, resolution, produce, exports. */
export function DeliverStage() {
  const view = useProject((s) => s.view);
  const projectId = useProject((s) => s.id);
  const op = useProject((s) => s.op);
  const produce = useProject((s) => s.produce);
  const exportFilm = useProject((s) => s.exportFilm);
  const deleteAsset = useProject((s) => s.deleteAsset);
  const jobs = useJobs((s) => s.jobs);
  const production = useProduction((s) => (projectId ? s.byProject[projectId] : undefined));
  const setProduction = useProduction((s) => s.set);
  const [busy, setBusy] = useState<"produce" | "final" | "draft" | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [deleting, setDeleting] = useState<Asset | null>(null);

  const all = Object.values(jobs);
  const prodJobs = (production ?? []).map((id) => jobs[id]).filter(Boolean);
  const producing = prodJobs.some(isActive);

  // When the production ends, say how it went and forget it.
  useEffect(() => {
    if (!projectId || !production || prodJobs.length === 0 || producing) return;
    const failed = prodJobs.filter((j) => j.status === "failed").length;
    const exported = prodJobs.some((j) => j.kind === "export" && j.status === "done");
    if (exported && !failed) toast.ok("The film is ready.");
    else if (failed) toast.error(`Production stopped: ${failed} step${failed === 1 ? "" : "s"} failed.`);
    setProduction(projectId, null);
    setCancelling(false);
  }, [producing, production, prodJobs, projectId, setProduction]);

  if (!view || !projectId) return null;
  const film = view.film;
  const shots = film.storyboard.shots;
  const sizes = SIZES[film.brief.aspect] ?? SIZES["16:9"];
  const anyFinal = shots.some((s) => view.status.shots[s.id]?.final.state !== "missing");
  const exportJobs = activeJobs(jobs, projectId).filter((j) => j.kind === "export" && !production?.includes(j.id));
  const exports = Object.values(view.assets)
    .filter((a) => a.kind === "export")
    .sort((a, b) => b.created_at - a.created_at);

  const finalsToRender = shots.filter((s) => view.status.shots[s.id]?.final.state !== "ready").length;
  const stillsToRender = shots.filter((s) => view.status.shots[s.id]?.still.state !== "ready").length;
  const musicToRender = film.soundtrack.prompt.trim() && view.status.music.state !== "ready" ? 1 : 0;
  const plan = [
    stillsToRender && `${stillsToRender} still${stillsToRender === 1 ? "" : "s"}`,
    finalsToRender && `${finalsToRender} final clip${finalsToRender === 1 ? "" : "s"}`,
    musicToRender && "the soundtrack",
  ].filter(Boolean) as string[];
  // A rough total from recent render times (or typical ones); High takes about twice as long per clip.
  const typical = (kind: Job["kind"], quality: Job["quality"] = null) => expectedSeconds({ kind, quality } as Job, all);
  const planSeconds =
    stillsToRender * typical("still") +
    finalsToRender * typical("clip", "final") * (film.render.final_tier === "high" ? 1.9 : 1) +
    musicToRender * typical("music");
  const planText = plan.length
    ? `Renders ${plan.join(", ")}, then exports at ${sizes[film.render.final_tier].join("×")}. About ${eta(Math.max(60, planSeconds))}.`
    : "Everything is rendered. Exports straight away.";

  const run = async (kind: "produce" | "final" | "draft") => {
    setBusy(kind);
    try {
      if (kind === "produce") {
        const started = await produce();
        setProduction(projectId, started.map((j) => j.id));
      } else {
        await exportFilm(kind);
      }
    } catch {
      /* toasted */
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="deliver scroll-y">
      <div className="deliver-col">
        <h1 className="deliver-title display">Deliver</h1>
        <p className="deliver-lead">
          {film.title} · {seconds(view.timeline.duration_s)} · {shots.length} shot{shots.length === 1 ? "" : "s"} · {film.brief.aspect}
        </p>

        <section className="deliver-section">
          <h2 className="eyebrow">Checklist</h2>
          <Checklist view={view} />
        </section>

        <section className="deliver-section">
          <h2 className="eyebrow">Resolution</h2>
          <div className="deliver-res">
            <Segmented
              value={film.render.final_tier}
              onChange={(final_tier) => void op("set_render", { final_tier }).catch(() => {})}
              options={[
                { value: "standard", label: <>Standard <span className="mono deliver-res__px">{sizes.standard.join("×")}</span></> },
                {
                  value: "high",
                  title: "About 21 GB of memory per clip and roughly twice the render time",
                  label: <>High <span className="mono deliver-res__px">{sizes.high.join("×")}</span></>,
                },
              ]}
            />
            <span className="deliver-res__note">
              High needs about 21 GB of memory per clip and twice the render time.
              {anyFinal && " Changing it makes the final clips out of date."}
            </span>
          </div>
        </section>

        <section className="deliver-section deliver-produce">
          {producing ? (
            <ProductionBlock
              jobs={prodJobs}
              all={all}
              cancelling={cancelling}
              onCancel={() => {
                setCancelling(true);
                void api.cancelJobs(projectId).catch((e) => {
                  toast.error(e);
                  setCancelling(false);
                });
              }}
            />
          ) : (
            <>
              <Button variant="primary" size="lg" className="deliver-produce__btn" loading={busy === "produce"} disabled={shots.length === 0} onClick={() => void run("produce")}>
                Produce film
              </Button>
              <p className="deliver-produce__plan">{shots.length ? planText : "Write a storyboard first."}</p>
            </>
          )}
          <div className="deliver-produce__alt">
            <Button size="sm" variant="ghost" loading={busy === "final"} disabled={shots.length === 0} onClick={() => void run("final")}>
              Export now with what is there
            </Button>
            <Button size="sm" variant="ghost" loading={busy === "draft"} disabled={shots.length === 0} onClick={() => void run("draft")}>
              Export a draft
            </Button>
          </div>
        </section>

        <section className="deliver-section">
          <h2 className="eyebrow">Exports</h2>
          {exportJobs.map((j) => (
            <div key={j.id} className="deliver-exporting">
              <div className="row">
                <span className="spinner" />
                <span className="grow truncate">{j.status === "queued" ? `${j.label} · waiting for renders` : j.message || j.label}</span>
                {j.status === "running" && <span className="mono faint">{Math.round(j.progress * 100)}%</span>}
              </div>
              <Progress value={j.status === "running" ? j.progress : null} />
            </div>
          ))}
          {exports.length === 0 && exportJobs.length === 0 ? (
            <div className="deliver-empty">No exports yet. Produce the film, or export a draft to watch it anywhere.</div>
          ) : (
            <ul className="deliver-exports">
              {exports.map((a) => (
                <ExportRow key={a.id} asset={a} view={view} onDelete={() => setDeleting(a)} />
              ))}
            </ul>
          )}
        </section>
      </div>
      {deleting && (
        <ConfirmModal title="Delete this export?" confirmLabel="Delete" onClose={() => setDeleting(null)} onConfirm={() => void deleteAsset(deleting.id).catch(() => {})}>
          {deleting.file.split("/").pop()} is removed from disk. You can export the film again at any time.
        </ConfirmModal>
      )}
    </div>
  );
}
