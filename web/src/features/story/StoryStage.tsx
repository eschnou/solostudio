import { useCallback } from "react";
import { ShotInspector } from "@/features/shot/ShotInspector";
import { useProject } from "@/state/project";
import { useUi } from "@/state/ui";
import { DraftTextArea } from "@/ui";
import { BriefSection } from "./BriefSection";
import { CastSection } from "./CastSection";
import { LookSection } from "./LookSection";
import { Storyboard } from "./Storyboard";
import "./story.css";

/** Where the film is written: logline, brief, look, cast and storyboard. */
export function StoryStage() {
  const view = useProject((s) => s.view);
  const op = useProject((s) => s.op);
  const selectedId = useUi((s) => s.selectedShotId);
  const selectShot = useUi((s) => s.selectShot);
  const close = useCallback(() => selectShot(null), [selectShot]);
  if (!view) return null;
  const film = view.film;
  const shots = film.storyboard.shots;
  const inspecting = selectedId && shots.some((s) => s.id === selectedId) ? selectedId : null;
  const hasStills = Object.values(view.status.shots).some((s) => s.still.state !== "missing");

  return (
    <div className="story">
      <div
        className="story-scroll scroll-y"
        onMouseDown={(e) => {
          // Clicking empty paper deselects.
          if (e.target === e.currentTarget) close();
        }}
      >
        <div className="story-col">
          <DraftTextArea
            quiet
            className="story-logline display"
            value={film.storyboard.logline}
            minRows={1}
            maxRows={5}
            placeholder="The film in one sentence"
            aria-label="Logline"
            onCommit={(logline) => void op("set_logline", { logline }).catch(() => {})}
          />
          <BriefSection brief={film.brief} defaultOpen={shots.length === 0} hasStills={hasStills} />
          <LookSection look={film.look} hasShots={shots.length > 0} />
          <CastSection film={film} />
          <Storyboard film={film} />
        </div>
      </div>
      {inspecting && (
        <aside className="story-inspector" aria-label="Shot inspector">
          <ShotInspector shotId={inspecting} onClose={close} />
        </aside>
      )}
    </div>
  );
}
