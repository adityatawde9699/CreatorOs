"use client";

import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { Notice, PageHeader } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { FileOut, ProfileFieldOut, ProfileOut } from "@/lib/api/types";
import { must, useLoad } from "@/lib/useLoad";

type Provenance = "user_provided" | "observed" | "measured" | "hypothesis";

const PROVENANCE: Record<Provenance, { label: string; tone: string }> = {
  user_provided: { label: "Stated by you", tone: "badge-ok" },
  hypothesis: { label: "Guess, not checked", tone: "badge-warn" },
  observed: { label: "Seen in your content", tone: "badge-info" },
  measured: { label: "Measured", tone: "badge-info" },
};

type Draft = { text: string; provenance: Provenance; note: string };

const LIST_KINDS = new Set(["list", "colours", "choices"]);

function toText(f: ProfileFieldOut): string {
  const v: unknown = f.attribute?.value;
  if (Array.isArray(v)) return f.kind === "choices" ? v.join("\n") : v.join("\n");
  return typeof v === "string" ? v : "";
}

function initial(f: ProfileFieldOut): Draft {
  return {
    text: toText(f),
    provenance: (f.attribute?.provenance as Provenance | undefined) ?? "user_provided",
    note: f.attribute?.note ?? "",
  };
}

function lines(text: string): string[] {
  return text
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
}

function FieldInput({
  f,
  draft,
  images,
  onChange,
}: {
  f: ProfileFieldOut;
  draft: Draft;
  images: FileOut[];
  onChange: (text: string) => void;
}) {
  const id = `field-${f.key}`;
  if (f.kind === "long_text")
    return <textarea id={id} rows={3} maxLength={f.max_chars} value={draft.text} onChange={(e) => onChange(e.target.value)} />;
  if (f.kind === "choice")
    return (
      <select id={id} value={draft.text} onChange={(e) => onChange(e.target.value)}>
        <option value="">Not set</option>
        {f.choices.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
    );
  if (f.kind === "choices") {
    const picked = new Set(lines(draft.text));
    return (
      <div className="row profile-choices" role="group" aria-labelledby={`${id}-label`}>
        {f.choices.map((c) => (
          <label key={c} className="check">
            <input
              type="checkbox"
              checked={picked.has(c)}
              onChange={(e) => {
                const next = f.choices.filter((x) => (x === c ? e.target.checked : picked.has(x)));
                onChange(next.join("\n"));
              }}
            />
            {c}
          </label>
        ))}
      </div>
    );
  }
  if (f.kind === "image")
    return images.length ? (
      <select id={id} value={draft.text} onChange={(e) => onChange(e.target.value)}>
        <option value="">Not set</option>
        {images.map((img) => (
          <option key={img.id} value={img.id}>
            {img.filename}
          </option>
        ))}
      </select>
    ) : (
      <p className="subtle">No checked images yet. Upload one under Files (purpose: image).</p>
    );
  if (LIST_KINDS.has(f.kind))
    return (
      <>
        <textarea
          id={id}
          rows={Math.min(6, Math.max(2, lines(draft.text).length + 1))}
          value={draft.text}
          onChange={(e) => onChange(e.target.value)}
          placeholder={f.kind === "colours" ? "#1A2B3C" : "One per line"}
        />
        {f.kind === "colours" ? (
          <div className="row" aria-hidden>
            {lines(draft.text)
              .filter((c) => /^#[0-9a-fA-F]{6}$/.test(c))
              .map((c) => (
                <span key={c} className="swatch" style={{ background: c }} title={c} />
              ))}
          </div>
        ) : null}
      </>
    );
  return <input id={id} type="text" maxLength={f.max_chars} value={draft.text} onChange={(e) => onChange(e.target.value)} />;
}

function ProfileCard({
  profile,
  images,
  canWrite,
  onSaved,
}: {
  profile: ProfileOut;
  images: FileOut[];
  canWrite: boolean;
  onSaved: () => Promise<void>;
}) {
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const dirty = Object.keys(drafts).length > 0;

  function edit(f: ProfileFieldOut, patch: Partial<Draft>) {
    setSaved(false);
    setDrafts((d) => {
      const base = d[f.key] ?? initial(f);
      // Editing a measured or observed value makes it your own statement.
      const provenance =
        patch.provenance ?? (base.provenance === "measured" || base.provenance === "observed" ? "user_provided" : base.provenance);
      return { ...d, [f.key]: { ...base, ...patch, provenance } };
    });
  }

  async function save() {
    setBusy(true);
    setError(null);
    const attributes: Record<string, { value: string | string[]; provenance: "user_provided" | "hypothesis"; note: string | null } | null> = {};
    for (const f of profile.fields) {
      const d = drafts[f.key];
      if (!d) continue;
      const empty = LIST_KINDS.has(f.kind) ? lines(d.text).length === 0 : d.text.trim() === "";
      if (empty) {
        if (f.attribute) attributes[f.key] = null;
        continue;
      }
      attributes[f.key] = {
        value: LIST_KINDS.has(f.kind) ? lines(d.text) : d.text,
        provenance: d.provenance === "hypothesis" ? "hypothesis" : "user_provided",
        note: d.note.trim() || null,
      };
    }
    if (Object.keys(attributes).length) {
      const { error: err } = await api.PUT("/profiles", { body: { profile: profile.id, attributes } });
      if (err) {
        setError(errorMessage(err, "Could not save."));
        setBusy(false);
        return;
      }
      await onSaved();
    }
    setDrafts({});
    setSaved(true);
    setBusy(false);
  }

  return (
    <section className="card" aria-labelledby={`profile-${profile.id}`}>
      <div className="card-header">
        <div>
          <h2 id={`profile-${profile.id}`}>{profile.name}</h2>
          <p className="muted">{profile.help}</p>
        </div>
      </div>
      <fieldset className="profile-fields" disabled={busy || !canWrite}>
        {profile.fields.map((f) => {
          const d = drafts[f.key] ?? initial(f);
          const a = f.attribute;
          const shown = (drafts[f.key]?.provenance ?? a?.provenance) as Provenance | undefined;
          return (
            <div key={f.key} className="field profile-field">
              <div className="row profile-field-head">
                <label id={`field-${f.key}-label`} htmlFor={`field-${f.key}`}>
                  {f.label}
                </label>
                {a || drafts[f.key] ? (
                  shown ? <span className={`badge ${PROVENANCE[shown].tone}`}>{PROVENANCE[shown].label}</span> : null
                ) : null}
              </div>
              {f.help ? <span className="hint">{f.help}</span> : null}
              <FieldInput f={f} draft={d} images={images} onChange={(text) => edit(f, { text })} />
              {(a || drafts[f.key]) && d.text.trim() ? (
                <div className="row profile-meta">
                  {d.provenance === "measured" || d.provenance === "observed" ? null : (
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={d.provenance === "hypothesis"}
                        onChange={(e) => edit(f, { provenance: e.target.checked ? "hypothesis" : "user_provided" })}
                      />
                      This is a guess
                    </label>
                  )}
                  <input
                    type="text"
                    aria-label={`${f.label}: where this comes from`}
                    placeholder="Where this comes from (optional)"
                    maxLength={300}
                    value={d.note}
                    onChange={(e) => edit(f, { note: e.target.value })}
                  />
                </div>
              ) : null}
            </div>
          );
        })}
      </fieldset>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {canWrite ? (
        <div className="row" style={{ marginTop: 14 }}>
          <button type="button" className="btn btn-primary" disabled={!dirty || busy} onClick={() => void save()}>
            Save {profile.name.toLowerCase()} profile
          </button>
          {dirty ? (
            <button type="button" className="btn" disabled={busy} onClick={() => setDrafts({})}>
              Discard changes
            </button>
          ) : saved ? (
            <span className="subtle">Saved.</span>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

export function ProfilesView() {
  const { canWrite } = useAuth();
  const profiles = useLoad(async () => must(await api.GET("/profiles"), "profiles"), "profiles");
  const images = useLoad(
    async () => must(await api.GET("/files", { params: { query: { purpose: "image" } } }), "images"),
    "profile-images",
  );
  const checked = (images.data ?? []).filter((f) => f.status === "verified");

  return (
    <div className="stack">
      <PageHeader
        title="Profile"
        description="Who you are, how your brand looks and who watches. Each value shows where it came from: stated by you, a guess, or measured from your data. Guesses are never shown as facts."
      />
      {profiles.error ? <Notice tone="error">{profiles.error}</Notice> : null}
      {profiles.data?.profiles.map((p) => (
        <ProfileCard key={p.id} profile={p} images={checked} canWrite={canWrite} onSaved={profiles.reload} />
      ))}
    </div>
  );
}
