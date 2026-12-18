import { RefreshCw, Sparkles } from "lucide-react";
import { useState } from "react";
import type { ProjectView } from "@/api/types";
import { Monitor } from "@/features/player/Monitor";
import { NumField } from "@/features/edit/NumField";
import { eta } from "@/lib/format";
import { useSlotJob } from "@/state/jobs";
import { useProject } from "@/state/project";
import { Button, DraftTextArea, Field, Progress, Segmented } from "@/ui";
import { CutToMusic, MixPanel } from "./MixPanel";
import { Takes } from "./Takes";
import "./Sound.css";

/** Soundtrack, takes, beat grid and mix, with a monitor to watch the cut against the music. */
export function SoundStage() {
  const view = useProject((s) => s.view);
  if (!view) return null;
  return (
    <div className="sound">
      <div className="sound-left">
        <SoundtrackCard view={view} />
        <Takes view={view} />
      </div>
      <div className="sound-right">
        <div className="sound-monitor">
          <Monitor size="medium" />
        </div>
        <div className="sound-panels">
          <CutToMusic view={view} />
          <MixPanel view={view} />
        </div>
      </div>
    </div>
  );
}

function SoundtrackCard({ view }: { view: ProjectView }) {
  const op = useProject((s) => s.op);
  const generate = useProject((s) => s.generate);
  const st = view.film.soundtrack;
  const job = useSlotJob(view.film.id, "music");
  const [lyricsMode, setLyricsMode] = useState(st.lyrics.trim().length > 0);
  const [starting, setStarting] = useState(false);
  const slot = view.status.music;
  const described = st.prompt.trim().length > 0;

  const run = async (force: boolean) => {
    setStarting(true);
    try {
      await generate("music", { force });
    } catch {
      /* toasted */
    } finally {
      setStarting(false);
    }
  };

  const action =
    slot.state === "missing"
      ? { label: "Generate", icon: <Sparkles />, force: false, primary: true }
      : slot.state === "stale"
        ? { label: "Re-render", icon: <RefreshCw />, force: false, primary: true }
        : { label: "New take", icon: <RefreshCw />, force: true, primary: false };

  return (
    <section className="sound-card">
      <div className="sound-card__head">
        <span className="eyebrow">Soundtrack</span>
        {slot.state === "stale" && <span className="sound-stale">Description changed since this take</span>}
      </div>
      <Field label="Description" hint="Genre, instruments, mood">
        <DraftTextArea
          value={st.prompt}
          minRows={3}
          maxRows={8}
          placeholder="Slow cinematic underscore, low strings and a lone piano, building to a warm resolve"
          onCommit={(prompt) => void op("set_soundtrack", { prompt }).catch(() => undefined)}
        />
      </Field>
      <div className="sound-row">
        <span className="sound-label sound-label--col">Vocals</span>
        <Segmented
          value={lyricsMode ? "lyrics" : "instrumental"}
          options={[
            { value: "instrumental", label: "Instrumental" },
            { value: "lyrics", label: "Lyrics" },
          ]}
          onChange={(v) => {
            setLyricsMode(v === "lyrics");
            if (v === "instrumental" && st.lyrics) void op("set_soundtrack", { lyrics: "" }).catch(() => undefined);
          }}
        />
      </div>
      <div className="sound-row">
        <span className="sound-label sound-label--col">Tempo</span>
        <Segmented
          value={st.bpm == null ? "auto" : "set"}
          options={[
            { value: "auto", label: "Auto" },
            { value: "set", label: "BPM" },
          ]}
          onChange={(v) => {
            if (v === "auto") void op("update_soundtrack", { clear_bpm: true }).catch(() => undefined);
            else void op("set_soundtrack", { bpm: Math.round(view.timeline.bpm ?? 100) }).catch(() => undefined);
          }}
        />
        {st.bpm != null && (
          <NumField
            className="sound-bpm"
            value={st.bpm}
            min={40}
            max={220}
            step={1}
            digits={0}
            aria-label="Tempo in BPM"
            onCommit={(bpm) => void op("set_soundtrack", { bpm }).catch(() => undefined)}
          />
        )}
      </div>
      {lyricsMode && (
        <Field label="Lyrics" hint="[Verse] / [Chorus] tags">
          <DraftTextArea
            value={st.lyrics}
            minRows={4}
            maxRows={12}
            placeholder={"[Verse]\nThe light went out at the edge of the sea…"}
            onCommit={(lyrics) => void op("set_soundtrack", { lyrics }).catch(() => undefined)}
          />
        </Field>
      )}
      {job ? (
        <div className="sound-job">
          <div className="sound-job__row">
            <span className="truncate">{job.status === "queued" ? "Queued" : job.message || "Composing"}</span>
            {job.status === "running" && job.eta_s != null && <span className="mono faint">{eta(job.eta_s)}</span>}
          </div>
          <Progress value={job.status === "running" ? job.progress : null} />
        </div>
      ) : (
        <div className="sound-row sound-row--end">
          {!described && <span className="faint sound-hint">Describe the music first</span>}
          <Button
            variant={action.primary ? "primary" : "secondary"}
            icon={action.icon}
            disabled={!described}
            loading={starting}
            onClick={() => void run(action.force)}
          >
            {action.label}
          </Button>
        </div>
      )}
    </section>
  );
}
