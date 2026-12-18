import clsx from "clsx";
import { useRef, useState } from "react";

export const STYLE_SUGGESTIONS = [
  "Cinematic",
  "Documentary",
  "Anime",
  "Stop-motion",
  "Noir",
  "Product film",
  "Dreamlike",
  "Vintage 16mm",
  "Watercolour",
];

/**
 * Free-text style with a short list of suggestions under it while focused.
 * Controlled; `onCommit` (optional) fires on blur / Enter / picking a suggestion.
 */
export function StyleField({
  value,
  onChange,
  onCommit,
  placeholder = "Any style",
  className,
  inputClassName,
  id,
  onFocus,
  onBlur,
}: {
  onFocus?: () => void;
  onBlur?: () => void;
  value: string;
  onChange: (v: string) => void;
  onCommit?: (v: string) => void;
  placeholder?: string;
  className?: string;
  inputClassName?: string;
  id?: string;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const input = useRef<HTMLInputElement>(null);
  const q = value.trim().toLowerCase();
  const matches = STYLE_SUGGESTIONS.filter((s) => s.toLowerCase() !== q && (!q || s.toLowerCase().includes(q)));
  const show = open && matches.length > 0;

  const pick = (s: string) => {
    onChange(s);
    onCommit?.(s);
    setOpen(false);
    setActive(-1);
  };

  return (
    <div className={clsx("style-field", className)}>
      <input
        ref={input}
        id={id}
        className={clsx("input", inputClassName)}
        value={value}
        placeholder={placeholder}
        spellCheck={false}
        autoComplete="off"
        role="combobox"
        aria-expanded={show}
        aria-autocomplete="list"
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => {
          setOpen(true);
          onFocus?.();
        }}
        onBlur={() => {
          setOpen(false);
          if (onBlur) onBlur();
          else onCommit?.(value);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" && show) {
            e.preventDefault();
            setActive((a) => (a + 1) % matches.length);
          } else if (e.key === "ArrowUp" && show) {
            e.preventDefault();
            setActive((a) => (a <= 0 ? matches.length - 1 : a - 1));
          } else if (e.key === "Enter" && !(e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            if (show && active >= 0) pick(matches[active]);
            else {
              setOpen(false);
              onCommit?.(value);
            }
          } else if (e.key === "Escape" && show) {
            e.stopPropagation();
            setOpen(false);
          }
        }}
      />
      {show && (
        <div className="style-field__pop" role="listbox">
          {matches.map((s, i) => (
            <button
              key={s}
              type="button"
              role="option"
              aria-selected={i === active}
              className="style-field__opt"
              onMouseDown={(e) => {
                e.preventDefault();
                pick(s);
              }}
              onMouseEnter={() => setActive(i)}
            >
              {s}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
