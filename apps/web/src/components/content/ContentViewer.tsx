"use client";

import { useState } from "react";

import { Notice } from "@/components/ui";
import type { ContentOut, ProjectClaimOut } from "@/lib/api/content-types";
import { PROBLEM_LABEL, splitMarkers } from "@/lib/content";
import { formatInt } from "@/lib/format";

/** Generated text with each [C3] marker linked to the claim, its quote and page. */
export function ContentViewer({ item, claims }: { item: ContentOut; claims: ProjectClaimOut[] }) {
  const byNumber = new Map(claims.map((c) => [c.number, c]));
  const [open, setOpen] = useState<number | null>(null);
  const selected = open === null ? null : byNumber.get(open);
  const [lo, hi] = [item.min_words, item.max_words];

  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="subtle">
        {formatInt(item.word_count ?? 0)} words (target {formatInt(lo)}–{formatInt(hi)}) ·{" "}
        {formatInt(item.citation_count)} claims cited · {item.provider} {item.model} ·{" "}
        {item.prompt_ref?.split(":")[0]}
      </div>
      {item.problems.length ? (
        <Notice tone="warn">
          <strong>Checks found {formatInt(item.problems.length)} problem(s):</strong>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
            {item.problems.map((p, i) => (
              <li key={i}>
                {PROBLEM_LABEL[p.kind] ?? p.kind}
                {p.marker ? ` (${p.marker})` : ""}
                {p.text ? `: “${p.text}”` : ""}
              </li>
            ))}
          </ul>
        </Notice>
      ) : (
        <Notice tone="ok">Every citation is in the plan, and every number appears in a cited claim.</Notice>
      )}
      <div className="claims-grid">
        <article className="generated" aria-label={`${item.format_name}, version ${item.version}`}>
          {(item.body ?? "").split(/\n{2,}|\n(?=#)/).map((block, i) => (
            <Block key={i} text={block} known={byNumber} onCite={setOpen} />
          ))}
        </article>
        <aside className="claim-evidence card" aria-label="Cited claim">
          {selected ? (
            <div className="stack" style={{ gap: 8 }}>
              <div style={{ fontWeight: 600 }}>
                C{selected.number} · {selected.claim_type}
              </div>
              <div>{selected.statement}</div>
              <blockquote className="claim-quote claim-quote-ok">{selected.quote}</blockquote>
              <div className="subtle">
                {selected.document_title}
                {selected.page ? `, p. ${selected.page}` : ""}
              </div>
            </div>
          ) : open !== null ? (
            <Notice tone="warn">C{open} is not one of this project&apos;s claims.</Notice>
          ) : (
            <p className="muted">Select a citation to see the claim and its source quote.</p>
          )}
        </aside>
      </div>
    </div>
  );
}

function Block({
  text,
  known,
  onCite,
}: {
  text: string;
  known: Map<number, ProjectClaimOut>;
  onCite: (n: number) => void;
}) {
  const heading = /^(#{1,6})\s+([\s\S]*)$/.exec(text.trim());
  const content = heading ? heading[2] : text.trim();
  if (!content) return null;
  const parts = splitMarkers(content).map((part, i) =>
    typeof part === "string" ? (
      <span key={i}>{part}</span>
    ) : (
      <span key={i} className="cite">
        [
        {part.map((n, j) => (
          <span key={n}>
            {j ? ", " : ""}
            <button
              type="button"
              className={known.has(n) ? "cite-link" : "cite-link cite-unknown"}
              onClick={() => onCite(n)}
              aria-label={`Show claim C${n}`}
            >
              C{n}
            </button>
          </span>
        ))}
        ]
      </span>
    ),
  );
  if (!heading) return <p style={{ whiteSpace: "pre-wrap" }}>{parts}</p>;
  const level = Math.min(heading[1].length + 1, 6);
  const Tag = `h${level}` as "h2";
  return <Tag style={{ fontSize: level <= 2 ? "1.2rem" : "1.05rem" }}>{parts}</Tag>;
}
