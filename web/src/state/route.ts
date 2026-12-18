import { useSyncExternalStore } from "react";

export type Stage = "story" | "sound" | "edit" | "deliver";
export const STAGES: { id: Stage; label: string; hint: string }[] = [
  { id: "story", label: "Story", hint: "Brief, look, cast and storyboard" },
  { id: "sound", label: "Sound", hint: "Soundtrack, beats and mix" },
  { id: "edit", label: "Edit", hint: "Preview, shots, takes and titles" },
  { id: "deliver", label: "Deliver", hint: "Render and export" },
];

export type Route = { name: "home" } | { name: "project"; id: string; stage: Stage };

function parse(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "p" && parts[1]) {
    const stage = STAGES.find((s) => s.id === parts[2])?.id ?? "story";
    return { name: "project", id: decodeURIComponent(parts[1]), stage };
  }
  return { name: "home" };
}

let current = parse(window.location.hash);
const listeners = new Set<() => void>();
window.addEventListener("hashchange", () => {
  current = parse(window.location.hash);
  listeners.forEach((l) => l());
});

export function useRoute(): Route {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => current,
  );
}

export function getRoute(): Route {
  return current;
}

export const navigate = {
  home: () => {
    window.location.hash = "#/";
  },
  project: (id: string, stage: Stage = "story") => {
    window.location.hash = `#/p/${encodeURIComponent(id)}/${stage}`;
  },
  stage: (stage: Stage) => {
    if (current.name === "project") navigate.project(current.id, stage);
  },
};
