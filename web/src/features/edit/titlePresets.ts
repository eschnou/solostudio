import type { OpArgs, ProjectView, TitleFont, TitleKind, TitlePosition } from "@/api/types";

export type TitlePreset = "opening" | "caption" | "lower_third" | "credits";

export const TITLE_PRESETS: { id: TitlePreset; label: string; hint: string }[] = [
  { id: "opening", label: "Opening title", hint: "The film's name, centred" },
  { id: "caption", label: "Caption", hint: "A line at the bottom, follows the shot" },
  { id: "lower_third", label: "Lower third", hint: "Name and place, lower left" },
  { id: "credits", label: "Credits", hint: "Who made it" },
];

/** The closing line of the end credits (the assistant writes the same one). */
export const CREDIT_LINE = "Made with SoloStudio on local AI";

export const KIND_LABEL: Record<TitleKind, string> = {
  title: "Title",
  subtitle: "Subtitle",
  lower_third: "Lower third",
  caption: "Caption",
  credits: "Credits",
};

export const POSITION_LABEL: Record<TitlePosition, string> = {
  center: "Centre",
  top: "Top",
  bottom: "Bottom",
  lower_left: "Lower left",
};

/** CSS faces matching the backend's title fonts (titles.py). */
export const FONT_FACE: Record<TitleFont, { label: string; family: string; weight: number }> = {
  sans: { label: "Sans", family: '"Avenir Next", "Helvetica Neue", sans-serif', weight: 600 },
  serif: { label: "Serif", family: 'Baskerville, "New York", Georgia, serif', weight: 600 },
  display: { label: "Display", family: 'Futura, "Avenir Next", sans-serif', weight: 700 },
  condensed: { label: "Condensed", family: '"Avenir Next Condensed", "Arial Narrow", sans-serif', weight: 600 },
  mono: { label: "Mono", family: "Menlo, ui-monospace, monospace", weight: 700 },
};

/** The shot playing at `t` (film time). */
export function shotAt(view: ProjectView, t: number) {
  const shots = view.timeline.shots;
  let found = shots[0];
  for (const s of shots) if (s.start_s <= t + 1e-6) found = s;
  return found ?? null;
}

/** Arguments of `add_title` for a preset placed at time `at`. */
export function presetArgs(preset: TitlePreset, view: ProjectView, at: number): OpArgs["add_title"] {
  const total = view.timeline.duration_s;
  const fit = (dur: number) => Math.max(0, Math.min(at, total - dur));
  const round = (v: number) => Math.round(v * 100) / 100;
  if (preset === "opening") {
    return { text: view.film.title || "Title", kind: "title", start_s: round(fit(3)), duration_s: 3 };
  }
  if (preset === "credits") {
    return {
      text: `${view.film.title || "Title"}\n${CREDIT_LINE}`,
      kind: "credits",
      start_s: round(fit(4)),
      duration_s: 4,
    };
  }
  const dur = preset === "caption" ? 3 : 4;
  const start = fit(dur);
  const shot = shotAt(view, start);
  const base =
    preset === "caption" ? { text: "Caption", kind: "caption" as const } : { text: "Name\nPlace", kind: "lower_third" as const };
  if (!shot) return { ...base, start_s: round(start), duration_s: dur };
  return { ...base, shot: shot.id, start_s: round(Math.max(0, start - shot.start_s)), duration_s: dur };
}
