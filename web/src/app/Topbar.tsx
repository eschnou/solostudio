import { MessageSquare, PanelBottom, Redo2, Undo2 } from "lucide-react";
import { QueueButton } from "@/features/queue/QueueButton";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { navigate, type Stage, STAGES } from "@/state/route";
import { useUi } from "@/state/ui";
import { DraftInput, IconButton } from "@/ui";
import { SystemStatus } from "./SystemStatus";

export function BrandMark() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <circle cx="12" cy="12" r="8.2" fill="none" stroke="currentColor" strokeWidth="2" />
      <path d="M10 8.3v7.4l6.2-3.7z" fill="currentColor" />
    </svg>
  );
}

export function Topbar({ stage }: { stage: Stage }) {
  const view = useProject((s) => s.view);
  const op = useProject((s) => s.op);
  const undo = useProject((s) => s.undo);
  const redo = useProject((s) => s.redo);
  const chatOpen = useUi((s) => s.chatOpen);
  const toggleChat = useUi((s) => s.toggleChat);
  const timelineOpen = useUi((s) => s.timelineOpen);
  const toggleTimeline = useUi((s) => s.toggleTimeline);

  return (
    <header className="topbar">
      <div className="topbar__left">
        <button type="button" className="brand" title="All films" aria-label="All films" onClick={navigate.home}>
          <BrandMark />
        </button>
        {view && (
          <>
            <DraftInput
              quiet
              className="topbar__title"
              value={view.film.title}
              aria-label="Film title"
              onCommit={(title) => title.trim() && void op("rename_film", { title: title.trim() })}
              style={{ width: `${Math.max(8, view.film.title.length + 2)}ch` }}
            />
            <span className="topbar__meta mono">
              {view.timeline.shots.length ? `${seconds(view.timeline.duration_s)} · ${view.timeline.shots.length} shots` : view.film.brief.aspect}
            </span>
          </>
        )}
      </div>

      <nav className="stages" aria-label="Stages">
        {STAGES.map((s, i) => (
          <button
            key={s.id}
            type="button"
            className="stage-tab"
            aria-current={s.id === stage ? "page" : undefined}
            title={`${s.hint} (${i + 1})`}
            onClick={() => navigate.stage(s.id)}
          >
            <span className="stage-tab__n">{i + 1}</span>
            {s.label}
          </button>
        ))}
      </nav>

      <div className="topbar__right">
        <QueueButton />
        <SystemStatus />
        <span className="topbar__sep" />
        <IconButton label="Undo (⌘Z)" disabled={!view?.can_undo} onClick={() => void undo()}>
          <Undo2 />
        </IconButton>
        <IconButton label="Redo (⇧⌘Z)" disabled={!view?.can_redo} onClick={() => void redo()}>
          <Redo2 />
        </IconButton>
        <span className="topbar__sep" />
        {stage === "edit" && (
          <IconButton label="Timeline (T)" active={timelineOpen} onClick={toggleTimeline}>
            <PanelBottom />
          </IconButton>
        )}
        <IconButton label="Assistant (A)" active={chatOpen} onClick={toggleChat}>
          <MessageSquare />
        </IconButton>
      </div>
    </header>
  );
}
