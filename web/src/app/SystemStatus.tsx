import { useEffect, useRef, useState } from "react";
import { useSystem } from "@/state/system";

/** Health of the backend and the four local models. */
export function SystemStatus() {
  const system = useSystem((s) => s.system);
  const connected = useSystem((s) => s.connected);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  const parts = system
    ? ([
        ["Assistant", system.llm],
        ["Images", system.image],
        ["Video", system.video],
        ["Music", system.music],
      ] as const)
    : [];
  const down = !connected || !system;
  const degraded = parts.some(([, h]) => !h.ok);
  const level = down ? "down" : degraded ? "warn" : "ok";
  const label = down ? "Offline" : system.engine === "mock" ? "Mock engine" : degraded ? "Check models" : "Ready";

  return (
    <div className="sys" ref={ref}>
      <button type="button" className="sys__btn" onClick={() => setOpen(!open)} title="Model status">
        <span className="sys__dot" data-level={level} />
        {label}
      </button>
      {open && (
        <div className="sys__pop">
          {down ? (
            <div className="muted">SoloStudio's backend is not reachable. Start it with <span className="mono">solostudio serve</span>.</div>
          ) : (
            <>
              {parts.map(([name, h]) => (
                <div className="sys__row" key={name}>
                  <span className="sys__dot" data-level={h.ok ? "ok" : "down"} />
                  <span className="sys__name">{name}</span>
                  <span className="sys__detail">{h.detail || (h.ok ? "Ready" : "Not available")}</span>
                </div>
              ))}
              <div className="sys__foot selectable">
                {system.engine === "mock" ? "Mock engine: placeholders instead of real renders. " : ""}
                Films are kept in {system.home}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
