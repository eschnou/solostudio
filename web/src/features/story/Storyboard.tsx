import clsx from "clsx";
import { Clapperboard, Copy, Images, Plus, Sparkles, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Film, Shot } from "@/api/types";
import { ShotThumb } from "@/features/shot/ShotThumb";
import { seconds } from "@/lib/format";
import { useChat } from "@/state/chat";
import { activeJobs, useJobs } from "@/state/jobs";
import { useProject } from "@/state/project";
import { useSystem } from "@/state/system";
import { toast } from "@/state/toasts";
import { useUi } from "@/state/ui";
import { Button, EmptyState, IconButton } from "@/ui";

/** Narrower cards for tall frames, so a row still shows several shots. */
function shotMin(aspect: string): number {
  return ({ "9:16": 150, "4:5": 180, "1:1": 190, "21:9": 260 } as Record<string, number>)[aspect] ?? 230;
}

function askAssistant(text: string) {
  if (!useUi.getState().chatOpen) useUi.getState().toggleChat();
  void useChat.getState().send(text);
}

function ShotCard({
  shot,
  index,
  isNew,
  selected,
  castNames,
  dropSide,
  onDragStart,
  onDragOver,
  onDragEnd,
  onDrop,
}: {
  shot: Shot;
  index: number;
  isNew: boolean;
  selected: boolean;
  castNames: string[];
  dropSide: "before" | "after" | null;
  onDragStart: () => void;
  onDragOver: (side: "before" | "after") => void;
  onDragEnd: () => void;
  onDrop: () => void;
}) {
  const op = useProject((s) => s.op);
  const selectShot = useUi((s) => s.selectShot);
  const ref = useRef<HTMLDivElement>(null);

  // Follow selection made elsewhere (timeline, assistant, inspector arrows).
  useEffect(() => {
    if (selected) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selected]);

  return (
    <div
      ref={ref}
      className={clsx("story-shot", selected && "story-shot--selected", isNew && "story-shot--new", dropSide && `story-shot--drop-${dropSide}`)}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      draggable
      onClick={() => selectShot(shot.id)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectShot(shot.id);
        }
      }}
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", shot.id);
        onDragStart();
      }}
      onDragOver={(e) => {
        e.preventDefault();
        const r = e.currentTarget.getBoundingClientRect();
        onDragOver(e.clientX < r.left + r.width / 2 ? "before" : "after");
      }}
      onDrop={(e) => {
        e.preventDefault();
        onDrop();
      }}
      onDragEnd={onDragEnd}
    >
      <div className="story-shot__pic">
        <ShotThumb shotId={shot.id} index={index} />
        <div className="story-shot__tools" onClick={(e) => e.stopPropagation()}>
          <IconButton
            label="Duplicate"
            size="sm"
            onClick={() =>
              void op("duplicate_shot", { id: shot.id })
                .then((r) => typeof r.data.id === "string" && selectShot(r.data.id))
                .catch(() => {})
            }
          >
            <Copy />
          </IconButton>
          <IconButton
            label="Delete"
            size="sm"
            onClick={() =>
              void op("remove_shot", { id: shot.id })
                .then(() => {
                  if (useUi.getState().selectedShotId === shot.id) selectShot(null);
                  toast.info("Shot deleted. ⌘Z brings it back.");
                })
                .catch(() => {})
            }
          >
            <Trash2 />
          </IconButton>
        </div>
      </div>
      <div className="story-shot__body">
        <div className="story-shot__title">
          <span className="story-shot__n mono">{index + 1}</span>
          <span className="truncate grow">{shot.title || <span className="faint">Untitled shot</span>}</span>
          <span className="story-shot__dur mono">{seconds(shot.duration_s)}</span>
        </div>
        {shot.description ? <p className="story-shot__desc">{shot.description}</p> : <p className="story-shot__desc faint">No beat yet</p>}
        {castNames.length > 0 && <div className="story-shot__cast truncate">{castNames.join(", ")}</div>}
      </div>
    </div>
  );
}

/** Placeholder cards while the assistant is writing the first storyboard. */
function Writing() {
  return (
    <div className="story-board__grid">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="story-shot story-shot--ghost" style={{ animationDelay: `${i * 80}ms` }}>
          <div className="story-shot__ghost-pic shimmer" />
          <div className="story-shot__body">
            <div className="story-skel" style={{ width: "55%" }} />
            <div className="story-skel" style={{ width: "90%" }} />
            <div className="story-skel" style={{ width: "70%" }} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function Storyboard({ film }: { film: Film }) {
  const view = useProject((s) => s.view);
  const projectId = useProject((s) => s.id);
  const op = useProject((s) => s.op);
  const generate = useProject((s) => s.generate);
  const selectedId = useUi((s) => s.selectedShotId);
  const selectShot = useUi((s) => s.selectShot);
  const assistantBusy = useChat((s) => !!s.live && s.projectId === projectId);
  const llmOk = useSystem((s) => s.system?.llm.ok ?? false);
  const stillJobs = useJobs((s) => activeJobs(s.jobs, projectId).filter((j) => j.kind === "still").length);
  const [pending, setPending] = useState(false);
  const [drag, setDrag] = useState<{ id: string; over: string | null; side: "before" | "after" } | null>(null);

  // Cards that exist on first render don't animate; new ones (assistant, add, duplicate) rise in.
  const known = useRef<Set<string> | null>(null);
  const shots = film.storyboard.shots;
  if (known.current === null) known.current = new Set(shots.map((s) => s.id));
  useEffect(() => {
    const k = known.current!;
    shots.forEach((s) => k.add(s.id));
  });

  if (!view) return null;
  const total = shots.reduce((t, s) => t + s.duration_s, 0);
  const target = film.brief.duration_s;
  const off = target > 0 && Math.abs(total - target) / target > 0.1;
  const needStills = shots.filter((s) => view.status.shots[s.id]?.still.state !== "ready").length;
  const castName = new Map(film.cast.map((c) => [c.id, c.name]));

  const addShot = async () => {
    try {
      const res = await op("add_shot", { title: "New shot", after: selectedId && shots.some((s) => s.id === selectedId) ? selectedId : null });
      if (typeof res.data.id === "string") selectShot(res.data.id);
    } catch {
      /* toasted */
    }
  };

  const genStills = async () => {
    setPending(true);
    try {
      await generate("stills");
    } catch {
      /* toasted */
    } finally {
      setPending(false);
    }
  };

  const drop = () => {
    if (!drag || !drag.over || drag.over === drag.id) return setDrag(null);
    const without = shots.filter((s) => s.id !== drag.id);
    const at = without.findIndex((s) => s.id === drag.over);
    const after = drag.side === "after" ? drag.over : at > 0 ? without[at - 1].id : null;
    const current = shots.findIndex((s) => s.id === drag.id);
    const currentAfter = current > 0 ? shots[current - 1].id : null;
    setDrag(null);
    if (after !== currentAfter) void op("move_shot", { id: drag.id, after: after ?? "start" }).catch(() => {});
  };

  return (
    <section className="story-section story-board">
      <div className="story-section__head story-board__head">
        <h2 className="story-section__title">Storyboard</h2>
        {shots.length > 0 && (
          <span className="story-board__stats mono">
            {shots.length} shot{shots.length === 1 ? "" : "s"} · <span className={clsx(off && "story-board__off")} title={off ? "More than 10% away from the target length" : undefined}>{seconds(total)}</span> of {seconds(target)}
          </span>
        )}
        <span className="grow" />
        {shots.length > 0 &&
          (stillJobs > 0 ? (
            <Button size="sm" loading disabled>
              Rendering stills
            </Button>
          ) : (
            <Button
              size="sm"
              variant={needStills ? "primary" : "secondary"}
              icon={<Images />}
              loading={pending}
              disabled={!needStills}
              title={needStills ? undefined : "Every still is up to date"}
              onClick={() => void genStills()}
            >
              {needStills ? `Generate ${needStills} still${needStills === 1 ? "" : "s"}` : "Stills up to date"}
            </Button>
          ))}
        {shots.length > 0 && (
          <Button size="sm" icon={<Plus />} onClick={() => void addShot()}>
            Add shot
          </Button>
        )}
      </div>

      {shots.length === 0 ? (
        assistantBusy ? (
          <>
            <div className="story-board__writing">
              <span className="spinner" /> The assistant is writing the storyboard…
            </div>
            <Writing />
          </>
        ) : (
          <div className="story-board__empty">
            <EmptyState
              icon={<Clapperboard />}
              title="No storyboard yet"
              action={
                <div className="row">
                  <Button variant="primary" icon={<Sparkles />} disabled={!llmOk} title={llmOk ? undefined : "The assistant is offline"} onClick={() => askAssistant("Draft the storyboard")}>
                    Ask the assistant to draft it
                  </Button>
                  <Button icon={<Plus />} onClick={() => void addShot()}>
                    Add a shot
                  </Button>
                </div>
              }
            >
              A storyboard is the film as a list of shots, each with a picture, what happens and how long it lasts.
            </EmptyState>
          </div>
        )
      ) : (
        <div className="story-board__grid" style={{ "--shot-min": `${shotMin(film.brief.aspect)}px` } as React.CSSProperties} onDragLeave={(e) => e.currentTarget === e.target && setDrag((d) => d && { ...d, over: null })}>
          {shots.map((shot, i) => (
            <ShotCard
              key={shot.id}
              shot={shot}
              index={i}
              isNew={!known.current?.has(shot.id)}
              selected={shot.id === selectedId}
              castNames={shot.cast.map((c) => castName.get(c) ?? c)}
              dropSide={drag && drag.over === shot.id && drag.id !== shot.id ? drag.side : null}
              onDragStart={() => setDrag({ id: shot.id, over: null, side: "after" })}
              onDragOver={(side) => setDrag((d) => (d && (d.over !== shot.id || d.side !== side) ? { ...d, over: shot.id, side } : d))}
              onDragEnd={() => setDrag(null)}
              onDrop={drop}
            />
          ))}
        </div>
      )}
    </section>
  );
}
