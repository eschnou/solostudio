import { ChevronDown } from "lucide-react";
import { useState } from "react";
import type { Aspect, Brief } from "@/api/types";
import { ASPECTS, AspectIcon } from "@/features/home/AspectIcon";
import { StyleField } from "@/features/home/StyleField";
import { seconds } from "@/lib/format";
import { useProject } from "@/state/project";
import { ConfirmModal, DraftInput, DraftTextArea, Field, Segmented, useDraft } from "@/ui";

function LengthInput({ value, onCommit }: { value: number; onCommit: (v: number) => void }) {
  const draft = useDraft(String(value), (next) => {
    const n = Math.round(Number(next.replace(/[^\d.]/g, "")));
    if (Number.isFinite(n) && n >= 3 && n <= 600 && n !== value) onCommit(n);
    else draft.reset();
  }, { delay: 0 });
  return (
    <div className="story-brief__length">
      <input
        className="input mono"
        inputMode="numeric"
        aria-label="Target length in seconds"
        value={draft.value}
        onChange={draft.onChange}
        onFocus={draft.onFocus}
        onBlur={draft.onBlur}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") {
            draft.reset();
            e.currentTarget.blur();
          }
        }}
      />
      <span className="story-brief__unit">seconds</span>
    </div>
  );
}

function StyleInput({ value, onCommit }: { value: string; onCommit: (v: string) => void }) {
  const draft = useDraft(value, onCommit, { delay: 0 });
  return (
    <StyleField
      value={draft.value}
      placeholder="Cinematic, anime, documentary…"
      onChange={(v) => draft.onChange({ target: { value: v } })}
      onCommit={() => draft.flush()}
      onFocus={draft.onFocus}
      onBlur={draft.onBlur}
    />
  );
}

export function briefSummary(brief: Brief): string {
  return [seconds(brief.duration_s), brief.aspect, brief.style, brief.mood].map((s) => String(s).trim()).filter(Boolean).join(" · ");
}

/** The brief: a one-line summary that opens into the editable fields. */
export function BriefSection({ brief, defaultOpen, hasStills }: { brief: Brief; defaultOpen: boolean; hasStills: boolean }) {
  const op = useProject((s) => s.op);
  const [override, setOverride] = useState<boolean | null>(null);
  const [pendingAspect, setPendingAspect] = useState<Aspect | null>(null);
  const open = override ?? defaultOpen;
  const update = (patch: Partial<Brief>) => void op("update_brief", patch).catch(() => {});

  return (
    <section className="story-fold story-brief" data-open={open}>
      <button type="button" className="story-fold__summary" aria-expanded={open} onClick={() => setOverride(!open)}>
        <span className="eyebrow story-fold__name">Brief</span>
        <span className="story-fold__line mono truncate">{briefSummary(brief)}</span>
        <ChevronDown className="story-fold__chev" />
      </button>
      {open && (
        <div className="story-brief__body story-fold__body">
          <Field label="Idea" className="story-brief__idea">
            <DraftTextArea value={brief.idea} minRows={2} placeholder="What happens, who it is about, how it should feel" onCommit={(idea) => update({ idea })} />
          </Field>
          <div className="story-brief__grid">
            <Field label="Length">
              <LengthInput value={brief.duration_s} onCommit={(duration_s) => update({ duration_s })} />
            </Field>
            <Field label="Format">
              <Segmented
                value={brief.aspect}
                onChange={(aspect) => (hasStills ? setPendingAspect(aspect) : update({ aspect }))}
                options={ASPECTS.map((a) => ({
                  value: a.value,
                  title: a.hint,
                  label: (
                    <>
                      <AspectIcon aspect={a.value} size={12} />
                      <span className="mono story-brief__aspect">{a.label}</span>
                    </>
                  ),
                }))}
              />
            </Field>
            <Field label="Style">
              <StyleInput value={brief.style} onCommit={(style) => update({ style })} />
            </Field>
            <Field label="Mood">
              <DraftInput value={brief.mood} placeholder="Tense, then relief" onCommit={(mood) => update({ mood })} />
            </Field>
          </div>
          <Field label="Notes" hint="anything the assistant should keep in mind">
            <DraftTextArea value={brief.notes} minRows={1} placeholder="No dialogue. End on the title card." onCommit={(notes) => update({ notes })} />
          </Field>
        </div>
      )}
      {pendingAspect && (
        <ConfirmModal
          title={`Change the format to ${pendingAspect}?`}
          confirmLabel="Change format"
          onClose={() => setPendingAspect(null)}
          onConfirm={() => update({ aspect: pendingAspect })}
        >
          Every still and clip is made for the current frame, so all of them become out of date and need to be rendered
          again. The old ones stay visible until then, and ⌘Z undoes the change.
        </ConfirmModal>
      )}
    </section>
  );
}
