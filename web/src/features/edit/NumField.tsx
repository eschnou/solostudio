import clsx from "clsx";
import { useEffect, useRef, useState } from "react";

/**
 * A compact numeric field bound to the film: type, Enter or blur commits, Escape
 * reverts, ↑/↓ step (⇧ ×10).
 */
export function NumField({
  value,
  onCommit,
  step = 0.1,
  min = -Infinity,
  max = Infinity,
  digits = 1,
  suffix,
  className,
  disabled,
  "aria-label": ariaLabel,
}: {
  value: number;
  onCommit: (v: number) => void;
  step?: number;
  min?: number;
  max?: number;
  digits?: number;
  suffix?: string;
  className?: string;
  disabled?: boolean;
  "aria-label"?: string;
}) {
  const fmt = (v: number) => (Number.isFinite(v) ? v.toFixed(digits) : "");
  const [text, setText] = useState(fmt(value));
  const focused = useRef(false);
  useEffect(() => {
    if (!focused.current) setText(fmt(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, digits]);

  const commit = (raw: string) => {
    const v = Number(raw.replace(",", "."));
    if (!Number.isFinite(v)) return setText(fmt(value));
    const c = Math.min(max, Math.max(min, v));
    setText(fmt(c));
    if (Math.abs(c - value) > 1e-9) onCommit(c);
  };

  return (
    <label className={clsx("edit-num", disabled && "edit-num--disabled", className)}>
      <input
        className="edit-num__input mono"
        inputMode="decimal"
        value={text}
        disabled={disabled}
        aria-label={ariaLabel}
        onFocus={(e) => {
          focused.current = true;
          e.currentTarget.select();
        }}
        onBlur={(e) => {
          focused.current = false;
          commit(e.currentTarget.value);
        }}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          else if (e.key === "Escape") {
            setText(fmt(value));
            requestAnimationFrame(() => (e.target as HTMLInputElement).blur());
          } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
            e.preventDefault();
            const cur = Number(text) || 0;
            const next = Math.min(max, Math.max(min, cur + (e.key === "ArrowUp" ? 1 : -1) * step * (e.shiftKey ? 10 : 1)));
            const rounded = Number(next.toFixed(digits));
            setText(fmt(rounded));
            onCommit(rounded);
          }
        }}
      />
      {suffix && <span className="edit-num__suffix">{suffix}</span>}
    </label>
  );
}
