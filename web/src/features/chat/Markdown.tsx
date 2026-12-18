import type { ReactNode } from "react";

/**
 * Light markdown for the assistant's prose: paragraphs, **bold**, *italics*,
 * `code`, bullet and numbered lists; headings render as bold lines. Everything
 * else is plain text (React escapes it).
 */

const INLINE = /(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\s\n][^*\n]*\*|_[^_\s\n][^_\n]*_)/g;

function inline(text: string, key = ""): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of text.matchAll(INLINE)) {
    const tok = m[0];
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    const k = `${key}-${i++}`;
    if (tok.startsWith("`")) out.push(<code key={k}>{tok.slice(1, -1)}</code>);
    else if (tok.startsWith("**") || tok.startsWith("__")) out.push(<strong key={k}>{inline(tok.slice(2, -2), k)}</strong>);
    else out.push(<em key={k}>{tok.slice(1, -1)}</em>);
    last = at + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

type Block = { kind: "p"; lines: string[] } | { kind: "ul" | "ol"; items: string[]; start: number } | { kind: "h"; text: string };

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBER = /^\s*(\d+)[.)]\s+(.*)$/;
const HEADING = /^\s*#{1,6}\s+(.*)$/;

function blocks(src: string): Block[] {
  const out: Block[] = [];
  let cur = null as Block | null;
  const flush = () => {
    if (cur) out.push(cur);
    cur = null;
  };
  for (const raw of src.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flush();
      continue;
    }
    let m: RegExpMatchArray | null;
    if ((m = line.match(HEADING))) {
      flush();
      out.push({ kind: "h", text: m[1] });
    } else if ((m = line.match(BULLET))) {
      if (cur?.kind !== "ul") {
        flush();
        cur = { kind: "ul", items: [], start: 1 };
      }
      (cur as { items: string[] }).items.push(m[1]);
    } else if ((m = line.match(NUMBER))) {
      if (cur?.kind !== "ol") {
        flush();
        cur = { kind: "ol", items: [], start: Number(m[1]) || 1 };
      }
      (cur as { items: string[] }).items.push(m[2]);
    } else if ((cur?.kind === "ul" || cur?.kind === "ol") && /^\s{2,}/.test(raw)) {
      // continuation of a list item
      const items = (cur as { items: string[] }).items;
      items[items.length - 1] += ` ${line.trim()}`;
    } else {
      if (cur?.kind !== "p") {
        flush();
        cur = { kind: "p", lines: [] };
      }
      (cur as { lines: string[] }).lines.push(line);
    }
  }
  flush();
  return out;
}

export function Markdown({ text, className }: { text: string; className?: string }) {
  return (
    <div className={className}>
      {blocks(text).map((b, i) => {
        const k = String(i);
        if (b.kind === "h") return <p key={k} className="md-h">{inline(b.text, k)}</p>;
        if (b.kind === "p")
          return (
            <p key={k}>
              {b.lines.map((l, j) => (
                <span key={j}>
                  {j > 0 && <br />}
                  {inline(l, `${k}.${j}`)}
                </span>
              ))}
            </p>
          );
        const items = b.items.map((it, j) => <li key={j}>{inline(it, `${k}.${j}`)}</li>);
        return b.kind === "ul" ? (
          <ul key={k}>{items}</ul>
        ) : (
          <ol key={k} start={b.start}>
            {items}
          </ol>
        );
      })}
    </div>
  );
}
