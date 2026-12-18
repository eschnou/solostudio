import clsx from "clsx";
import { Link2 } from "lucide-react";
import { type Dispatch, type SetStateAction, useEffect, useMemo, useRef } from "react";
import type { OpArgs, ProjectView, Title } from "@/api/types";
import { presetArgs } from "@/features/edit/titlePresets";
import { getPlayer } from "@/features/player/engine";
import { usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { navigate } from "@/state/route";
import { useUi } from "@/state/ui";
import { nearest, PAD_L, type Placed, SNAP_PX, titleLanes, titleStartIn } from "./geometry";
import type { Drag } from "./Timeline";
import { useViewport } from "./viewport";

interface Props {
  view: ProjectView;
  placed: Placed[];
  drag: Drag | null;
  setDrag: Dispatch<SetStateAction<Drag | null>>;
}

const round = (v: number) => Math.round(v * 1000) / 1000;

/** Titles over time: drag to move, edges to trim; double-click empty space to add one. */
export function TitlesTrack({ view, placed, drag, setDrag }: Props) {
  const vp = useViewport();
  const op = useProject((s) => s.op);
  const selected = useUi((s) => s.selectedTitleId);
  const titles = view.film.titles;
  const cancelRef = useRef<(() => void) | null>(null);
  const starts = useMemo(() => new Map(placed.map((p) => [p.id, p.start])), [placed]);
  const filmEnd = placed.length ? placed[placed.length - 1].start + placed[placed.length - 1].dur : 0;

  const items = titles.map((t) => {
    const live = drag?.kind === "title" && drag.id === t.id ? drag : null;
    const start = live ? live.start : titleStartIn(t, starts);
    const dur = live ? live.dur : t.duration_s;
    return { title: t, id: t.id, start, end: start + dur, dur };
  });
  const { lanes, count } = titleLanes(items);
  const guide = drag?.kind === "title" ? drag.guide : null;

  useEffect(() => {
    if (drag?.kind !== "title") return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && cancelRef.current?.();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drag?.kind]);

  const commit = async (title: Title, start: number, dur: number) => {
    const args: OpArgs["update_title"] = { id: title.id, duration_s: round(dur) };
    if (title.shot && starts.has(title.shot)) {
      // Anchored titles stay anchored, to the shot they now start in.
      let anchor = placed[0];
      for (const p of placed) if (p.start <= start + 1e-6) anchor = p;
      args.shot = anchor.id;
      args.start_s = round(Math.max(0, start - anchor.start));
    } else {
      args.start_s = round(Math.max(0, start));
    }
    await op("update_title", args);
  };

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>, title: Title, start: number, dur: number) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.currentTarget;
    el.setPointerCapture(e.pointerId);
    const target = e.target as HTMLElement;
    const edge = target.closest(".tl-title__edge--l") ? "l" : target.closest(".tl-title__edge--r") ? "r" : null;
    const x0 = e.clientX;
    let moved = false;
    let cancelled = false;
    let current: { start: number; dur: number } = { start, dur };
    const cuts = [0, ...placed.map((p) => p.start + p.dur)];

    const update = (ev: PointerEvent) => {
      const dx = ev.clientX - x0;
      if (!moved && Math.abs(dx) <= 3) return;
      moved = true;
      const dt = dx / vp.pps;
      const tol = ev.altKey ? 0 : SNAP_PX / vp.pps;
      const targets = [...cuts, getPlayer().time()];
      let s = start;
      let d = dur;
      let g: number | null = null;
      if (edge === "r") {
        const end = start + dur + dt;
        const snapEnd = nearest(end, targets, tol);
        g = snapEnd;
        d = Math.max(0.2, Math.min(60, (snapEnd ?? end) - start));
      } else if (edge === "l") {
        const end = start + dur;
        const raw = Math.min(end - 0.2, Math.max(0, start + dt));
        const snapStart = nearest(raw, targets, tol);
        g = snapStart;
        s = Math.min(end - 0.2, Math.max(0, snapStart ?? raw));
        d = end - s;
      } else {
        const raw = Math.max(0, start + dt);
        const a = nearest(raw, targets, tol);
        const b = nearest(raw + dur, targets, tol);
        if (a != null && (b == null || Math.abs(a - raw) <= Math.abs(b - raw - dur))) {
          s = a;
          g = a;
        } else if (b != null) {
          s = Math.max(0, b - dur);
          g = b;
        } else s = raw;
      }
      current = { start: s, dur: d };
      setDrag({ kind: "title", id: title.id, start: s, dur: d, guide: g });
    };
    const finish = async () => {
      el.removeEventListener("pointermove", update);
      el.removeEventListener("pointerup", up);
      el.removeEventListener("pointercancel", cancel);
      cancelRef.current = null;
      if (cancelled) return setDrag(null);
      if (!moved) {
        useUi.getState().selectTitle(title.id);
        // Show it fully faded in.
        const fade = Math.min(title.fade_s, dur / 2);
        const now = getPlayer().time();
        if (now < start + fade || now > start + dur - fade) usePlayback.getState().seek(start + Math.min(fade + 0.05, dur / 2));
        navigate.stage("edit");
        return setDrag(null);
      }
      try {
        if (Math.abs(current.start - start) > 1e-4 || Math.abs(current.dur - dur) > 1e-4)
          await commit(title, current.start, current.dur);
        useUi.getState().selectTitle(title.id);
      } catch {
        /* toasted */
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

  return (
    <div
      className="tl-track tl-track--titles"
      onPointerDown={(e) => {
        if (e.button !== 0 || !placed.length || e.detail > 1) return;
        usePlayback.getState().seek(vp.timeAt(e.clientX));
      }}
      onDoubleClick={async (e) => {
        if (!placed.length || (e.target as HTMLElement).closest(".tl-title")) return;
        const at = Math.max(0, Math.min(filmEnd, vp.timeAt(e.clientX)));
        const v = useProject.getState().view;
        if (!v) return;
        try {
          const res = await op("add_title", presetArgs("caption", v, at));
          const id = typeof res.data?.id === "string" ? res.data.id : null;
          if (id) useUi.getState().selectTitle(id);
          navigate.stage("edit");
        } catch {
          /* toasted */
        }
      }}
      title={placed.length ? "Double-click to add a caption" : undefined}
    >
      <div className="tl-lane">
        {items.map(({ title, start, dur }) => {
          const lane = lanes.get(title.id) ?? 0;
          const width = Math.max(6, dur * vp.pps);
          return (
            <div
              key={title.id}
              className={clsx(
                "tl-title",
                selected === title.id && "tl-title--selected",
                drag?.kind === "title" && drag.id === title.id && "tl-title--dragged",
              )}
              style={{
                left: PAD_L + start * vp.pps,
                width,
                top: `calc(${(lane / count) * 100}% + 2px)`,
                height: `calc(${100 / count}% - 4px)`,
              }}
              title={`${title.text.replace(/\n/g, " · ")}${title.shot ? " (follows its shot)" : ""}`}
              onPointerDown={(e) => onPointerDown(e, title, start, dur)}
            >
              <span className="tl-title__edge tl-title__edge--l" />
              {title.shot && width > 40 && <Link2 className="tl-title__link" />}
              {width > 24 && <span className="tl-title__text truncate">{title.text.split("\n")[0]}</span>}
              <span className="tl-title__edge tl-title__edge--r" />
            </div>
          );
        })}
      </div>
      {guide != null && <div className="tl-guide" style={{ left: vp.toView(guide) }} />}
      {placed.length > 0 && titles.length === 0 && <div className="tl-hint tl-hint--quiet">Double-click to add a title</div>}
    </div>
  );
}
