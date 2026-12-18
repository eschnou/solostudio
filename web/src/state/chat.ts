import { create } from "zustand";
import { ApiError, api, streamChat } from "@/api/client";
import { toast } from "./toasts";
import type { ChatFocus, ChatMessage, ChatTool } from "@/api/types";
import { getRoute } from "./route";
import { useUi } from "./ui";

/** The assistant turn being streamed. Becomes a ChatMessage when it ends. */
export interface LiveTurn {
  text: string;
  thinking: string;
  tools: ChatTool[];
  startedAt: number;
  /** When the model stopped thinking and started answering / acting. */
  thinkingEndedAt: number | null;
  /** What the turn is waiting for before the model can answer ("Waking the assistant"). */
  status?: string;
}

interface ChatState {
  projectId: string | null;
  messages: ChatMessage[];
  live: LiveTurn | null;
  loading: boolean;
  /** A message to send as soon as the project's conversation is loaded (Home → "Draft the film"). */
  pending: { projectId: string; text: string } | null;
  /** Seconds the model spent thinking, by assistant message id (only for turns seen live). */
  thoughtFor: Record<string, number>;

  load: (projectId: string) => Promise<void>;
  /** Send a message. `focus` defaults to the current stage and selected shot. */
  send: (text: string, focus?: ChatFocus) => Promise<void>;
  stop: () => Promise<void>;
  clear: () => Promise<void>;
  kickoff: (projectId: string, text: string) => void;
}

let abort: AbortController | null = null;

const emptyTurn = (): LiveTurn => ({ text: "", thinking: "", tools: [], startedAt: Date.now(), thinkingEndedAt: null });

function defaultFocus(): ChatFocus {
  const route = getRoute();
  return {
    stage: route.name === "project" ? route.stage : undefined,
    shot_id: useUi.getState().selectedShotId,
  };
}

export const useChat = create<ChatState>((set, get) => ({
  projectId: null,
  messages: [],
  live: null,
  loading: false,
  pending: null,
  thoughtFor: {},

  load: async (projectId) => {
    if (get().projectId !== projectId) {
      abort?.abort();
      set({ projectId, messages: [], live: null, loading: true });
    }
    try {
      const { messages } = await api.chat(projectId);
      if (get().projectId !== projectId) return;
      // Don't clobber a turn that started streaming while we were loading.
      if (!get().live) set({ messages });
    } catch {
      /* assistant unavailable: the panel shows the system status */
    } finally {
      if (get().projectId === projectId) set({ loading: false });
    }
    const pending = get().pending;
    if (pending && pending.projectId === projectId) {
      set({ pending: null });
      void get().send(pending.text);
    }
  },

  send: async (text, focus) => {
    const projectId = get().projectId;
    const message = text.trim();
    if (!projectId || !message || get().live) return;
    const optimistic: ChatMessage = { id: `local-${Date.now()}`, role: "user", text: message, created_at: Date.now() / 1000 };
    set({ messages: [...get().messages, optimistic], live: emptyTurn() });
    abort = new AbortController();
    const patch = (fn: (turn: LiveTurn) => LiveTurn) => {
      const live = get().live;
      if (live && get().projectId === projectId) set({ live: fn(live) });
    };
    const answering = (turn: LiveTurn): LiveTurn => (turn.thinkingEndedAt ? turn : { ...turn, thinkingEndedAt: Date.now() });
    let finished = false;
    const finish = (final: ChatMessage) => {
      if (finished || get().projectId !== projectId) return;
      finished = true;
      const live = get().live;
      const thought =
        live && live.thinking ? ((live.thinkingEndedAt ?? Date.now()) - live.startedAt) / 1000 : null;
      set({
        messages: [...get().messages, final],
        live: null,
        thoughtFor: thought != null ? { ...get().thoughtFor, [final.id]: thought } : get().thoughtFor,
      });
    };
    const fail = (reason: string) => {
      const live = get().live;
      finish({
        id: `local-${Date.now()}-a`,
        role: "assistant",
        text: live?.text ?? "",
        thinking: live?.thinking || undefined,
        tools: live?.tools.length ? live.tools : undefined,
        created_at: Date.now() / 1000,
        error: reason,
      });
    };
    try {
      await streamChat(
        projectId,
        message,
        focus ?? defaultFocus(),
        (e) => {
          switch (e.event) {
            case "start":
              set({ messages: get().messages.map((m) => (m.id === optimistic.id ? e.data.message : m)) });
              break;
            case "status":
              // The clock for "thought for Ns" starts when the wait is over.
              patch((t) => ({ ...t, status: e.data.text || undefined, startedAt: Date.now() }));
              break;
            case "thinking":
              patch((t) => ({ ...t, status: undefined, thinking: t.thinking + e.data.delta }));
              break;
            case "text":
              // `replace` takes back the text of an answer the server aborted and is retrying.
              patch((t) => ({ ...answering(t), status: undefined, text: e.data.replace ?? t.text + (e.data.delta ?? "") }));
              break;
            case "tool":
              patch((t) => {
                const turn = { ...answering(t), status: undefined };
                const existing = turn.tools.find((x) => x.id === e.data.id);
                const next: ChatTool = {
                  id: e.data.id,
                  name: e.data.name,
                  args: e.data.args ?? existing?.args ?? {},
                  ok: e.data.status !== "error",
                  summary: e.data.summary ?? existing?.summary ?? "",
                  status: e.data.status,
                };
                return {
                  ...turn,
                  tools: existing ? turn.tools.map((x) => (x.id === next.id ? next : x)) : [...turn.tools, next],
                };
              });
              break;
            case "done":
              finish(e.data.message);
              break;
            case "error":
              fail(e.data.message);
              break;
          }
        },
        abort.signal,
      );
      if (!finished) fail("The assistant stopped before finishing.");
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      fail(aborted ? "stopped" : err instanceof Error ? err.message : String(err));
    } finally {
      abort = null;
    }
  },

  stop: async () => {
    const projectId = get().projectId;
    if (!projectId || !get().live) return;
    try {
      await api.stopChat(projectId);
    } catch {
      /* fall through to the local abort */
    }
    abort?.abort();
  },

  clear: async () => {
    const projectId = get().projectId;
    if (!projectId) return;
    await get().stop();
    // The server answers 409 while the stopped turn is still winding down: retry briefly.
    for (let attempt = 0; ; attempt++) {
      try {
        await api.clearChat(projectId);
        break;
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 409) || attempt >= 5) {
          toast.error(err);
          return;
        }
        await new Promise((r) => setTimeout(r, 300));
      }
    }
    if (get().projectId === projectId) set({ messages: [], live: null, thoughtFor: {} });
  },

  kickoff: (projectId, text) => set({ pending: { projectId, text } }),
}));
