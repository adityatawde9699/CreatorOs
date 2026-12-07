import type { ChunkOut } from "@/lib/api/types";
import { formatPages } from "@/lib/format";

import { Highlight } from "./Highlight";

/** One evidence passage: where it is (section, pages) and its exact text. */
export function Passage({
  chunk,
  query = "",
  source,
}: {
  chunk: ChunkOut;
  query?: string;
  source?: string;
}) {
  const pages = formatPages(chunk.page_start, chunk.page_end);
  return (
    <div className="passage">
      <div className="passage-meta">
        {source ? <span className="passage-source">{source}</span> : null}
        {chunk.section_path ? <span>{chunk.section_path}</span> : null}
        {pages ? <span>{pages}</span> : null}
        {chunk.kind === "table" ? <span className="badge">table</span> : null}
      </div>
      <div className={chunk.kind === "table" ? "passage-text mono" : "passage-text"}>
        <Highlight text={chunk.text} query={query} />
      </div>
    </div>
  );
}
