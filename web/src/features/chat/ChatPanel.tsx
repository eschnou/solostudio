import { ArrowUp, Eraser, Film, MoreHorizontal, PanelRightClose, Square, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Film as FilmT, ProjectView } from "@/api/types";
import { seconds } from "@/lib/format";
import { useChat } from "@/state/chat";
import { useProject } from "@/state/project";
import { getRoute } from "@/state/route";
import { useSystem } from "@/state/system";
import { useUi } from "@/state/ui";
import { IconButton, Menu, Spinner, TextArea } from "@/ui";
import { AssistantTurn, UserMessage } from "./Turn";
import "./chat.css";

/** What to suggest next, given where the film is. */
function suggestions(view: ProjectView | null): string[] {
  if (!view) return [];
  const film: FilmT = view.film;
  const shots = film.storyboard.shots;
  if (shots.length === 0) return ["Draft the storyboard", "Suggest a look for this film", "Who should be in it?"];
  const out: string[] = [];
  const total = shots.reduce((t, s) => t + s.duration_s, 0);
  const target = film.brief.duration_s;
  if (target > 0 && Math.abs(total - target) / target > 0.1) out.push(`Tighten it to ${seconds(target)}`);
  const stills = shots.map((s) => view.status.shots[s.id]?.still.state);
  if (stills.every((s) => s === "ready")) out.push("Check the stills and fix what doesn't fit");
  if (!film.soundtrack.prompt.trim()) out.push("Write the soundtrack");
  if (film.titles.length === 0) out.push("Add an opening title");
  if (out.length < 2) out.push("What would make this film stronger?");
  return out.slice(0, 3);
}

function FocusChip({ shotId, onClear }: { shotId: string; onClear: () => void }) {
  const shots = useProject((s) => s.view?.film.storyboard.shots);
  const index = shots?.findIndex((s) => s.id === shotId) ?? -1;
  if (!shots || index < 0) return null;
  const shot = shots[index];
  return (
    <div className="chat-focus" title="The assistant will know you mean this shot">
      <Film />
      <span className="truncate">
        Shot {index + 1}
        {shot.title ? ` · ${shot.title}` : ""}
      </span>
      <button type="button" className="chat-focus__x" aria-label="Don't refer to this shot" onClick={onClear}>
        <X />
      </button>
    </div>
  );
}

function Composer({ disabled, reason }: { disabled: boolean; reason: string }) {
  const live = useChat((s) => !!s.live);
  const send = useChat((s) => s.send);
  const stop = useChat((s) => s.stop);
  const selected = useUi((s) => s.selectedShotId);
  const [text, setText] = useState("");
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [stopping, setStopping] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const focusShot = selected && selected !== dismissed ? selected : null;

  useEffect(() => {
    if (!live) setStopping(false);
  }, [live]);

  const submit = () => {
    const msg = text.trim();
    if (!msg || live || disabled) return;
    const route = getRoute();
    void send(msg, { stage: route.name === "project" ? route.stage : undefined, shot_id: focusShot });
    setText("");
  };

  return (
    <div className="chat-composer" ref={ref}>
      {focusShot && <FocusChip shotId={focusShot} onClear={() => setDismissed(focusShot)} />}
      <div className="chat-composer__box" data-disabled={disabled}>
        <TextArea
          className="chat-composer__input"
          value={text}
          minRows={1}
          maxRows={8}
          disabled={disabled}
          placeholder={disabled ? reason : live ? "The assistant is working…" : "Ask for a change, or a draft"}
          aria-label="Message the assistant"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
            if (e.key === "Escape") (e.target as HTMLTextAreaElement).blur();
          }}
        />
        {live ? (
          <button
            type="button"
            className="chat-composer__send chat-composer__send--stop"
            aria-label="Stop"
            title="Stop the assistant"
            disabled={stopping}
            onClick={() => {
              setStopping(true);
              void stop();
            }}
          >
            {stopping ? <Spinner /> : <Square />}
          </button>
        ) : (
          <button type="button" className="chat-composer__send" aria-label="Send" title="Send (↵)" disabled={!text.trim() || disabled} onClick={submit}>
            <ArrowUp />
          </button>
        )}
      </div>
    </div>
  );
}

export function ChatPanel() {
  const projectId = useProject((s) => s.id);
  const view = useProject((s) => s.view);
  const messages = useChat((s) => s.messages);
  const live = useChat((s) => s.live);
  const loading = useChat((s) => s.loading);
  const thoughtFor = useChat((s) => s.thoughtFor);
  const chatProject = useChat((s) => s.projectId);
  const system = useSystem((s) => s.system);
  const connected = useSystem((s) => s.connected);
  const toggleChat = useUi((s) => s.toggleChat);
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  // Load the film's conversation (this also sends a pending kickoff from Home).
  useEffect(() => {
    if (projectId && chatProject !== projectId) void useChat.getState().load(projectId);
  }, [projectId, chatProject]);

  // Follow the conversation while the user is at the bottom.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages, live]);

  const llm = system?.llm;
  // The first hello may carry a placeholder ("checking…") before the real health check.
  const offline = !connected || (llm ? !llm.ok && !/checking/i.test(llm.detail) : false);
  const ready = chatProject === projectId;
  const lastIsUser = messages.length > 0 && messages[messages.length - 1].role === "user";
  const chips = !live && !offline && !lastIsUser ? suggestions(view) : [];
  const send = (t: string) => void useChat.getState().send(t);

  return (
    <div className="chat">
      <header className="chat-head">
        <span className="chat-head__title">Assistant</span>
        <span className="chat-head__model truncate" title={llm?.model}>
          {llm?.detail || llm?.model || ""}
        </span>
        <span className="grow" />
        <Menu
          align="end"
          items={[
            {
              label: "Clear conversation",
              icon: <Eraser />,
              disabled: messages.length === 0 && !live,
              onSelect: () => void useChat.getState().clear(),
            },
          ]}
        >
          {(open) => (
            <IconButton label="Conversation options" size="sm" onClick={open}>
              <MoreHorizontal />
            </IconButton>
          )}
        </Menu>
        <IconButton label="Hide assistant (A)" size="sm" onClick={toggleChat}>
          <PanelRightClose />
        </IconButton>
      </header>

      {offline && (
        <div className="chat-offline" role="status">
          <span className="chat-offline__dot" />
          <div>
            <div className="chat-offline__title">{connected ? "The assistant is offline" : "Not connected to SoloStudio"}</div>
            <div className="chat-offline__text">
              {connected ? (
                <>
                  {llm?.detail ? `${llm.detail}. ` : ""}Start the local model server (<code className="selectable">mtplx serve</code>) and this panel comes
                  back by itself.
                </>
              ) : (
                <>The backend is not reachable. It reconnects by itself once it runs again.</>
              )}
            </div>
          </div>
        </div>
      )}

      <div
        className="chat-scroll scroll-y"
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        }}
      >
        {!ready || (loading && messages.length === 0 && !live) ? (
          <div className="chat-loading">
            <Spinner />
          </div>
        ) : messages.length === 0 && !live ? (
          <div className="chat-intro">
            <p className="chat-intro__lead">Tell me what to change, or ask for a draft.</p>
            <p>
              I can write and rework the storyboard, the look and the cast, write the soundtrack, add titles and queue renders. Select a shot to talk
              about it.
            </p>
          </div>
        ) : (
          <div className="chat-log">
            {messages.map((m) =>
              m.role === "user" ? (
                <UserMessage key={m.id} message={m} />
              ) : (
                <AssistantTurn key={m.id} text={m.text} thinking={m.thinking} tools={m.tools} error={m.error} thoughtSeconds={thoughtFor[m.id] ?? null} />
              ),
            )}
            {live && <AssistantTurn text={live.text} thinking={live.thinking} tools={live.tools} live={live} />}
          </div>
        )}
        {chips.length > 0 && ready && (
          <div className="chat-suggest">
            {chips.map((c) => (
              <button key={c} type="button" className="chat-suggest__chip" onClick={() => send(c)}>
                {c}
              </button>
            ))}
          </div>
        )}
      </div>

      <Composer disabled={offline || !ready} reason={offline ? "The assistant is offline" : "Loading the conversation…"} />
    </div>
  );
}
