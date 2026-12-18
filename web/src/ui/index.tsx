/**
 * UI primitives. Import from "@/ui". Styles: ui.css (tokens in styles/tokens.css).
 *
 * Text editing convention: fields bound to the film use `useDraft` (or the
 * `DraftInput` / `DraftTextArea` wrappers): the user types into local state and
 * the value is committed as ONE op on blur / Enter / after a pause, while changes
 * arriving from the server (assistant edits, undo) replace the text unless the
 * field is being edited.
 */
import clsx from "clsx";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import {
  type ButtonHTMLAttributes,
  type CSSProperties,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useToasts } from "@/state/toasts";
import "./ui.css";

// ── Button ───────────────────────────────────────────────────────────

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "secondary" | "primary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
  icon?: ReactNode;
  loading?: boolean;
  block?: boolean;
}

export function Button({ variant = "secondary", size = "md", icon, loading, block, className, children, ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      {...rest}
      disabled={rest.disabled || loading}
      className={clsx(
        "btn",
        variant !== "secondary" && `btn--${variant}`,
        size !== "md" && `btn--${size}`,
        block && "btn--block",
        className,
      )}
    >
      {loading ? <span className="spinner" /> : icon}
      {children}
    </button>
  );
}

interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  /** Accessible name; also the tooltip. */
  label: string;
  size?: "sm" | "md" | "lg";
  active?: boolean;
}

export function IconButton({ label, size = "md", active, className, children, ...rest }: IconButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      {...rest}
      className={clsx("icon-btn", size !== "md" && `icon-btn--${size}`, active && "icon-btn--active", className)}
    >
      {children}
    </button>
  );
}

// ── Fields ───────────────────────────────────────────────────────────

export function Field({ label, hint, children, className }: { label: ReactNode; hint?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={clsx("field", className)}>
      <span className="field__label">
        <span>{label}</span>
        {hint != null && <span className="field__hint">{hint}</span>}
      </span>
      {children}
    </label>
  );
}

/**
 * Local editing state for a value owned by the server.
 * Returns props to spread on an input/textarea.
 */
export function useDraft(value: string, onCommit: (next: string) => void, opts: { delay?: number } = {}) {
  const { delay = 900 } = opts;
  const [text, setText] = useState(value);
  const focused = useRef(false);
  const committed = useRef(value);
  const latest = useRef(text);
  const timer = useRef<number | undefined>(undefined);
  const commitRef = useRef(onCommit);
  commitRef.current = onCommit;
  latest.current = text;

  // Server changed the value: adopt it unless the user is typing here.
  useEffect(() => {
    committed.current = value;
    if (!focused.current) setText(value);
  }, [value]);

  const flush = useCallback(() => {
    window.clearTimeout(timer.current);
    if (latest.current !== committed.current) {
      committed.current = latest.current;
      commitRef.current(latest.current);
    }
  }, []);

  // Commit pending edits when the field unmounts (e.g. selecting another shot).
  useEffect(() => flush, [flush]);

  return {
    value: text,
    onChange: (e: { target: { value: string } }) => {
      setText(e.target.value);
      latest.current = e.target.value;
      window.clearTimeout(timer.current);
      if (delay > 0) timer.current = window.setTimeout(flush, delay);
    },
    onFocus: () => {
      focused.current = true;
    },
    onBlur: () => {
      focused.current = false;
      flush();
    },
    flush,
    reset: () => {
      window.clearTimeout(timer.current);
      latest.current = committed.current;
      setText(committed.current);
    },
  };
}

interface DraftInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> {
  value: string;
  onCommit: (next: string) => void;
  quiet?: boolean;
}

/** Single-line text bound to the film. Enter commits, Escape reverts. */
export function DraftInput({ value, onCommit, quiet, className, ...rest }: DraftInputProps) {
  const draft = useDraft(value, onCommit, { delay: 0 });
  return (
    <input
      type="text"
      spellCheck={false}
      {...rest}
      className={clsx("input", quiet && "input--quiet", className)}
      value={draft.value}
      onChange={draft.onChange}
      onFocus={draft.onFocus}
      onBlur={draft.onBlur}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") {
          draft.reset();
          requestAnimationFrame(() => (e.target as HTMLInputElement).blur());
        }
        rest.onKeyDown?.(e);
      }}
    />
  );
}

interface TextAreaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  quiet?: boolean;
  minRows?: number;
  maxRows?: number;
}

/** Auto-growing textarea. */
export function TextArea({ quiet, minRows = 2, maxRows = 14, className, style, ...rest }: TextAreaProps) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const cs = getComputedStyle(el);
    const line = parseFloat(cs.lineHeight) || 19;
    const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) + 2;
    el.style.height = "auto";
    const h = Math.min(Math.max(el.scrollHeight + 2, minRows * line + pad), maxRows * line + pad);
    el.style.height = `${h}px`;
    el.style.overflowY = el.scrollHeight + 2 > h ? "auto" : "hidden";
  }, [rest.value, minRows, maxRows]);
  return <textarea ref={ref} rows={minRows} {...rest} style={style} className={clsx("textarea", quiet && "textarea--quiet", className)} />;
}

interface DraftTextAreaProps extends Omit<TextAreaProps, "value" | "onChange"> {
  value: string;
  onCommit: (next: string) => void;
}

/** Multi-line text bound to the film. Commits after a pause and on blur; ⌘↵ commits now. */
export function DraftTextArea({ value, onCommit, ...rest }: DraftTextAreaProps) {
  const draft = useDraft(value, onCommit);
  return (
    <TextArea
      {...rest}
      value={draft.value}
      onChange={draft.onChange}
      onFocus={draft.onFocus}
      onBlur={draft.onBlur}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) draft.flush();
        if (e.key === "Escape") {
          draft.reset();
          requestAnimationFrame(() => (e.target as HTMLTextAreaElement).blur());
        }
        rest.onKeyDown?.(e);
      }}
    />
  );
}

// ── Segmented ────────────────────────────────────────────────────────

export interface SegmentedOption<T extends string> {
  value: T;
  label: ReactNode;
  title?: string;
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  block,
  className,
}: {
  value: T;
  options: SegmentedOption<T>[];
  onChange: (value: T) => void;
  block?: boolean;
  className?: string;
}) {
  return (
    <div className={clsx("segmented", block && "segmented--block", className)} role="group">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className="segmented__item"
          aria-pressed={o.value === value}
          title={o.title}
          onClick={() => o.value !== value && onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ── Slider ───────────────────────────────────────────────────────────

/**
 * Range slider. `onChange` fires while dragging (use it for live preview),
 * `onCommit` once on release (use it to write the film).
 */
export function Slider({
  value,
  min = 0,
  max = 1,
  step = 0.01,
  onChange,
  onCommit,
  format,
  disabled,
}: {
  value: number;
  min?: number;
  max?: number;
  step?: number;
  onChange?: (value: number) => void;
  onCommit?: (value: number) => void;
  format?: (value: number) => string;
  disabled?: boolean;
}) {
  const [live, setLive] = useState<number | null>(null);
  const shown = live ?? value;
  const fill = ((shown - min) / (max - min)) * 100;
  return (
    <div className="slider">
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={shown}
        disabled={disabled}
        style={{ "--fill": `${fill}%` } as CSSProperties}
        onChange={(e) => {
          const v = Number(e.target.value);
          setLive(v);
          onChange?.(v);
        }}
        onPointerUp={() => {
          if (live != null) onCommit?.(live);
          setLive(null);
        }}
        onKeyUp={() => {
          if (live != null) onCommit?.(live);
          setLive(null);
        }}
      />
      {format && <span className="slider__value mono">{format(shown)}</span>}
    </div>
  );
}

// ── Small things ─────────────────────────────────────────────────────

export function Badge({ tone, children, className, title }: { tone?: "accent" | "ok" | "stale" | "danger"; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={clsx("badge", tone && `badge--${tone}`, className)}>
      {children}
    </span>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <span className={clsx("spinner", className)} role="status" aria-label="Working" />;
}

/** Determinate when `value` (0..1) is given, indeterminate otherwise. */
export function Progress({ value, className }: { value?: number | null; className?: string }) {
  const indeterminate = value == null || value <= 0;
  return (
    <div className={clsx("progress", indeterminate && "progress--indeterminate", className)}>
      <div className="progress__bar" style={{ width: `${Math.round((value ?? 0) * 100)}%` }} />
    </div>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

export function EmptyState({ icon, title, children, action }: { icon?: ReactNode; title: ReactNode; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      {icon && <div className="empty__icon">{icon}</div>}
      <div className="empty__title">{title}</div>
      {children && <div className="empty__text">{children}</div>}
      {action}
    </div>
  );
}

// ── Modal ────────────────────────────────────────────────────────────

export function Modal({
  title,
  onClose,
  children,
  footer,
  width,
}: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  width?: number;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return createPortal(
    <div className="modal__backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" style={width ? ({ "--modal-w": `${width}px` } as CSSProperties) : undefined}>
        <div className="modal__head">
          <div className="modal__title">{title}</div>
          <IconButton label="Close" onClick={onClose}>
            <X />
          </IconButton>
        </div>
        <div className="modal__body">{children}</div>
        {footer && <div className="modal__foot">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/** Ask before something destructive. */
export function ConfirmModal({
  title,
  children,
  confirmLabel = "Delete",
  onConfirm,
  onClose,
}: {
  title: ReactNode;
  children?: ReactNode;
  confirmLabel?: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Modal
      title={title}
      onClose={onClose}
      width={420}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="danger"
            autoFocus
            onClick={() => {
              onConfirm();
              onClose();
            }}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="muted" style={{ lineHeight: 1.55 }}>
        {children}
      </div>
    </Modal>
  );
}

// ── Menu ─────────────────────────────────────────────────────────────

export type MenuItem =
  | { label: string; icon?: ReactNode; hint?: string; danger?: boolean; disabled?: boolean; onSelect: () => void }
  | "separator";

/**
 * Popover menu anchored to its trigger.
 *   <Menu items={[…]}>{(open) => <IconButton label="More" onClick={open}>…</IconButton>}</Menu>
 */
export function Menu({ items, children, align = "start" }: { items: MenuItem[]; children: (open: (e: React.MouseEvent) => void) => ReactNode; align?: "start" | "end" }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    if (!pos || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    let { x, y } = pos;
    if (align === "end") x -= r.width;
    x = Math.max(8, Math.min(x, window.innerWidth - r.width - 8));
    if (y + r.height > window.innerHeight - 8) y = Math.max(8, y - r.height - 36);
    ref.current.style.left = `${x}px`;
    ref.current.style.top = `${y}px`;
    ref.current.style.visibility = "visible";
  }, [pos, align]);

  useEffect(() => {
    if (!pos) return;
    const close = () => setPos(null);
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && close();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    window.addEventListener("mousedown", onDown, true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("blur", close);
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("mousedown", onDown, true);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", close);
      window.removeEventListener("resize", close);
    };
  }, [pos]);

  const open = (e: React.MouseEvent) => {
    e.stopPropagation();
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setPos(pos ? null : { x: align === "end" ? r.right : r.left, y: r.bottom + 4 });
  };

  return (
    <>
      {children(open)}
      {pos &&
        createPortal(
          <div ref={ref} className="menu" role="menu" style={{ visibility: "hidden" }}>
            {items.map((item, i) =>
              item === "separator" ? (
                <div key={i} className="menu__sep" />
              ) : (
                <button
                  key={i}
                  type="button"
                  role="menuitem"
                  disabled={item.disabled}
                  className={clsx("menu__item", item.danger && "menu__item--danger")}
                  onClick={() => {
                    setPos(null);
                    item.onSelect();
                  }}
                >
                  {item.icon}
                  <span>{item.label}</span>
                  {item.hint && <span className="menu__hint">{item.hint}</span>}
                </button>
              ),
            )}
          </div>,
          document.body,
        )}
    </>
  );
}

// ── Toasts ───────────────────────────────────────────────────────────

export function Toaster() {
  const toasts = useToasts((s) => s.toasts);
  const dismiss = useToasts((s) => s.dismiss);
  return createPortal(
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={clsx("toast", `toast--${t.kind}`)} onClick={() => dismiss(t.id)}>
          {t.kind === "error" ? <AlertCircle /> : t.kind === "ok" ? <CheckCircle2 /> : <Info />}
          <span className="selectable">{t.text}</span>
        </div>
      ))}
    </div>,
    document.body,
  );
}

// ── Resize handle ────────────────────────────────────────────────────

/**
 * Drag handle between two regions. `onResize` receives the pointer delta in px
 * since the drag started (positive = right / down) together with the start size.
 */
export function ResizeHandle({ axis, size, onResize }: { axis: "x" | "y"; size: number; onResize: (next: number) => void }) {
  const [dragging, setDragging] = useState(false);
  return (
    <div
      className={clsx("resize-handle", `resize-handle--${axis}`)}
      data-dragging={dragging}
      onPointerDown={(e) => {
        e.preventDefault();
        const start = axis === "x" ? e.clientX : e.clientY;
        const startSize = size;
        setDragging(true);
        const move = (ev: PointerEvent) => onResize(startSize - ((axis === "x" ? ev.clientX : ev.clientY) - start));
        const up = () => {
          setDragging(false);
          window.removeEventListener("pointermove", move);
          window.removeEventListener("pointerup", up);
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
      }}
    />
  );
}
