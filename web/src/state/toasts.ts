import { create } from "zustand";

export interface Toast {
  id: number;
  kind: "info" | "error" | "ok";
  text: string;
}

interface ToastState {
  toasts: Toast[];
  push: (kind: Toast["kind"], text: string) => void;
  dismiss: (id: number) => void;
}

let nextId = 1;

export const useToasts = create<ToastState>((set, get) => ({
  toasts: [],
  push: (kind, text) => {
    const id = nextId++;
    set({ toasts: [...get().toasts.slice(-3), { id, kind, text }] });
    setTimeout(() => get().dismiss(id), kind === "error" ? 7000 : 3500);
  },
  dismiss: (id) => set({ toasts: get().toasts.filter((t) => t.id !== id) }),
}));

export const toast = {
  info: (text: string) => useToasts.getState().push("info", text),
  ok: (text: string) => useToasts.getState().push("ok", text),
  error: (err: unknown) =>
    useToasts.getState().push("error", err instanceof Error ? err.message : String(err)),
};
