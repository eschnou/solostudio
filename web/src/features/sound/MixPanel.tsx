import type { Mix, ProjectView } from "@/api/types";
import { getPlayer } from "@/features/player/engine";
import { num, slotAsset, str } from "@/lib/media";
import { useProject } from "@/state/project";
import { Button, Slider } from "@/ui";

const pct = (v: number) => `${Math.round(v * 100)}%`;
const secs = (v: number) => `${v.toFixed(1)}s`;

/** Beat grid and how the music lines up with the film. */
export function CutToMusic({ view }: { view: ProjectView }) {
  const op = useProject((s) => s.op);
  const tl = view.timeline;
  const st = view.film.soundtrack;
  const music = slotAsset(view, view.status.music);
  const key = str(music?.meta, "key");
  const musicDur = num(music?.meta, "duration_s") ?? 0;
  const bpm = tl.bpm;
  const beat = bpm ? 60 / bpm : 0.5;
  const shots = tl.shots.length;
  const maxOffset = Math.max(0, Math.floor((musicDur - 1) * 10) / 10);

  const fit = (unit: "beat" | "bar") => {
    if (!bpm) return;
    void op("fit_to_music", { bpm, beats_per_bar: tl.beats_per_bar, unit }).catch(() => undefined);
  };

  return (
    <section className="sound-card sound-panel">
      <div className="sound-card__head">
        <span className="eyebrow">Cut to the music</span>
        <span className="mono sound-tempo">{bpm ? `${Math.round(bpm)} BPM${key ? ` · ${key}` : ""}` : "No tempo yet"}</span>
      </div>
      <div className="sound-row">
        <Button size="sm" disabled={!bpm || !shots} onClick={() => fit("beat")} title="Move every cut to the nearest beat">
          Snap cuts to beats
        </Button>
        <Button size="sm" disabled={!bpm || !shots} onClick={() => fit("bar")} title="Move every cut to the nearest bar">
          to bars
        </Button>
      </div>
      <SliderRow
        label="Grid nudge"
        hint="Line the beat grid up with the music"
        value={st.beat_offset_s}
        min={-beat / 2}
        max={beat / 2}
        step={0.005}
        disabled={!bpm}
        format={(v) => `${v >= 0 ? "+" : "−"}${Math.abs(v * 1000).toFixed(0)}ms`}
        onCommit={(beat_offset_s) => op("update_soundtrack", { beat_offset_s: Math.round(beat_offset_s * 1000) / 1000 })}
      />
      <SliderRow
        label="Music starts at"
        hint="Skip the start of the take"
        value={Math.min(st.offset_s, maxOffset)}
        min={0}
        max={Math.max(0.1, maxOffset)}
        step={0.1}
        disabled={!music || maxOffset <= 0}
        format={secs}
        onLive={(offset_s) => getPlayer().preview({ offset_s })}
        onCommit={(offset_s) => op("update_soundtrack", { offset_s })}
        onDone={() => getPlayer().preview({ offset_s: undefined })}
      />
    </section>
  );
}

/** Levels and fades, audible while dragging. */
export function MixPanel({ view }: { view: ProjectView }) {
  const op = useProject((s) => s.op);
  const mix = view.film.mix;
  const set = (k: keyof Mix) => ({
    onLive: (v: number) => getPlayer().preview({ mix: { [k]: v } }),
    onCommit: (v: number) => op("set_mix", { [k]: v }),
    onDone: () => getPlayer().preview({ mix: { [k]: undefined } }),
  });
  return (
    <section className="sound-card sound-panel">
      <div className="sound-card__head">
        <span className="eyebrow">Mix</span>
      </div>
      <SliderRow label="Music" value={mix.music_gain} min={0} max={2} step={0.01} format={pct} {...set("music_gain")} />
      <SliderRow
        label="Clip sound"
        hint="The sound generated with each clip"
        value={mix.ambience_gain}
        min={0}
        max={2}
        step={0.01}
        format={pct}
        {...set("ambience_gain")}
      />
      <SliderRow label="Fade in" value={mix.fade_in_s} min={0} max={10} step={0.1} format={secs} {...set("fade_in_s")} />
      <SliderRow label="Fade out" value={mix.fade_out_s} min={0} max={10} step={0.1} format={secs} {...set("fade_out_s")} />
    </section>
  );
}

function SliderRow({
  label,
  hint,
  value,
  min,
  max,
  step,
  format,
  disabled,
  onLive,
  onCommit,
  onDone,
}: {
  label: string;
  hint?: string;
  value: number;
  min: number;
  max: number;
  step: number;
  format: (v: number) => string;
  disabled?: boolean;
  onLive?: (v: number) => void;
  onCommit: (v: number) => Promise<unknown>;
  onDone?: () => void;
}) {
  return (
    <div className="sound-slider" title={hint}>
      <span className="sound-slider__label">{label}</span>
      <Slider
        value={value}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        format={format}
        onChange={onLive}
        onCommit={(v) => {
          // Keep the live value until the film has it, so nothing jumps.
          void onCommit(v)
            .catch(() => undefined)
            .finally(() => onDone?.());
        }}
      />
    </div>
  );
}
