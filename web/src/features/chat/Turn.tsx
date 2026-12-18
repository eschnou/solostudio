import clsx from "clsx";
import { Check, ChevronRight, X } from "lucide-react";
import { useState } from "react";
import type { ChatMessage, ChatTool } from "@/api/types";
import type { LiveTurn } from "@/state/chat";
import { useProject } from "@/state/project";
import { useUi } from "@/state/ui";
import { Spinner } from "@/ui";
import { Markdown } from "./Markdown";

const TOOL_VERBS: Record<string, string> = {
  write_storyboard: "Writing the storyboard",
  set_logline: "Writing the logline",
  update_brief: "Updating the brief",
  set_look: "Setting the look",
  upsert_cast: "Updating the cast",
  remove_cast: "Removing a cast member",
  add_shot: "Adding a shot",
  update_shot: "Editing a shot",
  remove_shot: "Removing a shot",
  move_shot: "Moving a shot",
  set_soundtrack: "Writing the soundtrack",
  update_soundtrack: "Updating the soundtrack",
  set_mix: "Adjusting the mix",
  add_title: "Adding a title",
  update_title: "Editing a title",
  remove_title: "Removing a title",
  rename_film: "Renaming the film",
  generate_stills: "Queueing stills",
  generate_cast_refs: "Queueing cast references",
  generate_music: "Queueing the music",
  render_clips: "Queueing clips",
  look_at: "Looking at the pictures",
  get_status: "Checking the film",
};

function toolLabel(tool: ChatTool): string {
  if (tool.summary) return tool.summary;
  const verb = TOOL_VERBS[tool.name];
  if (verb) return `${verb}…`;
  const words = tool.name.replace(/_/g, " ");
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}…`;
}

/** The shot a tool call is about, if any (to select it on click). */
function toolShot(tool: ChatTool, shotIds: Set<string>): string | null {
  for (const key of ["id", "shot_id", "shot"]) {
    const v = tool.args?.[key];
    if (typeof v === "string" && shotIds.has(v)) return v;
  }
  return null;
}

function Tools({ tools }: { tools: ChatTool[] }) {
  const shots = useProject((s) => s.view?.film.storyboard.shots);
  const selectShot = useUi((s) => s.selectShot);
  const ids = new Set((shots ?? []).map((s) => s.id));
  return (
    <ul className="chat-tools">
      {tools.map((t) => {
        const status = t.status ?? (t.ok ? "ok" : "error");
        const shot = toolShot(t, ids);
        const body = (
          <>
            <span className={clsx("chat-tool__icon", `chat-tool__icon--${status}`)}>
              {status === "running" ? <Spinner /> : status === "ok" ? <Check /> : <X />}
            </span>
            <span className="chat-tool__text" title={toolLabel(t)}>{toolLabel(t)}</span>
          </>
        );
        return (
          <li key={t.id} className={clsx("chat-tool", status === "error" && "chat-tool--error")}>
            {shot ? (
              <button type="button" className="chat-tool__btn" title="Select this shot" onClick={() => selectShot(shot)}>
                {body}
              </button>
            ) : (
              <div className="chat-tool__btn chat-tool__btn--static">{body}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Thinking({ text, live, seconds }: { text: string; live: boolean; seconds: number | null }) {
  const [open, setOpen] = useState(false);
  const label = live ? "Thinking…" : seconds != null ? `Thought for ${Math.max(1, Math.round(seconds))}s` : "Thought";
  return (
    <div className="chat-think">
      <button type="button" className={clsx("chat-think__toggle", live && "chat-think__toggle--live")} aria-expanded={open} onClick={() => setOpen(!open)}>
        <ChevronRight className={clsx("chat-think__chev", open && "chat-think__chev--open")} />
        <span>{label}</span>
      </button>
      {open && <div className="chat-think__body selectable">{text}</div>}
    </div>
  );
}

export function UserMessage({ message }: { message: ChatMessage }) {
  return (
    <div className="chat-user">
      <div className="chat-user__bubble selectable">{message.text}</div>
    </div>
  );
}

function errorText(error: string): { text: string; quiet: boolean } {
  if (error === "stopped") return { text: "Stopped.", quiet: true };
  if (/assistant not available/i.test(error)) return { text: "The assistant is not available right now. Check that the local model server is running.", quiet: false };
  return { text: error, quiet: false };
}

/** An assistant turn: thinking (collapsed), tool activity, prose. Live while streaming. */
export function AssistantTurn({
  text,
  thinking,
  tools,
  error,
  live,
  thoughtSeconds,
}: {
  text: string;
  thinking?: string;
  tools?: ChatTool[];
  error?: string;
  live?: LiveTurn | null;
  thoughtSeconds?: number | null;
}) {
  const thinkingLive = !!live && !live.thinkingEndedAt;
  const seconds = live ? (live.thinkingEndedAt ? (live.thinkingEndedAt - live.startedAt) / 1000 : null) : (thoughtSeconds ?? null);
  const empty = !text && !thinking && !(tools && tools.length);
  const err = error ? errorText(error) : null;
  return (
    <div className="chat-asst">
      {thinking ? <Thinking text={thinking} live={thinkingLive} seconds={seconds} /> : null}
      {tools && tools.length > 0 && <Tools tools={tools} />}
      {text && <Markdown className={clsx("chat-md selectable", live && "chat-md--live")} text={text} />}
      {live && !thinkingLive && !live.text && !(tools ?? []).some((t) => t.status === "running") && (thinking || !empty) && (
        <div className="chat-wait" aria-label="Working">
          <span />
          <span />
          <span />
        </div>
      )}
      {live && empty && live.status && <div className="chat-status">{live.status}…</div>}
      {live && empty && !live.status && (
        <div className="chat-wait" aria-label="Working">
          <span />
          <span />
          <span />
        </div>
      )}
      {err && <div className={clsx("chat-error", err.quiet && "chat-error--quiet")}>{err.text}</div>}
    </div>
  );
}
