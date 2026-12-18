import { ArrowRightToLine, Film, FoldHorizontal, Magnet, Maximize, Music, Pause, Play, Type, ZoomIn, ZoomOut } from "lucide-react";
import { type CSSProperties, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ProjectView } from "@/api/types";
import { getPlayer } from "@/features/player/engine";
import { useLiveTime } from "@/features/player/hooks";
import { clamp, timecode } from "@/lib/format";
import { usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { useUi } from "@/state/ui";
import { IconButton, Menu } from "@/ui";
import { layout, MAX_PPS, PAD_L, PAD_R, type Placed } from "./geometry";
import { MusicTrack } from "./MusicTrack";
import { Ruler } from "./Ruler";
import { ShotsTrack } from "./ShotsTrack";
import { useTimelinePrefs } from "./store";
import { TitlesTrack } from "./TitlesTrack";
import { type Viewport, ViewportContext } from "./viewport";
import "./Timeline.css";

/** A drag in progress: the film as it would be if released now. */
export type Drag =
  | { kind: "retime"; id: string; dur: number; snapped: boolean; next: { id: string; dur: number } | null }
  | { kind: "move"; id: string; index: number; x: number }
  | { kind: "title"; id: string; start: number; dur: number; guide: number | null };

const isTyping = (e: KeyboardEvent) => {
  const el = e.target as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
};

/** The film over time: ruler, shots, music and titles on one scale. */
export function Timeline() {
  const view = useProject((s) => s.view);
  if (!view) return null;
  return <TimelineView view={view} />;
}

function TimelineView({ view }: { view: ProjectView }) {
  const areaRef = useRef<HTMLDivElement>(null);
  const needleRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [zoomPps, setZoomPps] = useState<number | null>(null); // null = fit the film
  const [drag, setDrag] = useState<Drag | null>(null);
  const sxRef = useRef(0);
  const scrollSubs = useRef(new Set<() => void>());

  const tl = view.timeline;
  const shots = view.film.storyboard.shots;
  const empty = shots.length === 0;
  const duration = empty ? Math.max(5, view.film.brief.duration_s) : Math.max(0.1, tl.duration_s);
  const fitPps = width > 0 ? Math.max(1, (width - PAD_L - PAD_R) / duration) : 40;
  const pps = Math.min(MAX_PPS, Math.max(fitPps, zoomPps ?? fitPps));
  const contentW = PAD_L + duration * pps + PAD_R;
  const maxScroll = Math.max(0, contentW - width);

  // Live layout: committed durations and order, with the drag applied.
  const placed: Placed[] = useMemo(() => {
    const durs = new Map(shots.map((s) => [s.id, s.duration_s]));
    let order = shots.map((s) => s.id);
    if (drag?.kind === "move") {
      order = order.filter((id) => id !== drag.id);
      order.splice(drag.index, 0, drag.id);
    }
    return layout(order, (id) => {
      if (drag?.kind === "retime" && drag.id === id) return drag.dur;
      if (drag?.kind === "retime" && drag.next?.id === id) return drag.next.dur; // a rolled cut
      return durs.get(id) ?? 1;
    });
  }, [shots, drag]);

  // ── scroll (imperative) ───────────────────────────────────────────
  const maxScrollRef = useRef(maxScroll);
  maxScrollRef.current = maxScroll;
  const setScroll = useCallback((x: number) => {
    const next = clamp(Math.round(x), 0, maxScrollRef.current);
    if (next === sxRef.current) return;
    sxRef.current = next;
    areaRef.current?.style.setProperty("--tl-sx", String(next));
    scrollSubs.current.forEach((fn) => fn());
  }, []);

  const ppsRef = useRef(pps);
  ppsRef.current = pps;
  const vp: Viewport = useMemo(
    () => ({
      pps,
      width,
      duration,
      sx: () => sxRef.current,
      setScroll,
      onScroll: (fn) => {
        scrollSubs.current.add(fn);
        return () => scrollSubs.current.delete(fn);
      },
      toView: (t) => PAD_L + t * pps - sxRef.current,
      timeAt: (clientX) => {
        const r = areaRef.current?.getBoundingClientRect();
        return (clientX - (r?.left ?? 0) + sxRef.current - PAD_L) / pps;
      },
    }),
    [pps, width, duration, setScroll],
  );

  // Keep the scroll valid when zoom or length change.
  useLayoutEffect(() => {
    const next = clamp(sxRef.current, 0, maxScroll);
    sxRef.current = -1; // force notify
    setScroll(next);
  }, [maxScroll, pps, setScroll]);

  useLayoutEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    ro.observe(el);
    setWidth(Math.floor(el.getBoundingClientRect().width));
    return () => ro.disconnect();
  }, []);

  // ── zoom ──────────────────────────────────────────────────────────
  const zoomTo = useCallback(
    (nextPps: number, anchorX?: number) => {
      const cur = ppsRef.current;
      const target = clamp(nextPps, fitPps, MAX_PPS);
      // Buttons and the slider zoom around the playhead when it is in view.
      const needleX = PAD_L + getPlayer().time() * cur - sxRef.current;
      const ax = anchorX ?? (needleX >= 0 && needleX <= width ? needleX : width / 2);
      const tAt = (ax + sxRef.current - PAD_L) / cur;
      setZoomPps(target <= fitPps * 1.001 ? null : target);
      // Keep the time under the anchor where it is.
      const nextContent = PAD_L + duration * target + PAD_R;
      maxScrollRef.current = Math.max(0, nextContent - width);
      setScroll(PAD_L + tAt * target - ax);
    },
    [fitPps, width, duration, setScroll],
  );

  // Wheel: ⌘/ctrl (and pinch) zooms at the pointer; otherwise scrolls sideways.
  useEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        const r = el.getBoundingClientRect();
        zoomTo(ppsRef.current * Math.exp(-e.deltaY * 0.0075), e.clientX - r.left);
        return;
      }
      if (maxScrollRef.current <= 0) return;
      const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      if (!d) return;
      e.preventDefault();
      setScroll(sxRef.current + d);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [zoomTo, setScroll]);

  // ── needle (every frame, no React) ────────────────────────────────
  const placeNeedle = useCallback(
    (t: number) => {
      const n = needleRef.current;
      if (!n) return;
      const x = PAD_L + t * ppsRef.current - sxRef.current;
      n.style.transform = `translateX(${x}px)`;
      n.style.visibility = x < -1 || x > width + 1 || empty ? "hidden" : "visible";
    },
    [width, empty],
  );
  useLiveTime((t) => {
    placeNeedle(t);
    // Page the view to keep the needle visible.
    if (dragRef.current || maxScrollRef.current <= 0) return;
    const x = PAD_L + t * ppsRef.current - sxRef.current;
    if (x > width - 24 || x < 0) {
      setScroll(PAD_L + t * ppsRef.current - (usePlayback.getState().playing ? 40 : width / 2));
      placeNeedle(t);
    }
  });
  const dragRef = useRef(drag);
  dragRef.current = drag;
  useEffect(() => vp.onScroll(() => placeNeedle(getPlayer().time())), [vp, placeNeedle]);
  useLayoutEffect(() => placeNeedle(getPlayer().time()), [pps, placeNeedle]);

  // ── keys: ← → shots, Home / End ───────────────────────────────────
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e)) return;
      const t = getPlayer().time();
      const list = useProject.getState().view?.timeline.shots ?? [];
      if (!list.length) return;
      const pb = usePlayback.getState();
      let target: (typeof list)[number] | undefined;
      if (e.key === "ArrowLeft") target = [...list].reverse().find((s) => s.start_s < t - 0.05) ?? list[0];
      else if (e.key === "ArrowRight") target = list.find((s) => s.start_s > t + 0.001);
      else if (e.key === "Home") {
        e.preventDefault();
        pb.seek(0);
        return;
      } else if (e.key === "End") {
        e.preventDefault();
        pb.seek(useProject.getState().view?.timeline.duration_s ?? 0);
        return;
      } else return;
      e.preventDefault();
      if (!target) return;
      pb.seek(target.start_s);
      useUi.getState().selectShot(target.id);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <ViewportContext.Provider value={vp}>
      <div className="tl" data-dragging={drag ? drag.kind : undefined}>
        <TimelineBar view={view} zoomed={zoomPps != null} pps={pps} fitPps={fitPps} onZoom={zoomTo} />
        <div className="tl-body">
          <div className="tl-gutter" aria-hidden>
            <div className="tl-gutter__cell" />
            <div className="tl-gutter__cell" title="Shots">
              <Film />
            </div>
            <div className="tl-gutter__cell" title="Music">
              <Music />
            </div>
            <div className="tl-gutter__cell" title="Titles">
              <Type />
            </div>
          </div>
          <div className="tl-area" ref={areaRef} style={{ "--tl-sx": 0 } as CSSProperties}>
            <Ruler view={view} />
            <ShotsTrack view={view} placed={placed} drag={drag} setDrag={setDrag} />
            <MusicTrack view={view} />
            <TitlesTrack view={view} placed={placed} drag={drag} setDrag={setDrag} />
            <div className="tl-needle" ref={needleRef} />
            <Scrollbar contentW={contentW} />
          </div>
        </div>
      </div>
    </ViewportContext.Provider>
  );
}

function TimelineBar({
  view,
  zoomed,
  pps,
  fitPps,
  onZoom,
}: {
  view: ProjectView;
  zoomed: boolean;
  pps: number;
  fitPps: number;
  onZoom: (pps: number) => void;
}) {
  const playing = usePlayback((s) => s.playing);
  const snap = useTimelinePrefs((s) => s.snap);
  const setSnap = useTimelinePrefs((s) => s.setSnap);
  const trim = useTimelinePrefs((s) => s.trim);
  const setTrim = useTimelinePrefs((s) => s.setTrim);
  const tcRef = useRef<HTMLSpanElement>(null);
  const last = useRef("");
  useLiveTime((t) => {
    const s = timecode(t);
    if (s !== last.current && tcRef.current) {
      last.current = s;
      tcRef.current.textContent = s;
    }
  });
  const tl = view.timeline;
  const music = view.status.music.asset_id ? view.assets[view.status.music.asset_id] : null;
  const key = typeof music?.meta?.key === "string" ? (music.meta.key as string) : null;
  const hasGrid = !!tl.bpm;
  const empty = tl.shots.length === 0;

  // Zoom slider on a log scale from "fit" to the deepest zoom.
  const span = Math.log(MAX_PPS / fitPps);
  const zoomPos = span > 0 ? Math.log(pps / fitPps) / span : 0;

  return (
    <div className="tl-bar">
      <IconButton
        label={playing ? "Pause (Space)" : "Play (Space)"}
        size="sm"
        className="tl-bar__play"
        disabled={empty}
        onClick={() => usePlayback.getState().toggle()}
      >
        {playing ? <Pause /> : <Play />}
      </IconButton>
      <span className="tl-bar__tc mono">
        <span ref={tcRef}>{timecode(0)}</span>
        <span className="faint"> / {timecode(tl.duration_s)}</span>
      </span>
      <span className="grow" />
      {hasGrid && (
        <span className="tl-bar__meta mono" title="Tempo of the selected music take">
          {Math.round(tl.bpm!)} BPM{key ? ` · ${key}` : ""}
        </span>
      )}
      <Menu
        align="end"
        items={[
          {
            label: "Snap cuts to beats",
            hint: snap === "beat" ? "✓" : undefined,
            disabled: !hasGrid,
            onSelect: () => setSnap("beat"),
          },
          {
            label: "Snap cuts to bars",
            hint: snap === "bar" ? "✓" : undefined,
            disabled: !hasGrid,
            onSelect: () => setSnap("bar"),
          },
          { label: "No snapping", hint: snap === "off" ? "✓" : undefined, onSelect: () => setSnap("off") },
        ]}
      >
        {(open) => (
          <button
            type="button"
            className="tl-bar__snap"
            data-on={snap !== "off" && hasGrid}
            title={hasGrid ? "Snapping (hold Alt to bypass)" : "Snapping needs music with a tempo"}
            onClick={open}
          >
            <Magnet />
            {!hasGrid ? "Snap" : snap === "off" ? "Off" : snap === "bar" ? "Bars" : "Beats"}
          </button>
        )}
      </Menu>
      <button
        type="button"
        className="tl-bar__snap"
        data-on={trim === "ripple"}
        title={
          trim === "roll"
            ? "Roll: dragging a cut moves only that cut, and the film keeps its length. Click for ripple; hold Shift while dragging for one ripple."
            : "Ripple: dragging a cut changes that shot's length and moves everything after it. Click for roll; hold Shift while dragging for one roll."
        }
        onClick={() => setTrim(trim === "roll" ? "ripple" : "roll")}
      >
        {trim === "roll" ? <FoldHorizontal /> : <ArrowRightToLine />}
        {trim === "roll" ? "Roll" : "Ripple"}
      </button>
      <span className="tl-bar__sep" />
      <IconButton label="Zoom out" size="sm" disabled={!zoomed} onClick={() => onZoom(pps / 1.6)}>
        <ZoomOut />
      </IconButton>
      <input
        className="tl-bar__zoom"
        type="range"
        min={0}
        max={1000}
        value={Math.round(zoomPos * 1000)}
        aria-label="Zoom"
        style={{ "--fill": `${zoomPos * 100}%` } as CSSProperties}
        onChange={(e) => onZoom(fitPps * Math.exp((Number(e.target.value) / 1000) * span))}
      />
      <IconButton label="Zoom in" size="sm" disabled={pps >= MAX_PPS - 0.5} onClick={() => onZoom(pps * 1.6)}>
        <ZoomIn />
      </IconButton>
      <IconButton label="Fit the film" size="sm" active={!zoomed} onClick={() => onZoom(0)}>
        <Maximize />
      </IconButton>
    </div>
  );
}

/** Thin horizontal scrollbar, shown when zoomed in. */
function Scrollbar({ contentW }: { contentW: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const thumbRef = useRef<HTMLDivElement>(null);
  const vpCtx = useViewportSafe();
  const visible = vpCtx && contentW > vpCtx.width + 1;
  useEffect(() => {
    if (!vpCtx) return;
    const place = () => {
      const thumb = thumbRef.current;
      if (!thumb || !vpCtx.width) return;
      const w = Math.max(24, (vpCtx.width / contentW) * vpCtx.width);
      const max = Math.max(1, contentW - vpCtx.width);
      thumb.style.width = `${w}px`;
      thumb.style.transform = `translateX(${(vpCtx.sx() / max) * (vpCtx.width - w)}px)`;
    };
    place();
    return vpCtx.onScroll(place);
  }, [vpCtx, contentW]);
  if (!visible || !vpCtx) return null;
  return (
    <div className="tl-scrollbar" ref={ref}>
      <div
        className="tl-scrollbar__thumb"
        ref={thumbRef}
        onPointerDown={(e) => {
          e.preventDefault();
          e.stopPropagation();
          e.currentTarget.setPointerCapture(e.pointerId);
          const x0 = e.clientX;
          const s0 = vpCtx.sx();
          const w = Math.max(24, (vpCtx.width / contentW) * vpCtx.width);
          const ratio = (contentW - vpCtx.width) / Math.max(1, vpCtx.width - w);
          const el = e.currentTarget;
          const move = (ev: PointerEvent) => vpCtx.setScroll(s0 + (ev.clientX - x0) * ratio);
          const up = () => {
            el.removeEventListener("pointermove", move);
            el.removeEventListener("pointerup", up);
          };
          el.addEventListener("pointermove", move);
          el.addEventListener("pointerup", up);
        }}
      />
    </div>
  );
}

function useViewportSafe() {
  return useContext(ViewportContext);
}
