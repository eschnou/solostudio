import { useLayoutEffect, useRef, useState } from "react";
import type { ProjectView } from "@/api/types";
import { cssVar, drawWaveform, fitCanvas, usePeaks } from "@/features/player/hooks";
import { usePlayback } from "@/state/playback";
import { navigate } from "@/state/route";
import { useTimelinePrefs } from "./store";
import { useOnScroll, useViewport } from "./viewport";

/** Waveform of the selected music take on film time, with the beat grid. */
export function MusicTrack({ view }: { view: ProjectView }) {
  const vp = useViewport();
  const ref = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const snap = useTimelinePrefs((s) => s.snap);
  const assetId = view.status.music.asset_id;
  const asset = assetId ? view.assets[assetId] : null;
  const peaks = usePeaks(view.film.id, asset?.id);
  const tl = view.timeline;
  const offset = view.film.soundtrack.offset_s;
  const filmEnd = tl.duration_s;
  const stale = view.status.music.state === "stale";
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setHeight(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useOnScroll(vp, () => {
    const c = canvasRef.current;
    const box = ref.current;
    if (!c || !box || vp.width <= 0) return;
    const h = height || box.clientHeight;
    const ctx = fitCanvas(c, vp.width, h);
    if (!ctx) return;
    const xStart = Math.max(0, vp.toView(0));
    const xEnd = Math.min(vp.width, vp.toView(filmEnd));
    if (peaks && peaks.duration_s > 0) {
      const x0 = vp.toView(-offset);
      const x1 = vp.toView(peaks.duration_s - offset);
      drawWaveform(ctx, peaks, {
        x0,
        x1,
        t0: 0,
        t1: peaks.duration_s,
        top: 3,
        height: h - 6,
        color: stale ? "rgba(230, 192, 79, 0.45)" : "rgba(79, 195, 200, 0.62)",
        clipX: [xStart, xEnd],
      });
      // The film runs past the end of the music.
      if (x1 < xEnd) {
        const a = Math.max(xStart, x1);
        ctx.save();
        ctx.beginPath();
        ctx.rect(a, 0, xEnd - a, h);
        ctx.clip();
        ctx.strokeStyle = "rgba(230, 192, 79, 0.16)";
        ctx.lineWidth = 1;
        for (let x = a - h; x < xEnd; x += 6) {
          ctx.beginPath();
          ctx.moveTo(x, h);
          ctx.lineTo(x + h, 0);
          ctx.stroke();
        }
        ctx.restore();
      }
    }
    // Beat grid: bars stronger.
    if (tl.bpm && tl.bpm > 0) {
      const beat = 60 / tl.bpm;
      const perBar = Math.max(1, tl.beats_per_bar);
      const beatPx = beat * vp.pps;
      const barPx = beatPx * perBar;
      const on = snap !== "off";
      if (barPx >= 4) {
        const tA = Math.max(0, (vp.sx() - 20) / vp.pps);
        const tB = Math.min(filmEnd, (vp.sx() + vp.width) / vp.pps);
        const k0 = Math.ceil((tA - tl.beat_offset_s) / beat);
        const k1 = Math.floor((tB - tl.beat_offset_s) / beat);
        const strong = cssVar("--text");
        for (let k = k0; k <= k1; k++) {
          const isBar = ((k % perBar) + perBar) % perBar === 0;
          if (!isBar && beatPx < 5) continue;
          const x = Math.round(vp.toView(tl.beat_offset_s + k * beat));
          ctx.globalAlpha = isBar ? (on ? 0.3 : 0.18) : on ? 0.22 : 0.12;
          ctx.fillStyle = strong;
          if (isBar) ctx.fillRect(x, 0, 1, h);
          else {
            ctx.fillRect(x, 0, 1, 3);
            ctx.fillRect(x, h - 3, 1, 3);
          }
        }
        ctx.globalAlpha = 1;
      }
    }
  }, [vp.pps, vp.width, height, peaks, offset, filmEnd, tl.bpm, tl.beats_per_bar, tl.beat_offset_s, snap, stale]);

  return (
    <div
      ref={ref}
      className="tl-track tl-track--music"
      onPointerDown={(e) => {
        if (e.button !== 0 || !tl.shots.length) return;
        usePlayback.getState().seek(vp.timeAt(e.clientX));
      }}
    >
      <canvas ref={canvasRef} className="tl-canvas" />
      {!asset && (
        <div className="tl-hint">
          No music yet.{" "}
          <button type="button" className="tl-hint__link" onClick={() => navigate.stage("sound")}>
            Write the soundtrack
          </button>
        </div>
      )}
    </div>
  );
}
