import { useRef, useState } from "react";
import { clamp, timecode } from "@/lib/format";
import { usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { getPlayer } from "./engine";
import { useLiveTime } from "./hooks";

/**
 * The monitor's position bar: the whole film, shot boundaries as notches, drag
 * to scrub (playback pauses while scrubbing and resumes after).
 */
export function Scrubber({ disabled }: { disabled?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const fillRef = useRef<HTMLDivElement>(null);
  const knobRef = useRef<HTMLDivElement>(null);
  const timeline = useProject((s) => s.view?.timeline);
  const [hover, setHover] = useState<{ x: number; t: number; shot: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const duration = timeline?.duration_s ?? 0;

  useLiveTime((t) => {
    const f = duration > 0 ? clamp(t / duration, 0, 1) : 0;
    if (fillRef.current) fillRef.current.style.transform = `scaleX(${f})`;
    if (knobRef.current) knobRef.current.style.left = `${f * 100}%`;
  });

  const timeAt = (clientX: number) => {
    const r = ref.current!.getBoundingClientRect();
    return { x: clamp(clientX - r.left, 0, r.width), t: clamp((clientX - r.left) / r.width, 0, 1) * duration };
  };
  const shotAt = (t: number) => {
    const shots = timeline?.shots ?? [];
    let i = 0;
    while (i + 1 < shots.length && shots[i + 1].start_s <= t) i++;
    return i;
  };

  return (
    <div
      ref={ref}
      className="monitor-scrub"
      data-disabled={disabled || duration <= 0}
      data-dragging={dragging}
      onPointerDown={(e) => {
        if (disabled || duration <= 0 || e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        const pb = usePlayback.getState();
        const resume = pb.playing;
        if (resume) pb.pause();
        setDragging(true);
        pb.seek(timeAt(e.clientX).t);
        const el = e.currentTarget;
        const move = (ev: PointerEvent) => usePlayback.getState().seek(timeAt(ev.clientX).t);
        const up = () => {
          el.removeEventListener("pointermove", move);
          el.removeEventListener("pointerup", up);
          el.removeEventListener("pointercancel", up);
          setDragging(false);
          if (resume && getPlayer().time() < duration) usePlayback.getState().play();
        };
        el.addEventListener("pointermove", move);
        el.addEventListener("pointerup", up);
        el.addEventListener("pointercancel", up);
      }}
      onPointerMove={(e) => {
        if (disabled || duration <= 0) return;
        const { x, t } = timeAt(e.clientX);
        setHover({ x, t, shot: shotAt(t) });
      }}
      onPointerLeave={() => setHover(null)}
    >
      <div className="monitor-scrub__track">
        <div ref={fillRef} className="monitor-scrub__fill" />
        {duration > 0 &&
          timeline?.shots
            .slice(1)
            .map((s) => <span key={s.id} className="monitor-scrub__cut" style={{ left: `${(s.start_s / duration) * 100}%` }} />)}
      </div>
      <div ref={knobRef} className="monitor-scrub__knob" />
      {hover && (
        <div className="monitor-scrub__tip mono" style={{ left: hover.x }}>
          {timecode(hover.t)} · {hover.shot + 1}
        </div>
      )}
    </div>
  );
}
