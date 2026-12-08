import type { ChunkOut } from "@/lib/api/types";
import { formatPages } from "@/lib/format";

/** A passage with one span marked: the exact text a claim quotes (absolute offsets). */
export function QuotedPassage({
  chunk,
  start,
  end,
}: {
  chunk: ChunkOut;
  start: number | null;
  end: number | null;
}) {
  const pages = formatPages(chunk.page_start, chunk.page_end);
  const from = start === null ? -1 : start - chunk.start_char;
  const to = end === null ? -1 : end - chunk.start_char;
  const marked = from >= 0 && to > from && to <= chunk.text.length;
  return (
    <div className="passage">
      <div className="passage-meta">
        {chunk.section_path ? <span>{chunk.section_path}</span> : null}
        {pages ? <span>{pages}</span> : null}
        {chunk.kind === "table" ? <span className="badge">table</span> : null}
      </div>
      <div className={chunk.kind === "table" ? "passage-text mono" : "passage-text"}>
        {marked ? (
          <>
            <span className="passage-context">{chunk.text.slice(0, from)}</span>
            <mark>{chunk.text.slice(from, to)}</mark>
            <span className="passage-context">{chunk.text.slice(to)}</span>
          </>
        ) : (
          chunk.text
        )}
      </div>
    </div>
  );
}
