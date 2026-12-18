import clsx from "clsx";
import { ChevronDown, ImagePlus, MapPin, Package, Plus, RefreshCw, Trash2, User } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { CastKind, CastMember, Film } from "@/api/types";
import { SlotBadge } from "@/features/shot/slot";
import { eta } from "@/lib/format";
import { assetUrl, slotAsset } from "@/lib/media";
import { useSlotJob } from "@/state/jobs";
import { useProject } from "@/state/project";
import { Button, ConfirmModal, DraftInput, DraftTextArea, IconButton, Menu, Progress } from "@/ui";

const KINDS: { value: CastKind; label: string; icon: React.ReactNode }[] = [
  { value: "character", label: "Character", icon: <User /> },
  { value: "location", label: "Location", icon: <MapPin /> },
  { value: "prop", label: "Prop", icon: <Package /> },
];

function CastCard({ member, autoFocus, onRemove }: { member: CastMember; autoFocus: boolean; onRemove: () => void }) {
  const view = useProject((s) => s.view);
  const projectId = useProject((s) => s.id);
  const op = useProject((s) => s.op);
  const generate = useProject((s) => s.generate);
  const job = useSlotJob(projectId, "ref", member.id);
  const [pending, setPending] = useState(false);
  const infoRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (autoFocus) {
      const input = infoRef.current?.querySelector("input");
      input?.focus();
      input?.select();
    }
  }, [autoFocus]);

  if (!view || !projectId) return null;
  const slot = view.status.cast[member.id];
  const state = slot?.state ?? "missing";
  const url = assetUrl(projectId, slotAsset(view, slot));
  const kind = KINDS.find((k) => k.value === member.kind) ?? KINDS[0];
  // A place has no reference picture: a picture of it would stamp the same view and
  // light on every shot. Its description is a note that each shot's caption draws on.
  const isPlace = member.kind === "location";
  const canRender = member.description.trim().length > 0;
  const update = (patch: { name?: string; kind?: CastKind; description?: string }) =>
    void op("upsert_cast", { id: member.id, ...patch }).catch(() => {});

  const render = async (force: boolean) => {
    setPending(true);
    try {
      await generate("refs", { ids: [member.id], force });
    } catch {
      /* toasted */
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="story-cast__card">
      <div className={clsx("story-cast__pic", isPlace && "story-cast__pic--place", state === "stale" && "story-cast__pic--stale", !url && job && "shimmer")}>
        {isPlace && (
          <div className="story-cast__place" title="Places have no reference picture: each shot describes its own view of them">
            <MapPin />
            <span>Written into each shot</span>
          </div>
        )}
        {!isPlace && url && <img src={url} alt="" draggable={false} loading="lazy" />}
        {!isPlace && !url && !job && (
          <div className="story-cast__empty">
            <Button size="sm" icon={<ImagePlus />} loading={pending} disabled={!canRender} onClick={() => void render(false)} title={canRender ? "Render a reference image" : "Describe them first"}>
              Generate
            </Button>
          </div>
        )}
        {!isPlace && job && (
          <div className="story-cast__busy">
            <div className="row">
              <span className="grow truncate">{job.status === "queued" ? "Queued" : job.message || "Rendering"}</span>
              {job.status === "running" && job.eta_s != null && <span className="mono">{eta(job.eta_s)}</span>}
            </div>
            <Progress value={job.status === "running" ? job.progress : null} />
          </div>
        )}
        {!isPlace && url && !job && (
          <div className="story-cast__hover">
            {state === "stale" ? (
              <Button size="sm" icon={<RefreshCw />} loading={pending} onClick={() => void render(false)}>
                Re-render
              </Button>
            ) : (
              <Button size="sm" icon={<RefreshCw />} loading={pending} onClick={() => void render(true)}>
                New take
              </Button>
            )}
          </div>
        )}
        {!isPlace && url && state === "stale" && !job && <SlotBadge state="stale" job={null} className="story-cast__stale" />}
        <IconButton label={`Remove ${member.name}`} size="sm" className="story-cast__del" onClick={onRemove}>
          <Trash2 />
        </IconButton>
      </div>
      <div className="story-cast__info" ref={infoRef}>
        <DraftInput quiet className="story-cast__name" value={member.name} placeholder="Name" aria-label="Name" onCommit={(name) => name.trim() && update({ name: name.trim() })} />
        <Menu
          items={KINDS.map((k) => ({ label: k.label, icon: k.icon, onSelect: () => k.value !== member.kind && update({ kind: k.value }) }))}
        >
          {(open) => (
            <button type="button" className="story-cast__kind" onClick={open}>
              {kind.icon}
              {kind.label}
              <ChevronDown />
            </button>
          )}
        </Menu>
        <DraftTextArea
          quiet
          className="story-cast__desc"
          value={member.description}
          minRows={2}
          maxRows={7}
          placeholder={member.kind === "character" ? "Age, build, hair, clothes, colours" : member.kind === "location" ? "Architecture, materials, landmarks" : "Shape, material, colour, wear"}
          aria-label="Description"
          onCommit={(description) => update({ description })}
        />
      </div>
    </div>
  );
}

/** Recurring characters, places and props, with their reference images. */
export function CastSection({ film }: { film: Film }) {
  const op = useProject((s) => s.op);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [removing, setRemoving] = useState<CastMember | null>(null);
  const cast = film.cast;
  const usage = (id: string) => film.storyboard.shots.filter((s) => s.cast.includes(id)).length;
  const remove = (m: CastMember) => void op("remove_cast", { id: m.id }).catch(() => {});

  const add = async () => {
    const n = cast.filter((c) => c.name.startsWith("New character")).length;
    try {
      const res = await op("upsert_cast", { name: n ? `New character ${n + 1}` : "New character", kind: "character" });
      if (typeof res.data.id === "string") setFocusId(res.data.id);
    } catch {
      /* toasted */
    }
  };

  return (
    <section className="story-section">
      <div className="story-section__head">
        <h2 className="story-section__title">Cast</h2>
        <span className="story-section__help">Described once, recognisable in every shot they appear in.</span>
      </div>
      <div className="story-cast">
        {cast.map((m) => (
          <CastCard
            key={m.id}
            member={m}
            autoFocus={focusId === m.id}
            onRemove={() => (usage(m.id) ? setRemoving(m) : remove(m))}
          />
        ))}
        <button type="button" className="story-cast__add" onClick={() => void add()}>
          <Plus />
          Add
          <span className="story-cast__add-hint">character, place or prop</span>
        </button>
      </div>
      {removing && (
        <ConfirmModal title={`Remove ${removing.name}?`} confirmLabel="Remove" onClose={() => setRemoving(null)} onConfirm={() => remove(removing)}>
          {removing.name} appears in {usage(removing.id)} shot{usage(removing.id) === 1 ? "" : "s"}. Removing them takes their description out of
          those shots' prompts, so those stills become out of date.
        </ConfirmModal>
      )}
    </section>
  );
}
