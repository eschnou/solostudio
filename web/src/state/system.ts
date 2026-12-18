import { create } from "zustand";
import type { ProjectSummary, SystemInfo } from "@/api/types";
import { api } from "@/api/client";

interface SystemState {
  system: SystemInfo | null;
  connected: boolean;
  projects: ProjectSummary[] | null;
  setSystem: (system: SystemInfo) => void;
  setConnected: (connected: boolean) => void;
  loadProjects: () => Promise<void>;
}

export const useSystem = create<SystemState>((set) => ({
  system: null,
  connected: false,
  projects: null,
  setSystem: (system) => set({ system }),
  setConnected: (connected) => set({ connected }),
  loadProjects: async () => {
    try {
      set({ projects: await api.projects() });
    } catch {
      /* shown as "not connected" by the shell */
    }
  },
}));
