import clsx from "clsx";
import { ChevronDown, ChevronLeft, ChevronRight, Copy, Maximize2, MoreHorizontal, Sparkles, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, fileUrl } from "@/api/client";
import type { OpArgs, Shot, StillAt } from "@/api/types";
import { aspectRatio, seconds } from "@/lib/format";
import { num, slotAsset, str } from "@/lib/media";
import { useChat } from "@/state/chat";
import { useSlotJob } from "@/state/jobs";
import { selectShots, takesOf, useProject } from "@/state/project";
import { getRoute } from "@/state/route";
import { useSystem } from "@/state/system";
import { toast } from "@/state/toasts";
import { useUi } from "@/state/ui";
import { Button, DraftInput, DraftTextArea, EmptyState, IconButton, Menu, Segmented, Slider } from "@/ui";
import { ClipRow } from "./ClipRow";
import { Lightbox, type LightboxItem } from "./Lightbox";
import { ShotThumb } from "./ShotThumb";
import { SlotBadge, framesFor, slotAction } from "./slot";
import { Takes } from "./Takes";
import "./inspector.css";

const ASKS = ["Punch up the still prompt", "Make it shorter", "Give me an alternative"];

const isTyping = (el: EventTarget | null) => {
  const t = el as HTMLElement | null;
  return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
};

function Section({ title, aside, children, className }: { title?: string; aside?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={clsx("insp-section", className)}>
      {(title || aside) && (
        <div className="insp-section__head">
          {title && <span className="eyebrow">{title}</span>}
          {aside}
        </div>
      )}
      {children}
    </section>
  );
}

/** Where the still sits in the clip, and what the motion prompt has to tell in each case. */
const STILL_AT: { value: StillAt; label: string; title: string; hint: string; placeholder: string }[] = [
  {
    value: "start",
    label: "First frame",
    title: "The clip starts on the still and the action leads away from it",
    hint: "what happens next, beat by beat (the camera is locked)",
    placeholder: "She crosses to the window, wipes the glass with her sleeve, then leans in to look out. The curtain lifts in the draught.",
  },
  {
    value: "middle",
    label: "Midpoint",
    title: "The clip passes through the still halfway: for something that crosses the frame",
    hint: "what leads up to the still, then what follows it (the camera is locked)",
    placeholder: "The street is empty. A cyclist rides in from the left, passes the fountain at the centre of the frame, and rides out to the right.",
  },
  {
    value: "end",
    label: "Last frame",
    title: "The clip ends on the still: for entrances, arrivals and reveals",
    hint: "what is on screen first, then how it gets to the still (the camera is locked)",
    placeholder: "The bridge is empty, mist drifting over the planks. The three run in from the far end, slow as they reach the middle, and stop side by side.",
  },
];

function StillBlock({ shot, index }: { shot: Shot; index: number }) {
  const view = useProject((s) => s.view);
  const projectId = useProject((s) => s.id);
  const generate = useProject((s) => s.generate);
  const op = useProject((s) => s.op);
  const deleteAsset = useProject((s) => s.deleteAsset);
  const job = useSlotJob(projectId, "still", shot.id);
  const [pending, setPending] = useState(false);
  const [details, setDetails] = useState(false);
  const [enlarged, setEnlarged] = useState(false);
  if (!view) return null;
  const slot = view.status.shots[shot.id]?.still;
  const state = slot?.state ?? "missing";
  const asset = slotAsset(view, slot);
  const takes = takesOf(view, "still", shot.id);
  // Oldest first, like the takes strip, so "Take 2" is the same picture in both.
  const pictures: LightboxItem[] = (takes.length ? [...takes].sort((a, b) => a.created_at - b.created_at) : asset ? [asset] : []).map((t, i) => ({
    id: t.id,
    url: fileUrl(view.film.id, t.file),
    label: `Take ${i + 1}`,
    detail: [num(t.params, "width") && `${num(t.params, "width")}×${num(t.params, "height")}`, num(t.params, "seed") != null && `seed ${num(t.params, "seed")}`]
      .filter(Boolean)
      .join(" · "),
  }));
  const selectTake = (assetId: string) => {
    const t = takes.find((x) => x.id === assetId);
    if (t) void op("select_take", { id: shot.id, slot: "still", asset_id: t.id, seed: num(t.params, "seed") ?? undefined }).catch(() => {});
  };

  const render = async () => {
    setPending(true);
    try {
      await generate("stills", { ids: [shot.id], force: state === "ready" });
    } catch {
      /* toasted */
    } finally {
      setPending(false);
    }
  };

  return (
    <Section
      title="Still"
      aside={
        <div className="row insp-still__actions">
          <SlotBadge state={state} job={job} />
          {job ? (
            <Button size="sm" variant="ghost" onClick={() => void api.cancelJob(job.id).catch(toast.error)}>
              Cancel
            </Button>
          ) : (
            <Button size="sm" variant={state === "ready" ? "ghost" : "secondary"} loading={pending} onClick={() => void render()}>
              {slotAction(state)}
            </Button>
          )}
        </div>
      }
    >
      <div className="insp-still__frame" style={{ width: `min(100%, calc(46vh * ${aspectRatio(view.film.brief.aspect)}))` }}>
        <ShotThumb shotId={shot.id} index={index} pips={false} className="insp-still__pic" />
        {asset && !job && (
          <button type="button" className="insp-still__zoom" aria-label="Enlarge the still" title="Enlarge" onClick={() => setEnlarged(true)}>
            <span className="insp-still__zoom-hint">
              <Maximize2 />
            </span>
          </button>
        )}
      </div>
      {enlarged && (
        <Lightbox
          title={`Shot ${index + 1}${shot.title ? ` “${shot.title}”` : ""}`}
          items={pictures}
          startId={asset?.id ?? null}
          selectedId={slot?.asset_id ?? null}
          onUse={selectTake}
          onClose={() => setEnlarged(false)}
        />
      )}
      {takes.length > 1 && (
        <Takes
          takes={takes}
          selectedId={slot?.asset_id ?? null}
          onSelect={(t) => void op("select_take", { id: shot.id, slot: "still", asset_id: t.id, seed: num(t.params, "seed") ?? undefined }).catch(() => {})}
          onDelete={(t) => void deleteAsset(t.id).catch(() => {})}
        />
      )}
      {asset && (
        <div className="insp-details">
          <button type="button" className="insp-details__toggle" aria-expanded={details} onClick={() => setDetails(!details)}>
            <ChevronDown className={clsx("insp-details__chev", details && "insp-details__chev--open")} />
            Details
            <span className="faint mono insp-details__sum">
              {[num(asset.params, "width") && `${num(asset.params, "width")}×${num(asset.params, "height")}`, asset.elapsed_s != null && seconds(asset.elapsed_s)]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </button>
          {details && (
            <dl className="insp-details__body">
              <dt>Prompt sent</dt>
              <dd className="selectable">{str(asset.params, "prompt") ?? "—"}</dd>
              <dt>Seed</dt>
              <dd className="mono selectable">{num(asset.params, "seed") ?? "—"}</dd>
              <dt>Render time</dt>
              <dd className="mono">{asset.elapsed_s != null ? seconds(asset.elapsed_s) : "—"}</dd>
              {str(asset.params, "model") && (
                <>
                  <dt>Model</dt>
                  <dd className="mono">{str(asset.params, "model")}</dd>
                </>
              )}
            </dl>
          )}
        </div>
      )}
    </Section>
  );
}

function LengthField({ shot }: { shot: Shot }) {
  const op = useProject((s) => s.op);
  const fps = useProject((s) => s.view?.timeline.fps ?? 24);
  const [live, setLive] = useState<number | null>(null);
  const shown = live ?? shot.duration_s;
  return (
    <div className="insp-length">
      <Slider
        value={shot.duration_s}
        min={1}
        max={10}
        step={0.1}
        format={(v) => `${v.toFixed(1)}s`}
        onChange={setLive}
        onCommit={(v) => {
          setLive(null);
          if (Math.abs(v - shot.duration_s) > 1e-6) void op("update_shot", { id: shot.id, duration_s: Math.round(v * 10) / 10 }).catch(() => {});
        }}
      />
      <div className="insp-length__frames mono faint">
        {framesFor(shown, fps)} frames at {fps} fps
      </div>
    </div>
  );
}

/** Everything about one shot. Fills its container's height and scrolls internally. */
export function ShotInspector({ shotId, onClose }: { shotId: string; onClose?: () => void }) {
  const shots = useProject(selectShots);
  const cast = useProject((s) => s.view?.film.cast);
  const op = useProject((s) => s.op);
  const selectShot = useUi((s) => s.selectShot);
  const chatLive = useChat((s) => !!s.live);
  const llmOk = useSystem((s) => s.system?.llm.ok ?? false);
  const index = shots.findIndex((s) => s.id === shotId);
  const shot = index >= 0 ? shots[index] : null;

  useEffect(() => {
    if (!onClose) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || isTyping(e.target)) return;
      if (document.querySelector(".menu, .modal__backdrop")) return;
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  if (!shot) {
    return (
      <div className="insp">
        <EmptyState title="This shot is gone">It was removed from the storyboard.</EmptyState>
      </div>
    );
  }

  const update = (patch: Omit<OpArgs["update_shot"], "id">) => void op("update_shot", { id: shot.id, ...patch }).catch(() => {});
  const go = (d: number) => {
    const next = shots[index + d];
    if (next) selectShot(next.id);
  };
  const ask = (text: string) => {
    if (!useUi.getState().chatOpen) useUi.getState().toggleChat();
    const route = getRoute();
    void useChat.getState().send(text, { stage: route.name === "project" ? route.stage : undefined, shot_id: shot.id });
  };

  const stillAt = STILL_AT.find((o) => o.value === (shot.still_at ?? "start")) ?? STILL_AT[0];
  return (
    <div className="insp">
      <header className="insp-head">
        <span className="insp-head__pos">
          Shot <span className="mono">{index + 1}</span> <span className="faint">of {shots.length}</span>
        </span>
        <span className="grow" />
        <IconButton label="Previous shot" size="sm" disabled={index === 0} onClick={() => go(-1)}>
          <ChevronLeft />
        </IconButton>
        <IconButton label="Next shot" size="sm" disabled={index === shots.length - 1} onClick={() => go(1)}>
          <ChevronRight />
        </IconButton>
        <Menu
          align="end"
          items={[
            {
              label: "Duplicate",
              icon: <Copy />,
              onSelect: () =>
                void op("duplicate_shot", { id: shot.id })
                  .then((r) => typeof r.data.id === "string" && selectShot(r.data.id))
                  .catch(() => {}),
            },
            "separator",
            {
              label: "Delete shot",
              icon: <Trash2 />,
              danger: true,
              onSelect: () => {
                const neighbour = shots[index + 1] ?? shots[index - 1] ?? null;
                void op("remove_shot", { id: shot.id })
                  .then(() => {
                    selectShot(neighbour?.id ?? null);
                    toast.info("Shot deleted. ⌘Z brings it back.");
                  })
                  .catch(() => {});
              },
            },
          ]}
        >
          {(open) => (
            <IconButton label="More" size="sm" onClick={open}>
              <MoreHorizontal />
            </IconButton>
          )}
        </Menu>
        {onClose && (
          <IconButton label="Close (Esc)" size="sm" onClick={onClose}>
            <X />
          </IconButton>
        )}
      </header>

      <div className="insp-body scroll-y" key={shot.id}>
        <Section className="insp-section--top">
          <DraftInput
            quiet
            className="insp-title"
            value={shot.title}
            placeholder="Untitled shot"
            aria-label="Shot title"
            onCommit={(title) => update({ title })}
          />
          <DraftTextArea
            quiet
            className="insp-beat"
            value={shot.description}
            minRows={1}
            maxRows={6}
            placeholder="The story beat, in one sentence"
            aria-label="Beat"
            onCommit={(description) => update({ description })}
          />
        </Section>

        <StillBlock shot={shot} index={index} />

        <Section title="Prompts">
          <label className="insp-prose">
            <span className="insp-prose__label">
              Still prompt <span className="insp-prose__hint">framing, subject and action, background, light</span>
            </span>
            <DraftTextArea
              value={shot.keyframe_prompt}
              minRows={3}
              placeholder="A low medium shot from the doorway, her on the right third of the frame. She …"
              onCommit={(keyframe_prompt) => update({ keyframe_prompt })}
            />
          </label>
          <div className="insp-still-at">
            <span className="insp-prose__label" title="Where the still sits in the clip. Changing it makes the clips out of date, not the still.">
              In the clip, the still is the
            </span>
            <Segmented<StillAt>
              block
              value={shot.still_at ?? "start"}
              options={STILL_AT.map((o) => ({ value: o.value, label: o.label, title: o.title }))}
              onChange={(still_at) => update({ still_at })}
            />
          </div>
          <label className="insp-prose">
            <span className="insp-prose__label">
              Motion prompt <span className="insp-prose__hint">{stillAt.hint}</span>
            </span>
            <DraftTextArea value={shot.motion_prompt} minRows={2} placeholder={stillAt.placeholder} onCommit={(motion_prompt) => update({ motion_prompt })} />
          </label>
          <label className="insp-prose">
            <span className="insp-prose__label">
              Sound <span className="insp-prose__hint">ambience and effects, no music</span>
            </span>
            <DraftTextArea value={shot.sound} minRows={1} placeholder="Rain on glass, distant thunder" onCommit={(sound) => update({ sound })} />
          </label>
        </Section>

        <Section title="Length">
          <LengthField shot={shot} />
        </Section>

        <Section title="Cast">
          {cast && cast.length > 0 ? (
            <div className="insp-chips">
              {cast.map((c) => {
                const on = shot.cast.includes(c.id);
                return (
                  <button
                    key={c.id}
                    type="button"
                    className="insp-chip"
                    aria-pressed={on}
                    title={on ? `Remove ${c.name} from this shot` : `Put ${c.name} in this shot`}
                    onClick={() => update({ cast: on ? shot.cast.filter((x) => x !== c.id) : [...shot.cast, c.id] })}
                  >
                    {c.name || "Unnamed"}
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="faint insp-note">No cast yet. Add characters, places and props in Story so they look the same in every shot.</div>
          )}
        </Section>

        <Section title="Transition in">
          <Segmented
            value={shot.transition}
            onChange={(transition) => update({ transition })}
            options={[
              { value: "cut", label: "Cut" },
              { value: "fade", label: "Fade" },
            ]}
          />
        </Section>

        <Section title="Clips">
          <div className="insp-clips">
            <ClipRow shot={shot} quality="draft" />
            <ClipRow shot={shot} quality="final" />
          </div>
        </Section>

        <Section title="Ask the assistant" className="insp-section--last">
          <div className="insp-chips">
            {ASKS.map((a) => (
              <button key={a} type="button" className="insp-ask" disabled={chatLive || !llmOk} onClick={() => ask(a)}>
                <Sparkles />
                {a}
              </button>
            ))}
          </div>
        </Section>
      </div>
    </div>
  );
}
