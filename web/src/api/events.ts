import type { Job, ProjectView, SystemInfo } from "./types";

export interface ServerEvents {
  hello: { system: SystemInfo; jobs: Job[] };
  job: { job: Job };
  project: { project_id: string; view: ProjectView };
  projects: Record<string, never>;
  system: { system: SystemInfo };
}

type Handlers = { [K in keyof ServerEvents]?: (data: ServerEvents[K]) => void } & {
  onConnection?: (connected: boolean) => void;
};

/** One long-lived SSE connection to the backend. EventSource reconnects by itself. */
export function connectEvents(handlers: Handlers): () => void {
  const source = new EventSource("/api/events");
  const names: (keyof ServerEvents)[] = ["hello", "job", "project", "projects", "system"];
  for (const name of names) {
    source.addEventListener(name, (e) => {
      try {
        (handlers[name] as ((d: unknown) => void) | undefined)?.(JSON.parse((e as MessageEvent).data));
      } catch (err) {
        console.error(`bad ${name} event`, err);
      }
    });
  }
  source.onopen = () => handlers.onConnection?.(true);
  source.onerror = () => handlers.onConnection?.(false);
  return () => source.close();
}
