import { useEffect } from "react";
import { connectEvents } from "@/api/events";
import { Studio } from "@/app/Studio";
import { Home } from "@/features/home/Home";
import { useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { useRoute } from "@/state/route";
import { useSystem } from "@/state/system";
import { Toaster } from "@/ui";

/** Keeps the stores in sync with the backend's event stream. */
function useServerEvents() {
  useEffect(() => {
    let wasConnected = false;
    return connectEvents({
      hello: ({ system, jobs }) => {
        useSystem.getState().setSystem(system);
        useJobs.getState().setAll(jobs);
        void useSystem.getState().loadProjects();
        // After a reconnect we may have missed project events.
        if (wasConnected) void useProject.getState().refresh();
        wasConnected = true;
      },
      job: ({ job }) => useJobs.getState().upsert(job),
      project: ({ project_id, view }) => useProject.getState().setView(project_id, view),
      projects: () => void useSystem.getState().loadProjects(),
      system: ({ system }) => useSystem.getState().setSystem(system),
      onConnection: (connected) => useSystem.getState().setConnected(connected),
    });
  }, []);
}

export function App() {
  useServerEvents();
  const route = useRoute();
  return (
    <>
      {route.name === "home" ? <Home /> : <Studio projectId={route.id} stage={route.stage} />}
      <Toaster />
    </>
  );
}
