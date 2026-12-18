// Mirrors src/solostudio/models.py. Change them together.

export type Aspect = "16:9" | "9:16" | "1:1" | "4:5" | "21:9";
export type Quality = "draft" | "final";
export type Transition = "cut" | "fade";
/** Where a shot's still sits in its clip. */
export type StillAt = "start" | "middle" | "end";
export type CastKind = "character" | "location" | "prop";
export type TitleKind = "title" | "subtitle" | "lower_third" | "caption" | "credits";
export type TitlePosition = "center" | "top" | "bottom" | "lower_left";
export type TitleFont = "sans" | "serif" | "display" | "condensed" | "mono";
export type AssetKind = "still" | "clip" | "music" | "ref" | "export";
export type JobKind = "still" | "clip" | "music" | "ref" | "export";
export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";
export type SlotState = "missing" | "ready" | "stale";

export interface Brief {
  idea: string;
  duration_s: number;
  aspect: Aspect;
  style: string;
  mood: string;
  notes: string;
}

export interface Look {
  style_prompt: string;
  negative_prompt: string;
  motion_style: string;
  palette: string[];
}

export interface CastMember {
  id: string;
  name: string;
  kind: CastKind;
  description: string;
  seed: number;
  ref: string | null;
}

export interface Shot {
  id: string;
  title: string;
  description: string;
  keyframe_prompt: string;
  motion_prompt: string;
  sound: string;
  duration_s: number;
  cast: string[];
  transition: Transition;
  still_at: StillAt;
  notes: string;
  seed: number;
  motion_seed: number;
  still: string | null;
  draft: string | null;
  final: string | null;
  /** Slot → input hash for which the selected take was kept on purpose. */
  kept: Record<string, string>;
}

export interface Storyboard {
  logline: string;
  shots: Shot[];
}

export interface Soundtrack {
  prompt: string;
  lyrics: string;
  bpm: number | null;
  seed: number;
  take: string | null;
  offset_s: number;
  beat_offset_s: number;
}

export interface Mix {
  music_gain: number;
  ambience_gain: number;
  fade_in_s: number;
  fade_out_s: number;
}

export interface Title {
  id: string;
  text: string;
  kind: TitleKind;
  shot: string | null;
  start_s: number;
  duration_s: number;
  position: TitlePosition;
  font: TitleFont;
  size: number;
  color: string;
  fade_s: number;
  uppercase: boolean;
  scrim: boolean;
}

export interface Render {
  fps: number;
  final_tier: "standard" | "high";
}

export interface Film {
  version: number;
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  brief: Brief;
  look: Look;
  cast: CastMember[];
  storyboard: Storyboard;
  soundtrack: Soundtrack;
  mix: Mix;
  titles: Title[];
  render: Render;
}

export interface Asset {
  id: string;
  kind: AssetKind;
  owner: string | null;
  quality: Quality | null;
  input_hash: string;
  file: string;
  params: Record<string, unknown>;
  meta: Record<string, unknown>;
  created_at: number;
  elapsed_s: number | null;
}

export interface Job {
  id: string;
  project_id: string;
  kind: JobKind;
  target: string | null;
  quality: Quality | null;
  label: string;
  status: JobStatus;
  progress: number;
  message: string;
  error: string | null;
  asset_id: string | null;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  eta_s: number | null;
  params: Record<string, unknown>;
}

export interface Slot {
  state: SlotState;
  asset_id: string | null;
  input_hash: string | null;
}

export interface ShotStatus {
  still: Slot;
  draft: Slot;
  final: Slot;
}

export interface TimelineShot {
  id: string;
  index: number;
  start_s: number;
  duration_s: number;
  frames: number;
}

export interface Timeline {
  duration_s: number;
  fps: number;
  width: number;
  height: number;
  shots: TimelineShot[];
  bpm: number | null;
  beats_per_bar: number;
  beat_offset_s: number;
}

export interface ProjectStatus {
  shots: Record<string, ShotStatus>;
  cast: Record<string, Slot>;
  music: Slot;
}

export interface ProjectView {
  film: Film;
  assets: Record<string, Asset>;
  status: ProjectStatus;
  timeline: Timeline;
  rev: number;
  can_undo: boolean;
  can_redo: boolean;
}

export interface ProjectSummary {
  id: string;
  title: string;
  updated_at: number;
  duration_s: number;
  shot_count: number;
  aspect: Aspect;
  poster: string | null;
}

export interface Health {
  ok: boolean;
  detail: string;
}

export interface SystemInfo {
  version: string;
  engine: "real" | "mock";
  home: string;
  /** `asleep`: stopped to leave its memory to the renders; it starts again on the next message. */
  llm: Health & { model?: string; base_url?: string; vision?: boolean; asleep?: boolean };
  image: Health;
  video: Health;
  music: Health;
}

export interface ChatTool {
  id: string;
  name: string;
  args: Record<string, unknown>;
  ok: boolean;
  summary: string;
  /** Only while streaming. */
  status?: "running" | "ok" | "error";
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  created_at: number;
  thinking?: string;
  tools?: ChatTool[];
  error?: string;
}

export interface ChatFocus {
  stage?: string;
  shot_id?: string | null;
}

export type GenerateKind = "stills" | "clips" | "music" | "refs";

export interface GenerateOptions {
  ids?: string[];
  quality?: Quality;
  force?: boolean;
}

export interface OpResponse {
  view: ProjectView;
  summary: string;
  data: Record<string, unknown>;
}

export interface NewProject {
  title?: string;
  idea?: string;
  duration_s?: number;
  aspect?: Aspect;
  style?: string;
  mood?: string;
}

export interface Peaks {
  duration_s: number;
  peaks: number[];
}

/** Arguments of the film ops (src/solostudio/ops.py). Only the ops the UI calls. */
export interface OpArgs {
  rename_film: { title: string };
  update_brief: Partial<Brief>;
  set_look: Partial<Pick<Look, "style_prompt" | "palette">>;
  upsert_cast: { id?: string; name?: string; kind?: CastKind; description?: string };
  remove_cast: { id: string };
  select_cast_ref: { id: string; asset_id: string | null; seed?: number };
  reroll_cast_ref: { id: string };
  set_logline: { logline: string };
  add_shot: Partial<
    Pick<Shot, "title" | "description" | "keyframe_prompt" | "motion_prompt" | "sound" | "duration_s" | "cast" | "transition" | "still_at">
  > & { after?: string | null };
  update_shot: { id: string } & Partial<
    Pick<
      Shot,
      "title" | "description" | "keyframe_prompt" | "motion_prompt" | "sound" | "duration_s" | "cast" | "transition" | "still_at" | "notes"
    >
  >;
  remove_shot: { id: string };
  move_shot: { id: string; after?: string | null };
  duplicate_shot: { id: string };
  set_durations: { durations: Record<string, number> };
  fit_to_music: { bpm: number; beats_per_bar?: number; unit?: "beat" | "bar" };
  /** `keep`: the slot's current input hash, to keep a take that was made from other inputs. */
  select_take: { id: string; slot: "still" | "draft" | "final"; asset_id: string | null; seed?: number; keep?: string };
  reroll: { id: string; slot: "still" | "clip" };
  set_soundtrack: { prompt?: string; lyrics?: string; bpm?: number };
  update_soundtrack: {
    take?: string;
    seed?: number;
    offset_s?: number;
    beat_offset_s?: number;
    clear_bpm?: boolean;
    clear_take?: boolean;
    reroll?: boolean;
  };
  set_mix: Partial<Mix>;
  add_title: { text: string } & Partial<Omit<Title, "id" | "text" | "fade_s">>;
  update_title: { id: string; detach?: boolean } & Partial<Omit<Title, "id">>;
  remove_title: { id: string };
  set_render: { final_tier?: "standard" | "high" };
}

export type OpName = keyof OpArgs;
