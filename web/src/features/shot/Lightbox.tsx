import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Button, IconButton } from "@/ui";
import "./Lightbox.css";

export type LightboxItem = {
  id: string;
  url: string;
  /** "Take 2", shown with the position in the set. */
  label: string;
  /** Size, seed and the like. */
  detail?: string;
};

/**
 * A picture at the size of the window, with its other takes one arrow key away.
 * Looking does not change the film: `onUse` does, for a take that is not the
 * one in use.
 */
export function Lightbox({
  title,
  items,
  startId,
  selectedId,
  onUse,
  onClose,
}: {
  title: string;
  items: LightboxItem[];
  startId: string | null;
  selectedId?: string | null;
  onUse?: (id: string) => void;
  onClose: () => void;
}) {
  const [index, setIndex] = useState(() => Math.max(0, items.findIndex((it) => it.id === startId)));
  const count = items.length;
  const at = Math.min(index, count - 1);
  const item = items[at];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft") setIndex((i) => Math.max(0, Math.min(i, count - 1) - 1));
      else if (e.key === "ArrowRight") setIndex((i) => Math.min(count - 1, i + 1));
      else if (e.key !== " ") return;
      // The studio's own shortcuts (play, step, deselect) stay out of it while this is open.
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [count, onClose]);

  // Every take was deleted while it was open.
  useEffect(() => {
    if (!item) onClose();
  }, [item, onClose]);
  if (!item) return null;

  const inUse = selectedId != null && item.id === selectedId;
  return createPortal(
    <div className="lightbox" role="dialog" aria-modal="true" aria-label={`${title}, enlarged`} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="lightbox__bar">
        <div className="lightbox__title truncate">{title}</div>
        <div className="lightbox__meta mono">
          {count > 1 ? `${item.label} of ${count}` : item.label}
          {item.detail ? ` · ${item.detail}` : ""}
        </div>
        <div className="lightbox__actions">
          {onUse && count > 1 && (
            <Button size="sm" variant={inUse ? "ghost" : "primary"} disabled={inUse} onClick={() => onUse(item.id)}>
              {inUse ? "In use" : "Use this take"}
            </Button>
          )}
          <IconButton label="Close (Esc)" onClick={onClose}>
            <X />
          </IconButton>
        </div>
      </div>
      <div className="lightbox__stage" title="Click to close" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <img key={item.id} className="lightbox__img" src={item.url} alt={`${title}, ${item.label}`} draggable={false} />
        {count > 1 && (
          <>
            <button type="button" className="lightbox__nav lightbox__nav--prev" aria-label="Previous take" disabled={at === 0} onClick={() => setIndex(at - 1)}>
              <ChevronLeft />
            </button>
            <button type="button" className="lightbox__nav lightbox__nav--next" aria-label="Next take" disabled={at === count - 1} onClick={() => setIndex(at + 1)}>
              <ChevronRight />
            </button>
          </>
        )}
      </div>
    </div>,
    document.body,
  );
}
