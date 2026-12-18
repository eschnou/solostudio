import clsx from "clsx";
import { Link2, Plus, Trash2, Type } from "lucide-react";
import type { OpArgs, ProjectView, Title, TitleFont, TitleKind, TitlePosition } from "@/api/types";
import { getPlayer, titleStart } from "@/features/player/engine";
import { timecode } from "@/lib/format";
import { usePlayback } from "@/state/playback";
import { useProject } from "@/state/project";
import { useUi } from "@/state/ui";
import { Button, DraftTextArea, EmptyState, Field, IconButton, Menu, Segmented, Slider } from "@/ui";
import { NumField } from "./NumField";
import { FONT_FACE, KIND_LABEL, POSITION_LABEL, presetArgs, TITLE_PRESETS } from "./titlePresets";

const BASE_COLOURS = ["#ffffff", "#f4ecd8", "#f2a33a", "#111111"];

/** The film's titles: the list, "Add" presets at the playhead, and the selected title's editor. */
export function TitlesPanel({ view }: { view: ProjectView }) {
  const op = useProject((s) => s.op);
  const selectedId = useUi((s) => s.selectedTitleId);
  const titles = view.film.titles;
  const starts = new Map(view.timeline.shots.map((s) => [s.id, s.start_s]));
  const sorted = [...titles].sort((a, b) => titleStart(a, starts) - titleStart(b, starts));
  const selected = titles.find((t) => t.id === selectedId) ?? null;
  const noShots = view.timeline.shots.length === 0;

  const add = async (preset: (typeof TITLE_PRESETS)[number]["id"]) => {
    const v = useProject.getState().view;
    if (!v) return;
    try {
      const res = await op("add_title", presetArgs(preset, v, getPlayer().time()));
      const id = typeof res.data?.id === "string" ? res.data.id : null;
      if (id) {
        useUi.getState().selectTitle(id);
        const t = res.view.film.titles.find((x) => x.id === id);
        if (t) showTitle(t, new Map(res.view.timeline.shots.map((s) => [s.id, s.start_s])));
      }
    } catch {
      /* toasted */
    }
  };

  return (
    <div className="edit-titles">
      <div className="edit-titles__head">
        <span className="eyebrow">On screen</span>
        <Menu
          align="end"
          items={TITLE_PRESETS.map((p) => ({ label: p.label, hint: p.hint, disabled: noShots, onSelect: () => void add(p.id) }))}
        >
          {(open) => (
            <Button size="sm" icon={<Plus />} onClick={open} disabled={noShots} title="Add a title at the playhead">
              Add
            </Button>
          )}
        </Menu>
      </div>

      {titles.length === 0 ? (
        <EmptyState icon={<Type />} title="No titles yet">
          Add an opening title, captions, a lower third or credits. They are placed at the playhead.
        </EmptyState>
      ) : (
        <div className="edit-titles__list" role="listbox" aria-label="Titles">
          {sorted.map((t) => {
            const start = titleStart(t, starts);
            return (
              <div
                key={t.id}
                role="option"
                aria-selected={t.id === selectedId}
                tabIndex={0}
                className={clsx("edit-title-row", t.id === selectedId && "edit-title-row--selected")}
                onClick={() => {
                  useUi.getState().selectTitle(t.id);
                  showTitle(t, starts);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    useUi.getState().selectTitle(t.id);
                    showTitle(t, starts);
                  }
                }}
              >
                <span className="edit-title-row__bar" />
                <span className="edit-title-row__text truncate">{t.text.replace(/\n/g, " · ") || "Empty"}</span>
                <span className="edit-title-row__meta">
                  {KIND_LABEL[t.kind]}
                  {t.shot && <Link2 className="edit-title-row__link" aria-label="Follows its shot" />}
                </span>
                <span className="edit-title-row__when mono">{timecode(start)}</span>
                <IconButton
                  label="Delete title"
                  size="sm"
                  className="edit-title-row__del"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (t.id === selectedId) useUi.getState().selectTitle(null);
                    void op("remove_title", { id: t.id }).catch(() => undefined);
                  }}
                >
                  <Trash2 />
                </IconButton>
              </div>
            );
          })}
        </div>
      )}

      {selected && <TitleEditor key={selected.id} view={view} title={selected} />}
    </div>
  );
}

/** Put the playhead where the title is fully visible. */
function showTitle(t: Title, starts: Map<string, number>) {
  const start = titleStart(t, starts);
  const now = getPlayer().time();
  const fade = Math.min(t.fade_s, t.duration_s / 2);
  if (now >= start + fade && now <= start + t.duration_s - fade) return;
  usePlayback.getState().seek(start + Math.min(fade + 0.05, t.duration_s / 2));
}

function TitleEditor({ view, title }: { view: ProjectView; title: Title }) {
  const op = useProject((s) => s.op);
  const update = (args: Omit<OpArgs["update_title"], "id">) =>
    void op("update_title", { id: title.id, ...args }).catch(() => undefined);
  const shots = view.timeline.shots;
  const starts = new Map(shots.map((s) => [s.id, s.start_s]));
  const abs = titleStart(title, starts);
  const anchored = title.shot && starts.has(title.shot) ? title.shot : null;
  const anchorIndex = anchored ? shots.findIndex((s) => s.id === anchored) : -1;
  const palette = view.film.look.palette.filter((c) => /^#[0-9a-f]{6}$/i.test(c));
  const colours = [...BASE_COLOURS, ...palette.filter((c) => !BASE_COLOURS.includes(c.toLowerCase()))].slice(0, 10);
  const shotTitles = new Map(view.film.storyboard.shots.map((s) => [s.id, s.title]));

  const setStart = (absStart: number) => {
    if (anchored) {
      // Stay anchored, to the shot the new start falls in.
      let anchor = shots[0];
      for (const s of shots) if (s.start_s <= absStart + 1e-6) anchor = s;
      update({ shot: anchor.id, start_s: Math.round((absStart - anchor.start_s) * 1000) / 1000 });
    } else update({ start_s: absStart });
  };

  return (
    <div className="edit-title-editor">
      <Field label="Text" hint="New line for a second line">
        <DraftTextArea
          value={title.text}
          minRows={2}
          maxRows={6}
          onCommit={(text) => text.trim() && update({ text })}
          className={clsx("edit-title-editor__text", title.uppercase && "edit-title-editor__text--upper")}
          style={{ fontFamily: FONT_FACE[title.font].family, fontWeight: FONT_FACE[title.font].weight }}
          aria-label="Title text"
        />
      </Field>

      <div className="edit-grid">
        <Field label="Kind">
          <select className="select" value={title.kind} onChange={(e) => update({ kind: e.target.value as TitleKind })}>
            {(Object.keys(KIND_LABEL) as TitleKind[]).map((k) => (
              <option key={k} value={k}>
                {KIND_LABEL[k]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Position">
          <select
            className="select"
            value={title.position}
            onChange={(e) => update({ position: e.target.value as TitlePosition })}
          >
            {(Object.keys(POSITION_LABEL) as TitlePosition[]).map((k) => (
              <option key={k} value={k}>
                {POSITION_LABEL[k]}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <Field label="Font">
        <div className="edit-fonts" role="radiogroup" aria-label="Font">
          {(Object.keys(FONT_FACE) as TitleFont[]).map((f) => (
            <button
              key={f}
              type="button"
              role="radio"
              aria-checked={title.font === f}
              className="edit-font"
              title={FONT_FACE[f].label}
              style={{ fontFamily: FONT_FACE[f].family, fontWeight: FONT_FACE[f].weight }}
              onClick={() => title.font !== f && update({ font: f })}
            >
              {FONT_FACE[f].label}
            </button>
          ))}
        </div>
      </Field>

      <Field label="Size">
        <Slider
          value={title.size}
          min={0.3}
          max={4}
          step={0.05}
          format={(v) => `×${v.toFixed(2)}`}
          onCommit={(size) => update({ size })}
        />
      </Field>

      <Field label="Colour">
        <div className="edit-swatches">
          {colours.map((c) => (
            <button
              key={c}
              type="button"
              className="edit-swatch"
              aria-label={c}
              aria-pressed={title.color.toLowerCase() === c.toLowerCase()}
              style={{ background: c }}
              onClick={() => update({ color: c })}
            />
          ))}
          <label className="edit-swatch edit-swatch--custom" title="Another colour">
            <input
              type="color"
              key={title.color}
              defaultValue={/^#[0-9a-f]{6}$/i.test(title.color) ? title.color : "#ffffff"}
              ref={(el) => {
                // The native "change" fires once when the picker closes (React's onChange fires while dragging).
                if (el) el.onchange = () => el.value !== title.color && update({ color: el.value });
              }}
            />
          </label>
        </div>
      </Field>

      <div className="edit-toggles">
        <Segmented
          value={title.uppercase ? "upper" : "as"}
          options={[
            { value: "as", label: "As typed" },
            { value: "upper", label: "UPPERCASE" },
          ]}
          onChange={(v) => update({ uppercase: v === "upper" })}
        />
        <Segmented
          value={title.scrim ? "on" : "off"}
          options={[
            { value: "off", label: "No scrim", title: "Text straight on the picture" },
            { value: "on", label: "Scrim", title: "Darken the picture behind the text" },
          ]}
          onChange={(v) => update({ scrim: v === "on" })}
        />
      </div>

      <div className="divider" />

      <div className="edit-grid edit-grid--3">
        <Field label="Start">
          <NumField
            value={abs}
            min={0}
            max={view.timeline.duration_s}
            step={0.1}
            suffix="s"
            onCommit={setStart}
            aria-label="Start"
          />
        </Field>
        <Field label="Length">
          <NumField
            value={title.duration_s}
            min={0.2}
            max={60}
            step={0.1}
            suffix="s"
            onCommit={(duration_s) => update({ duration_s })}
            aria-label="Length"
          />
        </Field>
        <Field label="Fade">
          <NumField
            value={title.fade_s}
            min={0}
            max={5}
            step={0.1}
            suffix="s"
            onCommit={(fade_s) => update({ fade_s })}
            aria-label="Fade"
          />
        </Field>
      </div>

      <Field label="Attach to shot" hint={anchored ? "Moves with the shot when the cut changes" : "Stays at a fixed time"}>
        <select
          className="select"
          value={anchored ?? ""}
          onChange={(e) => {
            const id = e.target.value;
            if (!id) update({ detach: true });
            else {
              const s = starts.get(id) ?? 0;
              update({ shot: id, start_s: Math.max(0, Math.round((abs - s) * 1000) / 1000) });
            }
          }}
        >
          <option value="">Not attached</option>
          {shots.map((s, i) => (
            <option key={s.id} value={s.id}>
              Shot {i + 1} · {shotTitles.get(s.id) || "Untitled"}
            </option>
          ))}
        </select>
      </Field>
      {anchorIndex >= 0 && (
        <p className="edit-note">
          Starts {(abs - shots[anchorIndex].start_s).toFixed(1)}s into shot {anchorIndex + 1}.
        </p>
      )}

      <div className="edit-title-editor__foot">
        <Button
          variant="danger"
          size="sm"
          icon={<Trash2 />}
          onClick={() => {
            useUi.getState().selectTitle(null);
            void op("remove_title", { id: title.id }).catch(() => undefined);
          }}
        >
          Delete title
        </Button>
      </div>
    </div>
  );
}
