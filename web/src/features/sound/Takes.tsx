import clsx from "clsx";
import { AlertTriangle, Music, Pause, Play, Trash2 } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { fileUrl } from "@/api/client";
import type { Asset, ProjectView } from "@/api/types";
import { cssVar, drawWaveform, fitCanvas, usePeaks } from "@/features/player/hooks";
import { clock } from "@/lib/format";
import { num, str } from "@/lib/media";
import { usePlayback } from "@/state/playback";
import { takesOf, useProject } from "@/state/project";
import { ConfirmModal, EmptyState, IconButton } from "@/ui";

// ── audition: one take at a time, outside the film's clock ──────────────

const audition = {
  el: null as HTMLAudioElement | null,
  id: null as string | null,
  subs: new Set<() => void>(),
  get audio() {
    if (!this.el) {
      this.el = new Audio();
      this.el.preload = "auto";
      const notify = () => this.subs.forEach((f) => f());
      this.el.addEventListener("play", notify);
      this.el.addEventListener("pause", notify);
      this.el.addEventListener("ended", () => {
        this.id = null;
        notify();
      });
    }
    return this.el;
  },
  toggle(id: string, url: string) {
    const a = this.audio;
    if (this.id === id && !a.paused) {
      a.pause();
      return;
    }
    if (this.id !== id) {
      this.id = id;
      a.src = url;
    }
    usePlayback.getState().pause();
    void a.play().catch(() => undefined);
    this.subs.forEach((f) => f());
  },
  stop() {
    if (this.el && !this.el.paused) this.el.pause();
  },
  playingId(): string | null {
    return this.el && !this.el.paused ? this.id : null;
  },
};

// Playing the film stops an audition.
usePlayback.subscribe((s, prev) => {
  if (s.playing && !prev.playing) audition.stop();
});

function useAuditionId(): string | null {
  return useSyncExternalStore(
    (cb) => {
      audition.subs.add(cb);
      return () => audition.subs.delete(cb);
    },
    () => audition.playingId(),
  );
}

/** Every music take: audition, pick, delete. */
export function Takes({ view }: { view: ProjectView }) {
  const takes = takesOf(view, "music", null);
  const op = useProject((s) => s.op);
  const deleteAsset = useProject((s) => s.deleteAsset);
  const playingId = useAuditionId();
  const [confirm, setConfirm] = useState<Asset | null>(null);
  const selected = view.film.soundtrack.take;
  const filmDur = view.timeline.duration_s;
  const offset = view.film.soundtrack.offset_s;

  useEffect(() => () => audition.stop(), []);

  return (
    <section className="sound-card sound-takes">
      <div className="sound-card__head">
        <span className="eyebrow">Takes</span>
        {takes.length > 0 && <span className="faint mono sound-count">{takes.length}</span>}
      </div>
      {takes.length === 0 ? (
        <EmptyState icon={<Music />} title="No music yet">
          Describe the soundtrack and generate it. Every take is kept here.
        </EmptyState>
      ) : (
        <div className="sound-takes__list" role="radiogroup" aria-label="Music takes">
          {takes.map((a, i) => {
            const dur = num(a.meta, "duration_s") ?? num(a.params, "duration_s") ?? 0;
            const bpm = num(a.meta, "bpm") ?? num(a.params, "bpm");
            const key = str(a.meta, "key");
            const short = dur > 0 && dur - offset < filmDur - 0.05;
            const isSel = a.id === selected;
            return (
              <div
                key={a.id}
                role="radio"
                aria-checked={isSel}
                tabIndex={0}
                className={clsx("sound-take", isSel && "sound-take--selected")}
                onClick={() => {
                  if (isSel) return;
                  const seed = num(a.params, "seed");
                  void op("update_soundtrack", { take: a.id, ...(seed != null ? { seed } : {}) }).catch(() => undefined);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    (e.currentTarget as HTMLElement).click();
                  }
                }}
              >
                <IconButton
                  label={playingId === a.id ? "Stop listening" : "Listen"}
                  size="sm"
                  className="sound-take__play"
                  active={playingId === a.id}
                  onClick={(e) => {
                    e.stopPropagation();
                    audition.toggle(a.id, fileUrl(view.film.id, a.file));
                  }}
                >
                  {playingId === a.id ? <Pause /> : <Play />}
                </IconButton>
                <div className="sound-take__body">
                  <TakeWave
                    projectId={view.film.id}
                    asset={a}
                    playing={playingId === a.id}
                    filmEnd={dur > 0 ? (filmDur + offset) / dur : null}
                  />
                  <div className="sound-take__meta">
                    <span className="sound-take__name">Take {takes.length - i}</span>
                    <span className="mono faint">
                      {[bpm ? `${Math.round(bpm)} BPM` : null, key, dur ? clock(dur) : null].filter(Boolean).join(" · ")}
                    </span>
                  </div>
                  {short && (
                    <div className="sound-take__warn">
                      <AlertTriangle />
                      Ends {Math.max(0, filmDur - (dur - offset)).toFixed(1)}s before the film
                    </div>
                  )}
                </div>
                <span className="sound-take__radio" aria-hidden />
                <IconButton
                  label="Delete take"
                  size="sm"
                  className="sound-take__del"
                  onClick={(e) => {
                    e.stopPropagation();
                    setConfirm(a);
                  }}
                >
                  <Trash2 />
                </IconButton>
              </div>
            );
          })}
        </div>
      )}
      {confirm && (
        <ConfirmModal
          title="Delete this take?"
          onClose={() => setConfirm(null)}
          onConfirm={() => {
            if (audition.id === confirm.id) audition.stop();
            void deleteAsset(confirm.id).catch(() => undefined);
          }}
        >
          The music file is removed from the film's folder. This cannot be undone.
        </ConfirmModal>
      )}
    </section>
  );
}

function TakeWave({
  projectId,
  asset,
  playing,
  filmEnd,
}: {
  projectId: string;
  asset: Asset;
  playing: boolean;
  /** Fraction of the take where the film ends. */
  filmEnd: number | null;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const headRef = useRef<HTMLDivElement>(null);
  const peaks = usePeaks(projectId, asset.id);
  const [w, setW] = useState(0);

  useLayoutEffect(() => {
    const c = ref.current;
    if (!c) return;
    const ro = new ResizeObserver(() => setW(c.clientWidth));
    ro.observe(c);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    const c = ref.current;
    if (!c || !w) return;
    const ctx = fitCanvas(c, w, 26);
    if (!ctx || !peaks) return;
    const music = cssVar("--music");
    drawWaveform(ctx, peaks, { x0: 0, x1: w, t0: 0, t1: peaks.duration_s, top: 1, height: 24, color: music });
    if (filmEnd != null && filmEnd < 1) {
      // Dim what plays after the film ends.
      ctx.fillStyle = "rgba(18, 18, 20, 0.6)";
      ctx.fillRect(Math.round(filmEnd * w), 0, w, 26);
    }
  }, [w, peaks, filmEnd]);

  useEffect(() => {
    if (!playing) {
      if (headRef.current) headRef.current.style.opacity = "0";
      return;
    }
    let raf = 0;
    const tick = () => {
      const a = audition.el;
      const h = headRef.current;
      if (a && h && a.duration > 0) {
        h.style.opacity = "1";
        h.style.left = `${(a.currentTime / a.duration) * 100}%`;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  return (
    <div className="sound-wave">
      <canvas ref={ref} className="sound-wave__canvas" />
      <div ref={headRef} className="sound-wave__head" />
    </div>
  );
}
