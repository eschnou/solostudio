import clsx from "clsx";
import { X } from "lucide-react";
import { fileUrl } from "@/api/client";
import type { Asset } from "@/api/types";
import { ago, aspectRatio } from "@/lib/format";
import { num } from "@/lib/media";
import { useProject } from "@/state/project";

/**
 * Every take made for a slot, oldest first so numbers are stable; the selected
 * one is ringed. Clip takes show the still they started from.
 */
export function Takes({
  takes,
  selectedId,
  onSelect,
  onDelete,
}: {
  takes: Asset[];
  selectedId: string | null;
  onSelect: (asset: Asset) => void;
  onDelete: (asset: Asset) => void;
}) {
  const view = useProject((s) => s.view);
  if (!view || takes.length === 0) return null;
  const ordered = [...takes].sort((a, b) => a.created_at - b.created_at);
  const ratio = aspectRatio(view.film.brief.aspect);
  return (
    <div className="takes" role="listbox" aria-label="Takes">
      {ordered.map((t, i) => {
        const imageAsset = t.kind === "clip" ? view.assets[String(t.params.still_id ?? "")] : t;
        const url = imageAsset ? fileUrl(view.film.id, imageAsset.file) : null;
        const seed = num(t.params, "seed");
        const selected = t.id === selectedId;
        return (
          <div key={t.id} className={clsx("takes__item", selected && "takes__item--selected")} style={{ aspectRatio: String(ratio) }}>
            <button
              type="button"
              role="option"
              aria-selected={selected}
              className="takes__pick"
              title={`Take ${i + 1}${seed != null ? ` · seed ${seed}` : ""} · ${ago(t.created_at)}`}
              onClick={() => !selected && onSelect(t)}
            >
              {url ? <img src={url} alt="" draggable={false} loading="lazy" /> : null}
              <span className="takes__n mono">{i + 1}</span>
            </button>
            <button type="button" className="takes__del" aria-label={`Delete take ${i + 1}`} title="Delete this take" onClick={() => onDelete(t)}>
              <X />
            </button>
          </div>
        );
      })}
    </div>
  );
}
