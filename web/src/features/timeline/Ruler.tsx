import { useRef } from "react";
import type { ProjectView } from "@/api/types";
import { getPlayer } from "@/features/player/engine";
import { cssVar, fitCanvas } from "@/features/player/hooks";
import { usePlayback } from "@/state/playback";
import { rulerLabel, rulerSteps } from "./geometry";
import { useOnScroll, useViewport } from "./viewport";

const H = 18;

/** Time ruler; press and drag to scrub. */
export function Ruler({ view }: { view: ProjectView }) {
  const vp = useViewport();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const filmEnd = view.timeline.duration_s;
  const empty = view.timeline.shots.length === 0;

  useOnScroll(vp, () => {
    const c = canvasRef.current;
    if (!c || vp.width <= 0) return;
    const ctx = fitCanvas(c, vp.width, H);
    if (!ctx) return;
    const { major, minor } = rulerSteps(vp.pps);
    const t0 = Math.max(0, (vp.sx() - 10) / vp.pps - major);
    const t1 = vp.duration + major;
    const tEnd = Math.min(t1, (vp.sx() + vp.width) / vp.pps + major);
    const line = cssVar("--line-2");
    const text = cssVar("--text-3");
    const faint = cssVar("--text-4");

    // Past the end of the film.
    const xe = vp.toView(empty ? 0 : filmEnd);
    if (xe < vp.width) {
      ctx.fillStyle = "rgba(0,0,0,0.28)";
      ctx.fillRect(Math.max(0, xe), 0, vp.width - Math.max(0, xe), H);
    }

    ctx.font = `10px ${cssVar("--font-mono")}`;
    ctx.textBaseline = "alphabetic";
    // Minor ticks.
    if (minor * vp.pps >= 5) {
      ctx.fillStyle = line;
      const first = Math.ceil(t0 / minor);
      for (let i = first; i * minor <= tEnd; i++) {
        const t = i * minor;
        if (t > vp.duration + 1e-6) break;
        if (Math.abs(t / major - Math.round(t / major)) < 1e-6) continue;
        const x = Math.round(vp.toView(t)) + 0.5;
        ctx.fillRect(x - 0.5, H - 4, 1, 4);
      }
    }
    // Major ticks with labels.
    const firstMajor = Math.ceil(t0 / major - 1e-9);
    for (let i = firstMajor; i * major <= tEnd; i++) {
      const t = i * major;
      if (t > vp.duration + 1e-6) break;
      const x = Math.round(vp.toView(t));
      ctx.fillStyle = faint;
      ctx.fillRect(x, H - 8, 1, 8);
      ctx.fillStyle = text;
      ctx.fillText(rulerLabel(t, major), x + 4, 11);
    }
  }, [vp.pps, vp.width, vp.duration, filmEnd, empty]);

  return (
    <div
      className="tl-ruler"
      onPointerDown={(e) => {
        if (e.button !== 0 || empty) return;
        e.preventDefault();
        const el = e.currentTarget;
        el.setPointerCapture(e.pointerId);
        const pb = usePlayback.getState();
        const resume = pb.playing;
        if (resume) pb.pause();
        el.dataset.scrubbing = "true";
        pb.seek(vp.timeAt(e.clientX));
        const move = (ev: PointerEvent) => usePlayback.getState().seek(vp.timeAt(ev.clientX));
        const up = () => {
          el.removeEventListener("pointermove", move);
          el.removeEventListener("pointerup", up);
          el.removeEventListener("pointercancel", up);
          delete el.dataset.scrubbing;
          if (resume && getPlayer().time() < getPlayer().filmDuration()) usePlayback.getState().play();
        };
        el.addEventListener("pointermove", move);
        el.addEventListener("pointerup", up);
        el.addEventListener("pointercancel", up);
      }}
    >
      <canvas ref={canvasRef} className="tl-canvas" />
    </div>
  );
}
