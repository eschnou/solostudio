import { ChevronDown, Plus, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Look } from "@/api/types";
import { useProject } from "@/state/project";
import { DraftTextArea } from "@/ui";

const HEX = /^#[0-9a-f]{6}$/i;

/** One palette colour: the native picker previews live and commits when it closes. */
function Swatch({ color, onCommit, onRemove }: { color: string; onCommit: (c: string) => void; onRemove: () => void }) {
  const [live, setLive] = useState<string | null>(null);
  const ref = useRef<HTMLInputElement>(null);
  const commit = useRef(onCommit);
  commit.current = onCommit;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onChange = () => {
      setLive(null);
      if (el.value.toLowerCase() !== color.toLowerCase()) commit.current(el.value);
    };
    el.addEventListener("change", onChange);
    return () => el.removeEventListener("change", onChange);
  }, [color]);
  const shown = live ?? color;
  return (
    <div className="story-swatch">
      <label className="story-swatch__chip" style={{ background: shown }} title={`${shown} · click to change`}>
        <input ref={ref} type="color" value={HEX.test(shown) ? shown : "#808080"} onChange={(e) => setLive(e.target.value)} aria-label={`Palette colour ${shown}`} />
      </label>
      <span className="story-swatch__hex mono">{shown.replace("#", "").toUpperCase()}</span>
      <button type="button" className="story-swatch__del" aria-label={`Remove ${shown}`} title="Remove" onClick={onRemove}>
        <X />
      </button>
    </div>
  );
}

/** The style bible: words added to every prompt, and the palette. */
export function LookSection({ look, hasShots }: { look: Look; hasShots: boolean }) {
  const op = useProject((s) => s.op);
  const empty = !look.style_prompt.trim() && look.palette.length === 0;
  const [override, setOverride] = useState<boolean | null>(null);
  // Opens by itself once there is a storyboard to give a look to.
  const open = override ?? (empty && hasShots);
  const set = (patch: Partial<Look>) => void op("set_look", patch).catch(() => {});
  const palette = look.palette;

  return (
    <section className="story-fold" data-open={open}>
      <button type="button" className="story-fold__summary" aria-expanded={open} onClick={() => setOverride(!open)}>
        <span className="eyebrow story-fold__name">Look</span>
        {open ? (
          <span className="story-fold__line story-fold__help">One style line added to every still, so shots belong together.</span>
        ) : (
          <span className="story-fold__line truncate">{look.style_prompt || <span className="faint">No style yet</span>}</span>
        )}
        {!open && palette.length > 0 && (
          <span className="story-fold__palette" aria-hidden>
            {palette.map((c, i) => (
              <span key={i} style={{ background: c }} />
            ))}
          </span>
        )}
        <ChevronDown className="story-fold__chev" />
      </button>
      {open && (
      <div className="story-look story-fold__body">
        <label className="story-look__field">
          <span className="story-look__label">Style</span>
          <span className="story-look__hint">added to every still</span>
          <DraftTextArea
            value={look.style_prompt}
            minRows={2}
            maxRows={8}
            placeholder="Photoreal film still, 35mm lens, shallow depth of field, muted teal and amber palette, fine grain"
            onCommit={(style_prompt) => set({ style_prompt })}
          />
        </label>
        <div className="story-look__field">
          <span className="story-look__label">Palette</span>
          <span className="story-look__hint">the grade, in a few colours</span>
          <div className="story-palette">
            {palette.map((c, i) => (
              <Swatch
                key={`${i}-${palette.length}`}
                color={c}
                onCommit={(next) => set({ palette: palette.map((x, j) => (j === i ? next : x)) })}
                onRemove={() => set({ palette: palette.filter((_, j) => j !== i) })}
              />
            ))}
            {palette.length < 8 && (
              <button
                type="button"
                className="story-palette__add"
                title="Add a colour"
                aria-label="Add a colour"
                onClick={() => set({ palette: [...palette, palette.length ? palette[palette.length - 1] : "#808080"] })}
              >
                <Plus />
              </button>
            )}
          </div>
        </div>
      </div>
      )}
    </section>
  );
}
