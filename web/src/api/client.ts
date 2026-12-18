import type {
  ChatFocus,
  ChatMessage,
  GenerateKind,
  GenerateOptions,
  Job,
  NewProject,
  OpArgs,
  OpName,
  OpResponse,
  Peaks,
  ProjectSummary,
  ProjectView,
  Quality,
  SystemInfo,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(method: string, path: string, body?: unknown, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      ...init,
    });
  } catch {
    throw new ApiError("SoloStudio's backend is not reachable.", 0);
  }
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (data?.error) message = String(data.error);
      else if (data?.detail) message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(message, res.status);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const p = (id: string) => `/projects/${encodeURIComponent(id)}`;

export const api = {
  system: () => request<SystemInfo>("GET", "/system"),

  projects: () => request<ProjectSummary[]>("GET", "/projects"),
  createProject: (body: NewProject) => request<ProjectView>("POST", "/projects", body),
  project: (id: string) => request<ProjectView>("GET", p(id)),
  deleteProject: (id: string) => request<{ ok: boolean }>("DELETE", p(id)),
  duplicateProject: (id: string) => request<ProjectView>("POST", `${p(id)}/duplicate`, {}),

  op: <K extends OpName>(id: string, op: K, args: OpArgs[K]) =>
    request<OpResponse>("POST", `${p(id)}/ops`, { op, args }),
  undo: (id: string) => request<ProjectView>("POST", `${p(id)}/undo`, {}),
  redo: (id: string) => request<ProjectView>("POST", `${p(id)}/redo`, {}),

  filmYaml: async (id: string) => (await fetch(`/api${p(id)}/film.yaml`)).text(),
  putFilmYaml: (id: string, yaml: string) =>
    request<ProjectView>("PUT", `${p(id)}/film.yaml`, undefined, {
      headers: { "Content-Type": "text/yaml" },
      body: yaml,
    }),

  generate: (id: string, kind: GenerateKind, opts: GenerateOptions = {}) =>
    request<{ jobs: Job[] }>("POST", `${p(id)}/generate`, { kind, ...opts }),
  produce: (id: string) => request<{ jobs: Job[] }>("POST", `${p(id)}/produce`, {}),
  exportFilm: (id: string, quality: Quality) => request<{ job: Job }>("POST", `${p(id)}/export`, { quality }),
  deleteAsset: (id: string, assetId: string) =>
    request<ProjectView>("DELETE", `${p(id)}/assets/${encodeURIComponent(assetId)}`),
  reveal: (id: string, path?: string) => request<{ ok: boolean }>("POST", `${p(id)}/reveal`, { path }),
  peaks: (id: string, assetId: string) => request<Peaks>("GET", `${p(id)}/peaks/${encodeURIComponent(assetId)}`),

  jobs: () => request<Job[]>("GET", "/jobs"),
  cancelJob: (jobId: string) => request<Job>("POST", `/jobs/${encodeURIComponent(jobId)}/cancel`, {}),
  cancelJobs: (projectId?: string) =>
    request<{ cancelled: number }>("POST", "/jobs/cancel", projectId ? { project_id: projectId } : {}),

  chat: (id: string) => request<{ messages: ChatMessage[]; busy: boolean }>("GET", `${p(id)}/chat`),
  stopChat: (id: string) => request<{ ok: boolean }>("POST", `${p(id)}/chat/stop`, {}),
  clearChat: (id: string) => request<{ ok: boolean }>("DELETE", `${p(id)}/chat`),
};

/** URL of a project file (an asset's `file`, an export…). */
/** Frames in a clip's filmstrip (media.STRIP_FRAMES on the backend). */
export const STRIP_FRAMES = 12;

/** URL of a clip's filmstrip: STRIP_FRAMES frames side by side in one JPEG. */
export function stripUrl(projectId: string, assetId: string): string {
  return `/api${p(projectId)}/strip/${encodeURIComponent(assetId)}`;
}

export function fileUrl(projectId: string, path: string): string {
  return `/api${p(projectId)}/files/${path.split("/").map(encodeURIComponent).join("/")}`;
}

/** URL of a title overlay PNG. `version` busts the cache when the title changes. */
export function titleUrl(projectId: string, titleId: string, version: string): string {
  return `/api${p(projectId)}/titles/${encodeURIComponent(titleId)}.png?v=${encodeURIComponent(version)}`;
}

export type ChatStreamEvent =
  | { event: "start"; data: { message: ChatMessage } }
  | { event: "status"; data: { text: string } }
  | { event: "thinking"; data: { delta: string } }
  | { event: "text"; data: { delta?: string; replace?: string } }
  | {
      event: "tool";
      data: { id: string; name: string; args?: Record<string, unknown>; status: "running" | "ok" | "error"; summary?: string };
    }
  | { event: "done"; data: { message: ChatMessage } }
  | { event: "error"; data: { message: string } };

/** Send a chat message and read the turn as it streams. */
export async function streamChat(
  projectId: string,
  message: string,
  focus: ChatFocus | undefined,
  onEvent: (e: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`/api${p(projectId)}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ message, focus }),
    signal,
  });
  if (!res.ok || !res.body) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (data?.error) msg = String(data.error);
    } catch {
      /* not JSON */
    }
    throw new ApiError(msg, res.status);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (!data.length) continue;
      try {
        onEvent({ event, data: JSON.parse(data.join("\n")) } as ChatStreamEvent);
      } catch {
        /* ignore malformed frame */
      }
    }
  }
}
