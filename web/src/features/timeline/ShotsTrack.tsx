import clsx from "clsx";
import { memo, type Dispatch, type SetStateAction, useEffect, useRef, useState } from "react";
import { STRIP_FRAMES, stripUrl } from "@/api/client";
import type { ProjectView, Quality, Shot, ShotStatus } from "@/api/types";
import { SlotPips } from "@/features/shot/ShotThumb";
import { seconds } from "@/lib/format";
import { num, shotMedia, shotStillUrl } from "@/lib/media";
import { jobFor, useJobs } from "@/state/jobs";
import { usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { useUi } from "@/state/ui";
import { beatGrid, PAD_L, type Placed, rollCut, snapCut } from "./geometry";
import { useTimelinePrefs } from "./store";
import type { Drag } from "./Timeline";
import { useViewport } from "./viewport";

interface Props {
  view: ProjectView;
  placed: Placed[];
  drag: Drag | null;
  setDrag: Dispatch<SetStateAction<Drag | null>>;
}

/**
 * Shot blocks: click to select, drag to reorder, drag a cut (either side of it) to
 * retime. A cut rolls (its two shots trade length, nothing else moves) or ripples
 * (the shot before it changes length, everything after moves) by the timeline's
 * trim mode; Shift gives the other one for that drag.
 */
export function ShotsTrack({ view, placed, drag, setDrag }: Props) {
  const vp = useViewport();
  const selected = useUi((s) => s.selectedShotId);
  const op = useProject((s) => s.op);
  const snap = useTimelinePrefs((s) => s.snap);
  const trim = useTimelinePrefs((s) => s.trim);
  const shots = view.film.storyboard.shots;
  const byId = new Map(shots.map((s) => [s.id, s]));
  const indexOf = new Map(shots.map((s, i) => [s.id, i]));
  const tl = view.timeline;
  const cancelRef = useRef<(() => void) | null>(null);
  // Height of a shot block, to know how many filmstrip frames fit across it.
  const trackRef = useRef<HTMLDivElement>(null);
  const [blockH, setBlockH] = useState(60);
  useEffect(() => {
    const el = trackRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setBlockH(Math.max(20, el.clientHeight - 6)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Escape cancels a drag.
  useEffect(() => {
    if (!drag) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") cancelRef.current?.();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drag]);

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>, pressed: Shot, pressedAt: Placed) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const x0 = e.clientX;
    const handle = (e.target as HTMLElement).closest(".tl-shot__handle");
    const retime = !!handle;
    // A cut belongs to the shot before it: the left edge of a block is the right
    // edge of the previous one.
    const i0 = indexOf.get(pressed.id) ?? 0;
    const fromLeft = !!handle?.classList.contains("tl-shot__handle--left") && i0 > 0;
    const shot = fromLeft ? shots[i0 - 1] : pressed;
    const p = fromLeft ? (placed.find((x) => x.id === shot.id) ?? pressedAt) : pressedAt;
    const next = retime ? (shots[(indexOf.get(shot.id) ?? 0) + 1] ?? null) : null;
    const grabT = vp.timeAt(e.clientX) - p.start;
    let mode: "pending" | "retime" | "move" = retime ? "retime" : "pending";
    let current: Drag | null = null;
    let cancelled = false;
    const others = shots.filter((s) => s.id !== shot.id);

    const update = (ev: PointerEvent) => {
      if (mode === "pending" && Math.abs(ev.clientX - x0) > 4) mode = "move";
      if (mode === "retime") {
        const grid = snap !== "off" ? beatGrid(tl, snap) : null;
        const cut = p.start + shot.duration_s + (ev.clientX - x0) / vp.pps;
        const free = snapCut(p.start, cut, grid, tl.fps, ev.altKey);
        // The last cut has no shot after it to trade with: it always ripples.
        const roll = !!next && (trim === "roll") !== ev.shiftKey;
        if (roll && next) {
          const r = rollCut(free.dur, free.snapped, shot.duration_s + next.duration_s);
          current = { kind: "retime", id: shot.id, dur: r.dur, snapped: r.snapped, next: { id: next.id, dur: r.next } };
        } else {
          current = { kind: "retime", id: shot.id, dur: free.dur, snapped: free.snapped, next: null };
        }
      } else if (mode === "move") {
        // Insert where the dragged block's centre falls among the others.
        const t = vp.timeAt(ev.clientX) - grabT;
        const centre = t + shot.duration_s / 2;
        let acc = 0;
        let index = others.length;
        for (let i = 0; i < others.length; i++) {
          if (centre < acc + others[i].duration_s / 2) {
            index = i;
            break;
          }
          acc += others[i].duration_s;
        }
        current = { kind: "move", id: shot.id, index, x: t };
      }
      if (current) setDrag(current);
    };
    if (retime) {
      current = { kind: "retime", id: shot.id, dur: shot.duration_s, snapped: false, next: null };
      setDrag(current);
    }

    const finish = async () => {
      el.removeEventListener("pointermove", update);
      el.removeEventListener("pointerup", up);
      el.removeEventListener("pointercancel", cancel);
      cancelRef.current = null;
      if (cancelled) return setDrag(null);
      const d = current as Drag | null;
      try {
        if (mode === "pending") {
          useUi.getState().selectShot(shot.id);
          usePlayback.getState().seek(p.start);
        } else if (d?.kind === "retime" && Math.abs(d.dur - shot.duration_s) > 1e-4) {
          await op("set_durations", { durations: d.next ? { [shot.id]: d.dur, [d.next.id]: d.next.dur } : { [shot.id]: d.dur } });
        } else if (d?.kind === "move" && d.index !== indexOf.get(shot.id)) {
          await op("move_shot", { id: shot.id, after: d.index === 0 ? null : others[d.index - 1].id });
          useUi.getState().selectShot(shot.id);
        }
      } catch {
        /* toasted by the store */
      }
      setDrag(null);
    };
    const up = () => void finish();
    const cancel = () => {
      cancelled = true;
      void finish();
    };
    cancelRef.current = cancel;
    el.addEventListener("pointermove", update);
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", cancel);
  };

  const status = view.status.shots;
  const pid = view.film.id;
  const moving = drag?.kind === "move" ? drag : null;
  const retiming = drag?.kind === "retime" ? drag : null;

  return (
    <div className="tl-track tl-track--shots" data-moving={!!moving} ref={trackRef}>
      <div className="tl-lane">
        {placed.map((p) => {
          const shot = byId.get(p.id);
          if (!shot) return null;
          const isDragged = moving?.id === p.id;
          const left = PAD_L + (isDragged ? moving.x : p.start) * vp.pps;
          // A shot with a clip shows the clip's frames, not its opening still.
          const media = shotMedia(view, p.id);
          const clip = media.kind === "clip" && media.asset ? media.asset : null;
          const aspect = clip ? (num(clip.meta, "width") ?? 16) / (num(clip.meta, "height") ?? 9) : 16 / 9;
          return (
            <ShotBlock
              key={p.id}
              shot={shot}
              index={indexOf.get(p.id) ?? 0}
              left={left}
              width={p.dur * vp.pps}
              dur={p.dur}
              status={status[p.id]}
              stillUrl={shotStillUrl(view, p.id)}
              strip={clip ? stripUrl(pid, clip.id) : null}
              clipQuality={clip ? media.quality : null}
              clipStale={clip ? media.state === "stale" : false}
              frameW={blockH * aspect}
              projectId={pid}
              selected={selected === p.id}
              dragged={isDragged}
              retiming={retiming?.id === p.id ? retiming : null}
              rolled={retiming?.next?.id === p.id ? retiming.next.dur : null}
              first={(indexOf.get(p.id) ?? 0) === 0}
              onPointerDown={(e) => onPointerDown(e, shot, p)}
            />
          );
        })}
        {moving && (
          <div
            className="tl-insert"
            style={{ left: PAD_L + (placed.find((p) => p.id === moving.id)?.start ?? 0) * vp.pps - 1 }}
          />
        )}
      </div>
      {shots.length === 0 && <div className="tl-hint">No shots yet. Draft the storyboard on Story, or ask the assistant.</div>}
    </div>
  );
}

/** Frames of a clip laid across its block, like a strip of film: as many as fit,
 *  spread over the whole clip, so the block shows what happens in the shot. */
function Filmstrip({ url, width, frameW, poster }: { url: string; width: number; frameW: number; poster: string | null }) {
  // At least the start, middle and end of the clip (cropped to fit) once the block
  // is wide enough to tell them apart: one frame alone would look like the still.
  const least = width >= 120 ? 3 : width >= 64 ? 2 : 1;
  const count = Math.min(STRIP_FRAMES, Math.max(least, Math.round(width / frameW)));
  const cell = width / count;
  return (
    <div className="tl-shot__strip" style={poster ? { backgroundImage: `url("${poster}")` } : undefined}>
      {Array.from({ length: count }, (_, i) => {
        // Frame k of the strip starts at k/STRIP_FRAMES of the clip.
        const k = count === 1 ? 0 : Math.round((i / (count - 1)) * (STRIP_FRAMES - 1));
        return (
          <div
            key={i}
            className="tl-shot__frame"
            style={{
              width: cell,
              backgroundImage: `url("${url}")`,
              backgroundSize: `${STRIP_FRAMES * frameW}px 100%`,
              backgroundPosition: `${-(k * frameW) - (frameW - cell) / 2}px 0`,
            }}
          />
        );
      })}
    </div>
  );
}

const ShotBlock = memo(function ShotBlock({
  shot,
  index,
  left,
  width,
  dur,
  status,
  stillUrl,
  strip,
  clipQuality,
  clipStale,
  frameW,
  projectId,
  selected,
  dragged,
  retiming,
  rolled,
  first,
  onPointerDown,
}: {
  shot: Shot;
  index: number;
  left: number;
  width: number;
  dur: number;
  status: ShotStatus | undefined;
  stillUrl: string | null;
  /** Filmstrip of the shot's best clip, when it has one. */
  strip: string | null;
  clipQuality: Quality | null;
  clipStale: boolean;
  /** Width of one filmstrip frame at the block's height. */
  frameW: number;
  projectId: string;
  selected: boolean;
  dragged: boolean;
  retiming: { dur: number; snapped: boolean } | null;
  /** New length while the cut before this shot is being rolled. */
  rolled: number | null;
  first: boolean;
  onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => void;
}) {
  const job = useJobs((s) => jobFor(s.jobs, projectId, "clip", shot.id) ?? jobFor(s.jobs, projectId, "still", shot.id));
  const narrow = width < 56;
  const tiny = width < 22;
  return (
    <div
      className={clsx(
        "tl-shot",
        selected && "tl-shot--selected",
        dragged && "tl-shot--dragged",
        retiming && "tl-shot--retiming",
        rolled != null && "tl-shot--rolled",
        (strip ? clipStale : status?.still.state === "stale") && "tl-shot--stale",
        !stillUrl && "tl-shot--empty",
        strip && "tl-shot--clip",
      )}
      data-quality={clipQuality ?? undefined}
      style={{ left, width: Math.max(2, width) }}
      onPointerDown={onPointerDown}
      title={`${index + 1}. ${shot.title || "Untitled"} · ${seconds(dur)}`}
    >
      {stillUrl && !strip && <img className="tl-shot__img" src={stillUrl} alt="" draggable={false} />}
      {strip && <Filmstrip url={strip} width={width} frameW={frameW} poster={stillUrl} />}
      <div className="tl-shot__shade" />
      {!tiny && (
        <div className="tl-shot__head">
          <span className="tl-shot__n mono">{index + 1}</span>
          {!narrow && <span className="tl-shot__title truncate">{shot.title || "Untitled"}</span>}
        </div>
      )}
      {!narrow && (
        <div className="tl-shot__foot">
          <SlotPips status={status} shotId={shot.id} className="tl-shot__pips" />
          <span className="tl-shot__dur mono">{seconds(dur)}</span>
        </div>
      )}
      {job && (
        <div className="tl-shot__progress" data-queued={job.status !== "running"}>
          <div style={{ width: `${Math.round((job.status === "running" ? job.progress : 0) * 100)}%` }} />
        </div>
      )}
      {!first && <div className="tl-shot__handle tl-shot__handle--left" title="Drag the cut (Shift: roll / ripple, Alt: no snapping)" />}
      <div className="tl-shot__handle" title="Drag the cut (Shift: roll / ripple, Alt: no snapping)" />
      {rolled != null && (
        <div className="tl-shot__readout tl-shot__readout--left mono">
          {seconds(rolled)}
          {Math.abs(rolled - shot.duration_s) > 1e-4 && (
            <span className="faint">
              {" "}
              {rolled > shot.duration_s ? "+" : "−"}
              {seconds(Math.abs(rolled - shot.duration_s))}
            </span>
          )}
        </div>
      )}
      {retiming && (
        <div className="tl-shot__readout mono" data-snapped={retiming.snapped}>
          {seconds(retiming.dur)}
          {Math.abs(retiming.dur - shot.duration_s) > 1e-4 && (
            <span className="faint">
              {" "}
              {retiming.dur > shot.duration_s ? "+" : "−"}
              {seconds(Math.abs(retiming.dur - shot.duration_s))}
            </span>
          )}
        </div>
      )}
    </div>
  );
});
