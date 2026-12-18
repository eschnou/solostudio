import { ArrowRight } from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import type { Aspect } from "@/api/types";
import { useChat } from "@/state/chat";
import { navigate } from "@/state/route";
import { useSystem } from "@/state/system";
import { toast } from "@/state/toasts";
import { Button, Kbd, Segmented, TextArea } from "@/ui";
import { ASPECTS, AspectIcon } from "./AspectIcon";
import { StyleField } from "./StyleField";

const LENGTHS = [15, 30, 45, 60] as const;

const EXAMPLES = [
  "A lighthouse keeper discovers the light has gone out during a storm, and climbs the tower to light it by hand.",
  "A paper boat travels the gutters of a rainy city and reaches the sea at dawn.",
  "An old astronaut tends a garden on the Moon and finds a seedling that should not be there.",
];

/** The kickoff message reads as if the user typed it: the idea, then one compact line. */
export function kickoffMessage(idea: string, duration: number, aspect: Aspect, style: string): string {
  const parts = [`${duration}s`, aspect, style.trim()].filter(Boolean);
  return `${idea.trim()}\n\n${parts.join(" · ")}`;
}

export function Composer() {
  const [idea, setIdea] = useState("");
  const [duration, setDuration] = useState<number>(30);
  const [aspect, setAspect] = useState<Aspect>("16:9");
  const [style, setStyle] = useState("");
  const [busy, setBusy] = useState<"draft" | "empty" | null>(null);
  const [example] = useState(() => EXAMPLES[Math.floor(Math.random() * EXAMPLES.length)]);
  const connected = useSystem((s) => s.connected);
  const llm = useSystem((s) => s.system?.llm);

  const create = async (withAssistant: boolean) => {
    if (busy) return;
    if (withAssistant && !idea.trim()) return;
    setBusy(withAssistant ? "draft" : "empty");
    try {
      const view = await api.createProject({
        idea: idea.trim() || undefined,
        duration_s: duration,
        aspect,
        style: style.trim() || undefined,
        ...(idea.trim() ? {} : { title: "Untitled film" }),
      });
      const id = view.film.id;
      if (withAssistant && llm?.ok !== false) useChat.getState().kickoff(id, kickoffMessage(idea, duration, aspect, style));
      navigate.project(id, "story");
    } catch (err) {
      toast.error(err);
      setBusy(null);
    }
  };

  const canDraft = idea.trim().length > 0 && connected;

  return (
    <section className="home-composer">
      <h1 className="home-composer__title display">What are we making?</h1>
      <div className="home-composer__card">
        <TextArea
          autoFocus
          className="home-composer__idea"
          value={idea}
          minRows={3}
          maxRows={10}
          placeholder={example}
          aria-label="Your idea"
          onChange={(e) => setIdea(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void create(true);
            }
          }}
        />
        <div className="home-composer__controls">
          <div className="home-composer__control">
            <span className="home-composer__label">Length</span>
            <Segmented
              value={String(duration)}
              onChange={(v) => setDuration(Number(v))}
              options={LENGTHS.map((l) => ({ value: String(l), label: `${l}s` }))}
            />
          </div>
          <div className="home-composer__control">
            <span className="home-composer__label">Format</span>
            <Segmented
              value={aspect}
              onChange={setAspect}
              options={ASPECTS.map((a) => ({
                value: a.value,
                title: a.hint,
                label: (
                  <>
                    <AspectIcon aspect={a.value} />
                    <span className="mono home-composer__aspect">{a.label}</span>
                  </>
                ),
              }))}
            />
          </div>
          <div className="home-composer__control home-composer__control--grow">
            <span className="home-composer__label">Style</span>
            <StyleField value={style} onChange={setStyle} inputClassName="home-composer__style" />
          </div>
          <Button
            variant="primary"
            size="lg"
            className="home-composer__go"
            disabled={!canDraft}
            loading={busy === "draft"}
            onClick={() => void create(true)}
            title="Create the film and let the assistant write the storyboard (⌘↵)"
          >
            Draft the film
            {busy !== "draft" && <ArrowRight />}
          </Button>
        </div>
      </div>
      <div className="home-composer__foot">
        <button type="button" className="home-link" disabled={!connected || !!busy} onClick={() => void create(false)}>
          or start with an empty film
        </button>
        <span className="home-composer__hint">
          {connected && llm && !llm.ok ? (
            <>The assistant is offline, so the film will start empty with your idea in the brief.</>
          ) : (
            <>
              <Kbd>⌘</Kbd>
              <Kbd>↵</Kbd> to draft
            </>
          )}
        </span>
      </div>
    </section>
  );
}
