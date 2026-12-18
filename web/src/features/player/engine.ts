/// <reference types="vite/client" />
/**
 * The film's playback engine: one master clock, the picture, the sound.
 *
 * - The clock integrates `performance.now()` every animation frame. When the
 *   music is playing it is phase-locked to the <audio> element's currentTime, so
 *   the audio is the master and is never seeked to follow the picture.
 * - Picture: two <video> elements alternate (the next shot's clip is preloaded in
 *   the hidden one and swapped in on the cut), two <img> elements do the same for
 *   stills (with the export's slow push-in), a card stands in for shots with
 *   nothing rendered. Title PNGs from the backend are overlaid with their fades;
 *   a black layer does film fades and fade transitions.
 * - The engine owns its DOM (`screen`); a Monitor lends it a host element. With no
 *   monitor mounted the elements wait in a hidden parking div, so sound and clock
 *   keep running on every stage.
 * - Live time is published to subscribers every frame (needles, scrubbers) and
 *   committed to the `usePlayback` store at ~8 Hz and on seek / pause.
 */
import { fileUrl, titleUrl } from "@/api/client";
import type { Mix, ProjectView, Title } from "@/api/types";
import { shotMedia, slotAsset, type ShotMedia } from "@/lib/media";
import { bindSeek, type PreviewSource, usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";

const PUSH_IN = 0.06; // zoom gained over a still-only shot (export.py)
const TRANSITION_S = 0.4; // each half of a fade-through-black (export.py)
const AMBIENCE_DIP = 0.3; // clip sound level at the cut of a fade (export.py)
const DRIFT_S = 0.12; // re-sync a video only beyond this
const COMMIT_MS = 125;
const AUDIO_START_TIMEOUT_MS = 450;

export interface Segment {
  id: string;
  index: number;
  start: number;
  dur: number;
  title: string;
  description: string;
  fadeIn: number;
  fadeOut: number;
  media: ShotMedia;
}

/** What is on screen now, for labels. Changes rarely. */
export interface PlayerInfo {
  shotId: string | null;
  index: number;
  kind: ShotMedia["kind"];
  quality: ShotMedia["quality"];
  state: ShotMedia["state"];
  /** A clip is loading for the current shot (the still stands in). */
  loading: boolean;
}

interface VideoSlot {
  el: HTMLVideoElement;
  url: string | null;
  /** Has a decoded frame of the current url. */
  ready: boolean;
  pendingSeek: number | null;
}

interface ImgSlot {
  el: HTMLImageElement;
  url: string | null;
  ready: boolean;
}

interface TitleLayer {
  el: HTMLImageElement;
  version: string;
  loading: string | null;
}

export interface LiveOverrides {
  mix?: Partial<Mix>;
  offset_s?: number;
}

type TimeListener = (t: number) => void;

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

function hashString(s: string): string {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36);
}

function titleVersion(title: Title, w: number, h: number): string {
  const { id: _id, start_s: _s, duration_s: _d, shot: _shot, fade_s: _f, ...look } = title;
  return hashString(JSON.stringify(look) + `${w}x${h}`);
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  return node;
}

function quietPlay(media: HTMLMediaElement, onBlocked: () => void) {
  const p = media.play();
  if (p)
    p.catch((err: DOMException) => {
      if (err?.name === "NotAllowedError") onBlocked();
      // AbortError: a pause() or new src interrupted the play() — expected.
    });
}

class PlayerEngine {
  readonly screen: HTMLDivElement;
  private parking: HTMLDivElement;
  private card: HTMLDivElement;
  private cardNum: HTMLDivElement;
  private cardTitle: HTMLDivElement;
  private cardText: HTMLDivElement;
  private imgs: ImgSlot[];
  private vids: VideoSlot[];
  private titleBox: HTMLDivElement;
  private black: HTMLDivElement;
  private audio: HTMLAudioElement;
  private titles = new Map<string, TitleLayer>();

  private view: ProjectView | null = null;
  private projectId: string | null = null;
  private source: PreviewSource = "auto";
  private segs: Segment[] = [];
  private duration = 0;
  private musicUrl: string | null = null;
  private musicDur = 0;
  private overrides: LiveOverrides = {};

  private t = 0;
  private playing = false;
  private raf = 0;
  private lastPerf = 0;
  private lastCommit = 0;
  /** While starting: hold the clock until the music actually runs. */
  private waitAudioUntil = 0;
  private sticky: { id: string; media: ShotMedia } | null = null;
  private activeVideo = 0;
  private activeImg = 0;
  private listeners = new Set<TimeListener>();
  private infoListeners = new Set<() => void>();
  private info: PlayerInfo = { shotId: null, index: -1, kind: "none", quality: null, state: "missing", loading: false };
  private renderQueued = false;

  constructor() {
    this.screen = el("div", "monitor-screen");
    this.card = el("div", "monitor-card");
    this.cardNum = el("div", "monitor-card__num");
    this.cardTitle = el("div", "monitor-card__title");
    this.cardText = el("div", "monitor-card__text");
    this.card.append(this.cardNum, this.cardTitle, this.cardText);
    this.imgs = [0, 1].map(() => {
      const img = el("img", "monitor-layer monitor-still");
      img.alt = "";
      img.draggable = false;
      img.decoding = "async";
      const slot: ImgSlot = { el: img, url: null, ready: false };
      img.addEventListener("load", () => {
        slot.ready = true;
        this.requestRender();
      });
      img.addEventListener("error", () => {
        slot.ready = false;
      });
      return slot;
    });
    this.vids = [0, 1].map(() => {
      const v = el("video", "monitor-layer monitor-video");
      v.preload = "auto";
      v.playsInline = true;
      v.disableRemotePlayback = true;
      const slot: VideoSlot = { el: v, url: null, ready: false, pendingSeek: null };
      v.addEventListener("loadeddata", () => {
        slot.ready = true;
        this.requestRender();
      });
      v.addEventListener("seeked", () => {
        if (slot.pendingSeek != null) {
          const next = slot.pendingSeek;
          slot.pendingSeek = null;
          v.currentTime = next;
          return;
        }
        slot.ready = v.readyState >= 2;
        this.requestRender();
      });
      v.addEventListener("error", () => {
        slot.ready = false;
        this.requestRender();
      });
      return slot;
    });
    this.titleBox = el("div", "monitor-titles");
    this.black = el("div", "monitor-black");
    this.screen.append(this.card, ...this.imgs.map((s) => s.el), ...this.vids.map((s) => s.el), this.black, this.titleBox);

    this.audio = new Audio();
    this.audio.preload = "auto";
    this.audio.addEventListener("playing", () => this.requestRender());
    this.audio.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(this.audio.duration)) this.musicDur = this.audio.duration;
    });

    this.parking = el("div", "monitor-parking");
    this.parking.setAttribute("aria-hidden", "true");
    this.parking.style.cssText =
      "position:fixed;left:-10000px;top:0;width:320px;height:180px;overflow:hidden;pointer-events:none;";
    document.body.append(this.parking);
    this.parking.append(this.screen);

    bindSeek((t) => this.seek(t));
    const pb = usePlayback.getState();
    this.source = pb.source;
    this.setView(useProject.getState().view, useProject.getState().id);

    useProject.subscribe((s, prev) => {
      if (s.view !== prev.view || s.id !== prev.id) this.setView(s.view, s.id);
    });
    usePlayback.subscribe((s, prev) => {
      if (s.playing !== prev.playing) {
        if (s.playing) this.start();
        else this.stop();
      }
      if (s.source !== prev.source) {
        this.source = s.source;
        this.sticky = null;
        this.rebuild();
        this.requestRender();
      }
      if (s.muted !== prev.muted || s.soundBlocked !== prev.soundBlocked) {
        if (!s.soundBlocked && prev.soundBlocked && this.playing) {
          // The click that unmuted is a user gesture: try sound again.
          this.applyMuted();
          quietPlay(this.audio, () => undefined);
        }
        this.requestRender();
      }
    });
    if (pb.playing) this.start();
  }

  // ── public API ────────────────────────────────────────────────────

  /** The live playhead (seconds). Cheap; call it every frame. */
  time(): number {
    return this.t;
  }

  filmDuration(): number {
    return this.duration;
  }

  segments(): Segment[] {
    return this.segs;
  }

  /** Called every frame while playing and on every seek. */
  subscribe(fn: TimeListener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  getInfo = (): PlayerInfo => this.info;

  /** Snapshot of the media elements, for debugging and automated checks. */
  debug() {
    const name = (u: string | null) => (u ? u.split("/").pop() : null);
    return {
      t: Math.round(this.t * 1000) / 1000,
      playing: this.playing,
      shot: this.info.index,
      kind: this.info.kind,
      vids: this.vids.map((v) => ({
        src: name(v.url),
        ct: Math.round(v.el.currentTime * 1000) / 1000,
        paused: v.el.paused,
        ready: v.ready,
        shown: v.el.style.opacity === "1",
        vol: Math.round(v.el.volume * 100) / 100,
      })),
      imgs: this.imgs.map((i) => ({ src: name(i.url), shown: i.el.style.opacity === "1", tf: i.el.style.transform })),
      card: this.card.style.opacity === "1",
      black: this.black.style.opacity,
      music: {
        mt: Math.round((this.audio.currentTime - this.musicOffset()) * 1000) / 1000,
        paused: this.audio.paused,
        vol: Math.round(this.audio.volume * 100) / 100,
        muted: this.audio.muted,
      },
      titles: [...this.titles.entries()].map(([id, l]) => ({ id, o: l.el.style.opacity })),
    };
  }

  subscribeInfo = (fn: () => void): (() => void) => {
    this.infoListeners.add(fn);
    return () => this.infoListeners.delete(fn);
  };

  /** A Monitor lends its frame element. */
  attach(host: HTMLElement) {
    host.append(this.screen);
    this.resumeMedia();
    this.requestRender();
  }

  detach(host: HTMLElement) {
    if (this.screen.parentElement === host) {
      this.parking.append(this.screen);
      this.resumeMedia();
    }
  }

  seek(time: number) {
    const t = clamp(time, 0, this.duration);
    this.t = t;
    this.sticky = null;
    if (this.playing) {
      this.syncMusic(true);
      this.waitAudioUntil = this.musicShouldPlay() ? performance.now() + AUDIO_START_TIMEOUT_MS : 0;
    }
    this.render();
    this.emit();
    usePlayback.getState().setTime(t);
  }

  /** Live, uncommitted values (slider drags) the preview should use. Pass `undefined` values to clear. */
  preview(over: LiveOverrides) {
    const mix = { ...this.overrides.mix, ...over.mix };
    for (const k of Object.keys(mix) as (keyof Mix)[]) if (mix[k] === undefined) delete mix[k];
    this.overrides = {
      mix,
      offset_s: "offset_s" in over ? over.offset_s : this.overrides.offset_s,
    };
    if ("offset_s" in over) this.syncMusic(true);
    this.requestRender();
  }

  // ── state ─────────────────────────────────────────────────────────

  private setView(view: ProjectView | null, projectId: string | null) {
    const switched = projectId !== this.projectId || (view && view.film.id !== projectId);
    if (switched) {
      this.projectId = projectId;
      this.reset();
    }
    this.view = view && view.film.id === projectId ? view : null;
    this.rebuild();
    if (this.t > this.duration) this.t = this.duration;
    this.requestRender();
  }

  private reset() {
    if (usePlayback.getState().playing) usePlayback.getState().pause();
    this.stop();
    this.t = 0;
    this.sticky = null;
    this.overrides = {};
    for (const v of this.vids) this.unload(v);
    for (const i of this.imgs) {
      i.url = null;
      i.ready = false;
      i.el.removeAttribute("src");
    }
    this.audio.pause();
    this.audio.removeAttribute("src");
    this.audio.load();
    this.musicUrl = null;
    this.musicDur = 0;
    this.titles.forEach((l) => l.el.remove());
    this.titles.clear();
    usePlayback.getState().setTime(0);
    usePlayback.getState().setSoundBlocked(false);
    this.emit();
  }

  private unload(v: VideoSlot) {
    v.el.pause();
    v.el.removeAttribute("src");
    v.el.load();
    v.url = null;
    v.ready = false;
    v.pendingSeek = null;
  }

  private rebuild() {
    const view = this.view;
    if (!view) {
      this.segs = [];
      this.duration = 0;
      return;
    }
    const shots = new Map(view.film.storyboard.shots.map((s) => [s.id, s]));
    const tl = view.timeline.shots;
    this.segs = tl.map((ts, i) => {
      const shot = shots.get(ts.id);
      const half = Math.min(TRANSITION_S, ts.duration_s / 2);
      const next = tl[i + 1] ? shots.get(tl[i + 1].id) : null;
      return {
        id: ts.id,
        index: i,
        start: ts.start_s,
        dur: ts.duration_s,
        title: shot?.title ?? "",
        description: shot?.description ?? "",
        fadeIn: shot?.transition === "fade" ? half : 0,
        fadeOut: next?.transition === "fade" ? half : 0,
        media: shotMedia(view, ts.id, this.source),
      };
    });
    this.duration = view.timeline.duration_s;

    // Music: the selected take (ready or stale).
    const music = slotAsset(view, view.status.music);
    const url = music ? fileUrl(view.film.id, music.file) : null;
    if (url !== this.musicUrl) {
      this.musicUrl = url;
      const metaDur = typeof music?.meta?.duration_s === "number" ? (music.meta.duration_s as number) : 0;
      this.musicDur = metaDur;
      if (url) {
        this.audio.src = url;
        this.audio.load();
      } else {
        this.audio.pause();
        this.audio.removeAttribute("src");
        this.audio.load();
      }
      if (this.playing) this.syncMusic(true);
    }
    this.syncTitles();
  }

  private mix(): Mix {
    const base = this.view?.film.mix ?? { music_gain: 0.9, ambience_gain: 0.5, fade_in_s: 0, fade_out_s: 0 };
    return { ...base, ...this.overrides.mix } as Mix;
  }

  private musicOffset(): number {
    return this.overrides.offset_s ?? this.view?.film.soundtrack.offset_s ?? 0;
  }

  private segAt(t: number): Segment | null {
    const segs = this.segs;
    if (!segs.length) return null;
    let lo = 0;
    let hi = segs.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (segs[mid].start <= t + 1e-6) lo = mid;
      else hi = mid - 1;
    }
    return segs[lo];
  }

  // ── transport ─────────────────────────────────────────────────────

  private start() {
    if (this.playing) return;
    if (!this.view || this.duration <= 0) {
      queueMicrotask(() => usePlayback.getState().pause());
      return;
    }
    if (this.t >= this.duration - 1e-3) this.t = 0;
    this.playing = true;
    this.sticky = null;
    this.lastPerf = performance.now();
    this.lastCommit = this.lastPerf;
    this.applyMuted();
    this.syncMusic(true);
    this.waitAudioUntil = this.musicShouldPlay() ? this.lastPerf + AUDIO_START_TIMEOUT_MS : 0;
    // Start the current clip inside the gesture too.
    this.render();
    cancelAnimationFrame(this.raf);
    this.raf = requestAnimationFrame(this.frame);
  }

  private stop() {
    if (!this.playing) return;
    this.playing = false;
    cancelAnimationFrame(this.raf);
    this.audio.pause();
    for (const v of this.vids) v.el.pause();
    this.sticky = null;
    this.render();
    this.emit();
    usePlayback.getState().setTime(this.t);
  }

  private onBlocked = () => {
    // Autoplay policy refused sound: carry on muted and offer to unmute.
    if (usePlayback.getState().soundBlocked) return;
    usePlayback.getState().setSoundBlocked(true);
    this.applyMuted();
    if (this.playing) {
      if (this.musicShouldPlay()) quietPlay(this.audio, () => undefined);
      this.requestRender();
    }
  };

  private applyMuted() {
    const pb = usePlayback.getState();
    const muted = pb.muted || pb.soundBlocked;
    this.audio.muted = muted;
    for (const v of this.vids) v.el.muted = muted;
  }

  private resumeMedia() {
    // Moving media elements in the DOM may pause them; the next render re-plays.
    if (this.playing) this.requestRender();
  }

  private musicTime(t = this.t): number {
    return t + this.musicOffset();
  }

  private musicShouldPlay(t = this.t): boolean {
    if (!this.musicUrl) return false;
    const mt = this.musicTime(t);
    const dur = this.musicDur || this.audio.duration || 0;
    return mt >= 0 && (dur <= 0 || mt < dur - 0.02);
  }

  /** Bring the music element in line with the film clock (only when needed). */
  private syncMusic(force: boolean) {
    const a = this.audio;
    if (!this.musicUrl) return;
    const mt = this.musicTime();
    if (!this.playing || !this.musicShouldPlay()) {
      if (!a.paused) a.pause();
      if (force && mt >= 0 && Math.abs(a.currentTime - mt) > 0.01) {
        try {
          a.currentTime = Math.max(0, mt);
        } catch {
          /* not loaded yet */
        }
      }
      return;
    }
    if (force || Math.abs(a.currentTime - mt) > 0.25) {
      try {
        a.currentTime = mt;
      } catch {
        /* not loaded yet: currentTime applies once it is */
      }
    }
    if (a.paused) quietPlay(a, this.onBlocked);
  }

  private frame = (now: number) => {
    if (!this.playing) return;
    const dt = Math.max(0, (now - this.lastPerf) / 1000);
    this.lastPerf = now;
    const a = this.audio;
    const musicOn = this.musicShouldPlay();

    if (this.waitAudioUntil) {
      // Hold the picture until the music really starts so they begin together.
      const running = !a.paused && a.readyState >= 3 && !a.seeking;
      if (running || now > this.waitAudioUntil || !musicOn) {
        this.waitAudioUntil = 0;
        if (running) this.t = a.currentTime - this.musicOffset();
      }
    } else {
      this.t += dt;
      if (musicOn && !a.paused && !a.seeking && a.readyState >= 3) {
        // Phase-lock to the audio: it is the master and never gets seeked here.
        const err = a.currentTime - this.musicOffset() - this.t;
        if (Math.abs(err) > 0.3) this.t += err;
        else this.t += err * 0.12;
      } else if (musicOn && a.paused && this.musicUrl) {
        // Music begins later in the film (negative offset) or ended a loop.
        this.syncMusic(true);
      } else if (!musicOn && !a.paused) {
        a.pause();
      }
    }

    if (this.t >= this.duration) {
      if (usePlayback.getState().loop && this.duration > 0) {
        this.t = 0;
        this.sticky = null;
        this.syncMusic(true);
        this.waitAudioUntil = this.musicShouldPlay() ? now + AUDIO_START_TIMEOUT_MS : 0;
      } else {
        this.t = this.duration;
        this.render();
        this.emit();
        usePlayback.getState().pause();
        return;
      }
    }

    this.render();
    this.emit();
    if (now - this.lastCommit >= COMMIT_MS) {
      this.lastCommit = now;
      usePlayback.getState().setTime(this.t);
    }
    this.raf = requestAnimationFrame(this.frame);
  };

  private emit() {
    const t = this.t;
    this.listeners.forEach((fn) => fn(t));
  }

  private requestRender() {
    if (this.playing || this.renderQueued) return; // the frame loop renders anyway
    this.renderQueued = true;
    requestAnimationFrame(() => {
      this.renderQueued = false;
      if (this.playing) return;
      this.render();
      this.emit();
    });
  }

  // ── picture & sound ───────────────────────────────────────────────

  private render() {
    const t = this.t;
    const seg = this.segAt(t);
    const pb = usePlayback.getState();
    const mix = this.mix();

    // Film fades (picture and sound) and fade transitions.
    let film = 1;
    if (mix.fade_in_s > 0) film = Math.min(film, t / mix.fade_in_s);
    if (mix.fade_out_s > 0) film = Math.min(film, (this.duration - t) / Math.min(mix.fade_out_s, this.duration || 1));
    film = clamp(film, 0, 1);
    let trans = 1;
    let dip = 1;
    if (seg) {
      const lt = t - seg.start;
      if (seg.fadeIn > 0 && lt < seg.fadeIn) trans = Math.min(trans, lt / seg.fadeIn);
      if (seg.fadeOut > 0 && seg.dur - lt < seg.fadeOut) trans = Math.min(trans, (seg.dur - lt) / seg.fadeOut);
      trans = clamp(trans, 0, 1);
      dip = AMBIENCE_DIP + (1 - AMBIENCE_DIP) * trans;
    }
    this.black.style.opacity = String(1 - film * trans);

    // Music level.
    const muted = pb.muted || pb.soundBlocked;
    this.audio.volume = clamp(mix.music_gain, 0, 1) * film;
    if (this.audio.muted !== muted) this.audio.muted = muted;

    this.renderPicture(seg, t, clamp(mix.ambience_gain, 0, 1) * film * dip, muted);
    this.renderTitles(t);
  }

  private mediaFor(seg: Segment): ShotMedia {
    if (this.playing) {
      // Material that changes under the shot being played waits for the next cut.
      if (this.sticky?.id === seg.id) return this.sticky.media;
      this.sticky = { id: seg.id, media: seg.media };
    }
    return seg.media;
  }

  private renderPicture(seg: Segment | null, t: number, ambience: number, muted: boolean) {
    let show: "card" | "img" | "video" = "card";
    let loading = false;
    let media: ShotMedia | null = null;

    if (seg) {
      media = this.mediaFor(seg);
      const lt = clamp(t - seg.start, 0, seg.dur);

      if (media.kind === "clip" && media.url) {
        const slot = this.videoFor(media.url);
        const v = slot.el;
        if (slot.ready) show = "video";
        v.volume = ambience;
        if (v.muted !== muted) v.muted = muted;
        const clipDur = Number.isFinite(v.duration) ? v.duration : seg.dur;
        const holdAt = Math.max(0, clipDur - 0.04);
        if (this.playing && !this.waitAudioUntil) {
          if (lt < holdAt) {
            if (!v.seeking && slot.ready && Math.abs(v.currentTime - lt) > DRIFT_S) this.seekVideo(slot, lt);
            if (v.paused) quietPlay(v, this.onBlocked);
          } else {
            // A clip shorter than its slot (stale after a retime) holds its last frame.
            if (!v.paused) v.pause();
          }
        } else {
          if (!v.paused) v.pause();
          this.seekVideo(slot, Math.min(lt, holdAt));
        }
        if (!slot.ready) {
          loading = true;
          if (media.posterUrl) {
            const img = this.imgFor(media.posterUrl);
            if (img.ready) show = "img";
            img.el.style.transform = "";
          }
        }
      } else if (media.kind === "still" && media.url) {
        const img = this.imgFor(media.url);
        if (img.ready) show = "img";
        const z = 1 + PUSH_IN * (seg.dur > 0 ? lt / seg.dur : 0);
        img.el.style.transform = `scale(${z.toFixed(5)})`;
      }

      if (show === "card") {
        this.cardNum.textContent = `Shot ${seg.index + 1}`;
        this.cardTitle.textContent = seg.title || "Untitled shot";
        this.cardText.textContent = seg.description;
      }

      // Pause any clip that is not the current one; preload what comes next.
      const current = media.kind === "clip" ? media.url : null;
      for (const s of this.vids) if (s.url !== current && !s.el.paused) s.el.pause();
      this.preloadAfter(seg, current, media);
    } else {
      for (const s of this.vids) if (!s.el.paused) s.el.pause();
    }

    // Visibility: exactly one picture layer on top.
    const curVideoUrl = media?.kind === "clip" ? media.url : null;
    const curImgUrl = media?.kind === "still" ? media.url : media?.kind === "clip" ? media.posterUrl : null;
    for (const s of this.vids) s.el.style.opacity = show === "video" && s.url === curVideoUrl ? "1" : "0";
    for (const s of this.imgs) s.el.style.opacity = show === "img" && s.url === curImgUrl ? "1" : "0";
    this.card.style.opacity = show === "card" ? "1" : "0";
    this.screen.dataset.stale = media && media.state === "stale" ? "true" : "false";

    this.setInfo({
      shotId: seg?.id ?? null,
      index: seg?.index ?? -1,
      kind: media?.kind ?? "none",
      quality: media?.quality ?? null,
      state: media?.state ?? "missing",
      loading,
    });
  }

  private videoFor(url: string): VideoSlot {
    const a = this.vids[this.activeVideo];
    const b = this.vids[1 - this.activeVideo];
    if (a.url === url) return a;
    if (b.url === url) {
      this.activeVideo = 1 - this.activeVideo;
      return b;
    }
    // Neither holds it (a seek, or new material): load into the idle one.
    this.load(b, url);
    this.activeVideo = 1 - this.activeVideo;
    return b;
  }

  private load(slot: VideoSlot, url: string) {
    slot.url = url;
    slot.ready = false;
    slot.pendingSeek = null;
    slot.el.pause();
    slot.el.src = url;
    slot.el.load();
  }

  private seekVideo(slot: VideoSlot, time: number) {
    const v = slot.el;
    if (v.readyState < 1) {
      // Before metadata, currentTime sets the start position.
      v.currentTime = time;
      return;
    }
    if (Math.abs(v.currentTime - time) < 1 / 60) return;
    if (v.seeking) {
      slot.pendingSeek = time;
      return;
    }
    v.currentTime = time;
  }

  private imgFor(url: string): ImgSlot {
    const a = this.imgs[this.activeImg];
    const b = this.imgs[1 - this.activeImg];
    if (a.url === url) return a;
    if (b.url === url) {
      this.activeImg = 1 - this.activeImg;
      return b;
    }
    this.loadImg(b, url);
    this.activeImg = 1 - this.activeImg;
    return b;
  }

  private loadImg(slot: ImgSlot, url: string) {
    slot.url = url;
    slot.ready = false;
    slot.el.src = url;
    if (slot.el.complete && slot.el.naturalWidth > 0) slot.ready = true;
  }

  private preloadAfter(seg: Segment, currentClip: string | null, media: ShotMedia) {
    let next = this.segs[seg.index + 1];
    if (!next && usePlayback.getState().loop && this.segs.length > 1) next = this.segs[0];
    if (!next) return;
    const nm = next.media;
    if (nm.kind === "clip" && nm.url) {
      const idle = this.vids[1 - this.activeVideo];
      const active = this.vids[this.activeVideo];
      if (active.url !== nm.url && idle.url !== nm.url && idle.url !== currentClip) {
        this.load(idle, nm.url);
      }
      if (idle.url === nm.url && idle.ready && !idle.el.seeking && idle.el.currentTime > 0.01 && idle.el.paused) {
        idle.el.currentTime = 0;
      }
    }
    // The still for the next shot (or its poster), in the image slot not on screen.
    const nextImg = nm.kind === "still" ? nm.url : nm.posterUrl;
    const curImg = media.kind === "still" ? media.url : media.posterUrl;
    if (nextImg && nextImg !== curImg && !this.imgs.some((s) => s.url === nextImg)) {
      const holder = curImg ? this.imgs.findIndex((s) => s.url === curImg) : -1;
      this.loadImg(this.imgs[holder >= 0 ? 1 - holder : 1 - this.activeImg], nextImg);
    }
  }

  private setInfo(next: PlayerInfo) {
    const cur = this.info;
    if (
      cur.shotId === next.shotId &&
      cur.index === next.index &&
      cur.kind === next.kind &&
      cur.quality === next.quality &&
      cur.state === next.state &&
      cur.loading === next.loading
    )
      return;
    this.info = next;
    this.infoListeners.forEach((fn) => fn());
  }

  // ── titles ────────────────────────────────────────────────────────

  private syncTitles() {
    const view = this.view;
    const pid = this.projectId;
    const keep = new Set<string>();
    if (view && pid) {
      const { width, height } = view.timeline;
      for (const title of view.film.titles) {
        keep.add(title.id);
        const version = titleVersion(title, width, height);
        let layer = this.titles.get(title.id);
        if (!layer) {
          const img = el("img", "monitor-title");
          img.alt = "";
          img.draggable = false;
          img.style.opacity = "0";
          layer = { el: img, version: "", loading: null };
          this.titles.set(title.id, layer);
          this.titleBox.append(img);
        }
        if (layer.version !== version && layer.loading !== version) {
          // Load off-screen, then swap: the previous image stays until the new one is decoded.
          const target = layer;
          const url = titleUrl(pid, title.id, version);
          target.loading = version;
          const next = new Image();
          next.className = "monitor-title";
          next.alt = "";
          next.draggable = false;
          next.src = url;
          next
            .decode()
            .then(() => {
              if (target.loading !== version || this.titles.get(title.id) !== target) return;
              next.style.opacity = target.el.style.opacity;
              target.el.replaceWith(next);
              target.el = next;
              target.version = version;
              target.loading = null;
              this.requestRender();
            })
            .catch(() => {
              if (target.loading === version) target.loading = null;
            });
        }
      }
    }
    for (const [id, layer] of this.titles) {
      if (!keep.has(id)) {
        layer.el.remove();
        this.titles.delete(id);
      }
    }
  }

  private renderTitles(t: number) {
    const view = this.view;
    if (!view) return;
    const starts = new Map(view.timeline.shots.map((s) => [s.id, s.start_s]));
    for (const title of view.film.titles) {
      const layer = this.titles.get(title.id);
      if (!layer) continue;
      const start = titleStart(title, starts);
      const end = Math.min(start + title.duration_s, this.duration);
      let o = 0;
      if (t >= start && t < end) {
        const f = Math.min(title.fade_s, (end - start) / 2);
        o = f > 0 ? Math.min(1, (t - start) / f, (end - t) / f) : 1;
      }
      layer.el.style.opacity = o > 0.001 ? o.toFixed(3) : "0";
    }
  }
}

/** Absolute start of a title (titles may be anchored to a shot). */
export function titleStart(title: Title, shotStarts: Map<string, number>): number {
  if (title.shot) {
    const s = shotStarts.get(title.shot);
    if (s != null) return s + title.start_s;
  }
  return title.start_s;
}

let instance: PlayerEngine | null = null;

/** The singleton engine, created on first use. */
export function getPlayer(): PlayerEngine {
  if (!instance) {
    instance = new PlayerEngine();
    if (import.meta.env.DEV) (window as unknown as { __player: PlayerEngine }).__player = instance;
  }
  return instance;
}

export type { PlayerEngine };
