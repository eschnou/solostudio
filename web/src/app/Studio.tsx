import { useEffect } from "react";
import { ChatPanel } from "@/features/chat/ChatPanel";
import { DeliverStage } from "@/features/deliver/DeliverStage";
import { EditStage } from "@/features/edit/EditStage";
import { SoundStage } from "@/features/sound/SoundStage";
import { StoryStage } from "@/features/story/StoryStage";
import { Timeline } from "@/features/timeline/Timeline";
import { usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { navigate, type Stage, STAGES } from "@/state/route";
import { useUi } from "@/state/ui";
import { Button, EmptyState, ResizeHandle, Spinner } from "@/ui";
import { Topbar } from "./Topbar";
import "./shell.css";

const isTyping = (e: KeyboardEvent) => {
  const el = e.target as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
};

/** App-wide shortcuts. Features add their own (e.g. the timeline's arrows). */
function useShortcuts(stage: Stage) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "z") {
        // Let text fields keep their own undo.
        if (isTyping(e)) return;
        e.preventDefault();
        void (e.shiftKey ? useProject.getState().redo() : useProject.getState().undo());
        return;
      }
      if (mod || e.altKey || isTyping(e)) return;
      if (e.key === " ") {
        e.preventDefault();
        // The monitor lives in Sound and Edit; from elsewhere, go watch.
        if (stage !== "edit" && stage !== "sound") navigate.stage("edit");
        usePlayback.getState().toggle();
      } else if (e.key >= "1" && e.key <= String(STAGES.length)) {
        navigate.stage(STAGES[Number(e.key) - 1].id);
      } else if (e.key.toLowerCase() === "a") {
        useUi.getState().toggleChat();
      } else if (e.key.toLowerCase() === "t" && stage === "edit") {
        useUi.getState().toggleTimeline(); // the timeline belongs to Edit
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stage]);
}

export function Studio({ projectId, stage }: { projectId: string; stage: Stage }) {
  const open = useProject((s) => s.open);
  const close = useProject((s) => s.close);
  const view = useProject((s) => s.view);
  const error = useProject((s) => s.error);
  const { chatOpen, chatWidth, setChatWidth, timelineOpen, timelineHeight, setTimelineHeight } = useUi();
  useShortcuts(stage);

  useEffect(() => {
    void open(projectId);
  }, [projectId, open]);
  useEffect(() => () => close(), [close]);
  useEffect(() => {
    if (view) document.title = `${view.film.title} — SoloStudio`;
    return () => {
      document.title = "SoloStudio";
    };
  }, [view]);

  // Leaving a film stops its preview.
  useEffect(() => () => usePlayback.getState().pause(), [projectId]);

  const ready = view && view.film.id === projectId;

  return (
    <div className="studio">
      <Topbar stage={stage} />
      {!ready ? (
        <div className="studio__center">
          {error ? (
            <EmptyState title="This film could not be opened" action={<Button onClick={navigate.home}>All films</Button>}>
              {error}
            </EmptyState>
          ) : (
            <Spinner />
          )}
        </div>
      ) : (
        <div className="studio__body">
          <div className="studio__main">
            <main className="studio__stage">
              {stage === "story" && <StoryStage />}
              {stage === "sound" && <SoundStage />}
              {stage === "edit" && <EditStage />}
              {stage === "deliver" && <DeliverStage />}
            </main>
            {/* Story writes, Sound scores, Deliver ships: the cut is made in Edit only. */}
            {stage === "edit" && timelineOpen && (
              <>
                <ResizeHandle axis="y" size={timelineHeight} onResize={setTimelineHeight} />
                <section className="studio__timeline" style={{ height: timelineHeight }} aria-label="Timeline">
                  <Timeline />
                </section>
              </>
            )}
          </div>
          {chatOpen && (
            <>
              <ResizeHandle axis="x" size={chatWidth} onResize={setChatWidth} />
              <aside className="studio__chat" style={{ width: chatWidth }} aria-label="Assistant">
                <ChatPanel />
              </aside>
            </>
          )}
        </div>
      )}
    </div>
  );
}
