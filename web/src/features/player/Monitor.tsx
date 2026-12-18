import clsx from "clsx";
import { Clapperboard, Maximize2, Minimize2, Pause, Play, Repeat, Volume2, VolumeX } from "lucide-react";
import { type CSSProperties, useEffect, useLayoutEffect, useRef, useState } from "react";
import { timecode } from "@/lib/format";
import { type PreviewSource, usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { EmptyState, IconButton, Segmented } from "@/ui";
import { getPlayer } from "./engine";
import { useLiveTime, usePlayerInfo } from "./hooks";
import { Scrubber } from "./Scrubber";
import "./Monitor.css";

const SOURCES: { value: PreviewSource; label: string; title: string }[] = [
  { value: "auto", label: "Auto", title: "Best material of each shot" },
  { value: "final", label: "Final", title: "Prefer final clips" },
  { value: "draft", label: "Draft", title: "Prefer draft clips" },
  { value: "stills", label: "Stills", title: "Stills only (animatic)" },
];

/**
 * The film at the playhead: picture, titles and sound from the playback engine,
 * letterboxed in the film's aspect, with transport controls under it.
 */
export function Monitor({ size = "large" }: { size?: "large" | "medium" }) {
  const rootRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const timeline = useProject((s) => s.view?.timeline);
  const [fullscreen, setFullscreen] = useState(false);

  useLayoutEffect(() => {
    const host = frameRef.current;
    if (!host) return;
    const player = getPlayer();
    player.attach(host);
    return () => player.detach(host);
  }, []);

  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === rootRef.current);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  const w = timeline?.width || 16;
  const h = timeline?.height || 9;
  const empty = !timeline || timeline.shots.length === 0;

  const toggleFullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void rootRef.current?.requestFullscreen();
  };

  return (
    <div ref={rootRef} className={clsx("monitor", `monitor--${size}`, fullscreen && "monitor--fullscreen")}>
      <div className="monitor-viewport" onDoubleClick={toggleFullscreen}>
        <div className="monitor-frame" ref={frameRef} style={{ "--ar": w / h } as CSSProperties}>
          {!empty && <MonitorLabel />}
          {empty && (
            <div className="monitor-empty">
              <EmptyState icon={<Clapperboard />} title="Nothing to play yet">
                Shots appear here as the storyboard is written.
              </EmptyState>
            </div>
          )}
        </div>
        <SoundBlocked />
      </div>
      <Transport size={size} fullscreen={fullscreen} onFullscreen={toggleFullscreen} disabled={empty} />
    </div>
  );
}

function MonitorLabel() {
  const info = usePlayerInfo();
  if (info.index < 0) return null;
  const what =
    info.kind === "clip" ? (info.quality === "final" ? "Final" : "Draft") : info.kind === "still" ? "Still" : "Not rendered";
  const tone = info.kind === "clip" ? (info.quality ?? "draft") : info.kind === "still" ? "still" : "none";
  return (
    <div className="monitor-label" data-tone={tone}>
      <span className="monitor-label__n mono">{info.index + 1}</span>
      <span className="monitor-label__dot" />
      <span>{info.loading ? `${what} · loading` : what}</span>
      {info.state === "stale" && info.kind !== "none" && <span className="monitor-label__stale">out of date</span>}
    </div>
  );
}

function SoundBlocked() {
  const blocked = usePlayback((s) => s.soundBlocked);
  if (!blocked) return null;
  return (
    <button type="button" className="monitor-unmute" onClick={() => usePlayback.getState().setSoundBlocked(false)}>
      <VolumeX />
      Sound off — click to unmute
    </button>
  );
}

function Transport({
  size,
  fullscreen,
  onFullscreen,
  disabled,
}: {
  size: "large" | "medium";
  fullscreen: boolean;
  onFullscreen: () => void;
  disabled: boolean;
}) {
  const playing = usePlayback((s) => s.playing);
  const loop = usePlayback((s) => s.loop);
  const muted = usePlayback((s) => s.muted);
  const source = usePlayback((s) => s.source);
  const duration = useProject((s) => s.view?.timeline.duration_s ?? 0);
  const tcRef = useRef<HTMLSpanElement>(null);
  const last = useRef("");

  useLiveTime((t) => {
    const s = timecode(t);
    if (s !== last.current && tcRef.current) {
      last.current = s;
      tcRef.current.textContent = s;
    }
  });

  const pb = usePlayback.getState;
  return (
    <div className="monitor-transport">
      <Scrubber disabled={disabled} />
      <div className="monitor-controls">
        <IconButton
          label={playing ? "Pause (Space)" : "Play (Space)"}
          size={size === "large" ? "lg" : "md"}
          className="monitor-play"
          disabled={disabled}
          onClick={() => pb().toggle()}
        >
          {playing ? <Pause /> : <Play />}
        </IconButton>
        <span className="monitor-tc mono">
          <span ref={tcRef}>{timecode(0)}</span>
          <span className="monitor-tc__total"> / {timecode(duration)}</span>
        </span>
        <span className="grow" />
        <Segmented<PreviewSource>
          value={source}
          options={SOURCES}
          onChange={(v) => pb().setSource(v)}
          className="monitor-source"
        />
        <IconButton label={loop ? "Loop on" : "Loop off"} active={loop} onClick={() => pb().setLoop(!loop)}>
          <Repeat />
        </IconButton>
        <IconButton label={muted ? "Unmute" : "Mute"} active={muted} onClick={() => pb().setMuted(!muted)}>
          {muted ? <VolumeX /> : <Volume2 />}
        </IconButton>
        <IconButton label={fullscreen ? "Exit full screen" : "Full screen"} onClick={onFullscreen}>
          {fullscreen ? <Minimize2 /> : <Maximize2 />}
        </IconButton>
      </div>
    </div>
  );
}
