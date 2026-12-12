"use client";

import { useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { ConfirmDialog, Empty, Notice, PageHeader, Progress } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { AISettingsOut, ProviderConfigOut, ProviderOut } from "@/lib/api/types";
import { formatInt, formatUsd } from "@/lib/format";
import { TERMINAL, useJobStream } from "@/lib/jobs";
import { must, useLoad } from "@/lib/useLoad";

const CAPABILITY_LABEL: Record<string, string> = {
  llm: "Language model",
  embedding: "Embeddings",
  transcription: "Transcription",
};
const CAPABILITIES = ["llm", "embedding", "transcription"] as const;

export function ProvidersView() {
  const { isOwner } = useAuth();
  const settings = useLoad(async () => must(await api.GET("/providers/settings"), "AI settings"), "settings");
  const catalog = useLoad(async () => must(await api.GET("/providers/catalog"), "provider list"), "catalog");
  const configs = useLoad(async () => must(await api.GET("/providers/configs"), "providers"), "configs");
  const byId = new Map((catalog.data ?? []).map((p) => [p.id, p]));

  return (
    <div className="stack">
      <PageHeader
        title="AI providers"
        description="Which AI services this workspace may use, with whose keys, and how much it may spend."
      />
      {!isOwner ? <Notice tone="info">Only workspace owners can change these settings.</Notice> : null}
      {settings.error ? <Notice tone="error">{settings.error}</Notice> : null}
      {settings.data ? <AISettingsCard settings={settings.data} canEdit={isOwner} onSaved={settings.reload} /> : null}

      <section className="card" aria-labelledby="configs-heading">
        <div className="card-header">
          <h2 id="configs-heading">Configured providers</h2>
          <span className="subtle">The default for each capability is used by AI features.</span>
        </div>
        {configs.error ? <Notice tone="error">{configs.error}</Notice> : null}
        {configs.data && configs.data.length > 0 ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Provider</th>
                  <th scope="col">Model</th>
                  <th scope="col">Key</th>
                  <th scope="col">Check</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {configs.data.map((cfg) => (
                  <ConfigRow
                    key={cfg.id}
                    config={cfg}
                    spec={byId.get(cfg.provider)}
                    canEdit={isOwner}
                    onChanged={async () => {
                      await configs.reload();
                      await settings.reload();
                    }}
                  />
                ))}
              </tbody>
            </table>
          </div>
        ) : configs.loading ? (
          <p className="muted">Loading…</p>
        ) : (
          <Empty>No providers yet. Add one below to use AI features.</Empty>
        )}
      </section>

      {isOwner && catalog.data ? <AddProviderForm catalog={catalog.data} onAdded={configs.reload} /> : null}
    </div>
  );
}

function AISettingsCard({
  settings,
  canEdit,
  onSaved,
}: {
  settings: AISettingsOut;
  canEdit: boolean;
  onSaved: () => Promise<void>;
}) {
  const [confirmEnable, setConfirmEnable] = useState(false);
  const [budget, setBudget] = useState(settings.monthly_ai_budget_usd ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  async function save(body: { ai_enabled?: boolean; monthly_ai_budget_usd?: string; clear_budget?: boolean }) {
    setBusy(true);
    setMessage(null);
    const { data, error } = await api.PATCH("/providers/settings", { body });
    setBusy(false);
    if (!data) {
      setMessage({ tone: "error", text: errorMessage(error, "Could not save.") });
      return;
    }
    setBudget(data.monthly_ai_budget_usd ?? "");
    setMessage({ tone: "ok", text: "Saved." });
    await onSaved();
  }

  return (
    <section className="card" aria-labelledby="ai-heading">
      <div className="card-header">
        <h2 id="ai-heading">AI features</h2>
        <span className={`badge ${settings.ai_enabled ? "badge-ok" : ""}`}>{settings.ai_enabled ? "On" : "Off"}</span>
      </div>
      <div className="stack" style={{ gap: 16 }}>
        <p className="muted">
          When on, features in this workspace can send your content to the providers configured below. Those providers
          bill for each call. Nothing is sent while AI is off.
        </p>
        {canEdit ? (
          <div className="row">
            {settings.ai_enabled ? (
              <button type="button" className="btn" disabled={busy} onClick={() => save({ ai_enabled: false })}>
                Turn AI off
              </button>
            ) : (
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => setConfirmEnable(true)}>
                Turn AI on…
              </button>
            )}
          </div>
        ) : null}
        <form
          method="post"
          className="row"
          style={{ alignItems: "flex-end" }}
          onSubmit={(e) => {
            e.preventDefault();
            void save({ monthly_ai_budget_usd: String(budget) });
          }}
        >
          <div className="field">
            <label htmlFor="budget">Monthly AI budget (USD)</label>
            <input
              id="budget"
              type="number"
              min="0"
              step="0.01"
              inputMode="decimal"
              value={budget}
              disabled={!canEdit}
              onChange={(e) => setBudget(e.target.value)}
              placeholder="No limit"
              aria-describedby="budget-hint"
            />
          </div>
          {canEdit ? (
            <>
              <button type="submit" className="btn" disabled={busy || budget === ""}>
                Save limit
              </button>
              {settings.monthly_ai_budget_usd !== null ? (
                <button
                  type="button"
                  className="btn btn-ghost"
                  disabled={busy}
                  onClick={() => save({ clear_budget: true })}
                >
                  Remove limit
                </button>
              ) : null}
            </>
          ) : null}
        </form>
        <p id="budget-hint" className="subtle">
          Estimated spend this month: <strong>{formatUsd(settings.month_to_date_cost_usd)}</strong>
          {settings.monthly_ai_budget_usd !== null ? ` of ${formatUsd(settings.monthly_ai_budget_usd)}` : ""}. Calls
          that could exceed the limit are refused before they are made. With a limit set, models without a known price
          can’t be used.
        </p>
        {message ? <Notice tone={message.tone}>{message.text}</Notice> : null}
      </div>
      <ConfirmDialog
        open={confirmEnable}
        title="Turn on AI features?"
        confirmLabel="Turn on"
        busy={busy}
        onConfirm={async () => {
          await save({ ai_enabled: true });
          setConfirmEnable(false);
        }}
        onClose={() => setConfirmEnable(false)}
      >
        Content you use with AI features (documents, transcripts, drafts) will be sent to the provider you configure,
        under that provider’s terms, and each call is billed to the key used. You can turn this off at any time.
      </ConfirmDialog>
    </section>
  );
}

function ConfigRow({
  config,
  spec,
  canEdit,
  onChanged,
}: {
  config: ProviderConfigOut;
  spec: ProviderOut | undefined;
  canEdit: boolean;
  onChanged: () => Promise<void>;
}) {
  const [testJob, setTestJob] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [newKey, setNewKey] = useState<string | null>(null);
  const job = useJobStream(testJob);
  const path = { params: { path: { config_id: config.id } } };

  async function patch(body: { enabled?: boolean; is_default?: boolean; api_key?: string; clear_api_key?: boolean }) {
    setBusy(true);
    setError(null);
    const { error: err, response } = await api.PATCH("/providers/configs/{config_id}", { ...path, body });
    setBusy(false);
    if (!response.ok) setError(errorMessage(err, "Could not update."));
    await onChanged();
  }

  async function runTest() {
    setError(null);
    const { data, error: err } = await api.POST("/providers/configs/{config_id}/test", path);
    if (!data) setError(errorMessage(err, "Could not start the check."));
    else setTestJob(data.job_id);
  }

  const keyLabel = config.has_api_key
    ? "Workspace key"
    : spec && !spec.requires_api_key
      ? "None needed"
      : "Platform key";

  return (
    <>
      <tr>
        <td>
          <div>
            {spec?.name ?? config.provider}{" "}
            {config.is_default ? <span className="badge badge-info">default</span> : null}{" "}
            {!config.enabled ? <span className="badge">disabled</span> : null}
          </div>
          <div className="subtle">
            {CAPABILITY_LABEL[config.capability] ?? config.capability}
            {config.base_url ? ` · ${config.base_url}` : ""}
          </div>
        </td>
        <td className="mono">{config.model}</td>
        <td>{keyLabel}</td>
        <td style={{ minWidth: 220 }}>
          <TestResult job={job} started={testJob !== null} />
        </td>
        <td className="actions">
          {canEdit ? (
            <div className="row" style={{ justifyContent: "flex-end", gap: 4 }}>
              <button
                type="button"
                className="btn btn-sm"
                onClick={runTest}
                disabled={testJob !== null && !(job && TERMINAL.has(job.status))}
                title="Makes one small real call; the provider bills it"
              >
                Check
              </button>
              {!config.is_default ? (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={busy}
                  onClick={() => patch({ is_default: true })}
                >
                  Make default
                </button>
              ) : null}
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                disabled={busy}
                onClick={() => patch({ enabled: !config.enabled })}
              >
                {config.enabled ? "Disable" : "Enable"}
              </button>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setNewKey("")}>
                {config.has_api_key ? "Replace key" : "Add key"}
              </button>
              <button type="button" className="btn btn-sm btn-ghost btn-danger" onClick={() => setConfirmDelete(true)}>
                Remove
              </button>
            </div>
          ) : null}
          {/* Inside the cell: a <dialog> may not be a direct child of <tbody>. */}
          <ConfirmDialog
            open={confirmDelete}
            title="Remove this provider?"
            confirmLabel="Remove"
            danger
            busy={busy}
            onConfirm={async () => {
              setBusy(true);
              const { error: err, response } = await api.DELETE("/providers/configs/{config_id}", path);
              setBusy(false);
              setConfirmDelete(false);
              if (!response.ok) setError(errorMessage(err, "Could not remove."));
              await onChanged();
            }}
            onClose={() => setConfirmDelete(false)}
          >
            {spec?.name ?? config.provider} ({config.model}) and its stored key will be deleted.
          </ConfirmDialog>
        </td>
      </tr>
      {newKey !== null || error ? (
        <tr>
          <td colSpan={5}>
            {error ? <Notice tone="error">{error}</Notice> : null}
            {newKey !== null ? (
              <form
                method="post"
                className="row"
                style={{ alignItems: "flex-end", marginTop: error ? 8 : 0 }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  await patch({ api_key: newKey });
                  setNewKey(null);
                }}
              >
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor={`key-${config.id}`}>New API key for {spec?.name ?? config.provider}</label>
                  <input
                    id={`key-${config.id}`}
                    type="password"
                    autoComplete="off"
                    value={newKey}
                    onChange={(e) => setNewKey(e.target.value)}
                    required
                  />
                </div>
                <button type="submit" className="btn btn-primary" disabled={busy || !newKey}>
                  Save key
                </button>
                {config.has_api_key ? (
                  <button
                    type="button"
                    className="btn btn-ghost"
                    disabled={busy}
                    onClick={async () => {
                      await patch({ clear_api_key: true });
                      setNewKey(null);
                    }}
                  >
                    Remove key
                  </button>
                ) : null}
                <button type="button" className="btn btn-ghost" onClick={() => setNewKey(null)}>
                  Cancel
                </button>
              </form>
            ) : null}
          </td>
        </tr>
      ) : null}
    </>
  );
}

function TestResult({ job, started }: { job: ReturnType<typeof useJobStream>; started: boolean }) {
  if (!started) return <span className="subtle">Not checked</span>;
  if (!job || !TERMINAL.has(job.status)) {
    return <Progress value={job?.progress ?? 0} label="Provider check" />;
  }
  if (job.status !== "succeeded" || !job.output) {
    return (
      <span style={{ color: "var(--danger)", fontSize: "0.85rem" }} aria-live="polite">
        {String(job.error?.message ?? "The check failed.")}
      </span>
    );
  }
  const out = job.output as Record<string, unknown>;
  const detail =
    out.capability === "embedding"
      ? `${String(out.dimensions)}-dimension vectors`
      : out.capability === "transcription"
        ? `${String(out.model)} loaded and ran`
        : `${formatInt(Number(out.input_tokens))} in / ${formatInt(Number(out.output_tokens))} out tokens`;
  return (
    <span aria-live="polite" style={{ fontSize: "0.85rem" }}>
      <span className="badge badge-ok">Works</span>{" "}
      <span className="muted">
        {detail} · est. {formatUsd(out.cost_usd_estimate as string | null)}
      </span>
    </span>
  );
}

function AddProviderForm({ catalog, onAdded }: { catalog: ProviderOut[]; onAdded: () => Promise<void> }) {
  const [capability, setCapability] = useState<(typeof CAPABILITIES)[number]>("llm");
  const options = catalog.filter((p) => p.capabilities.includes(capability));
  const [providerId, setProviderId] = useState(options[0]?.id ?? "");
  const spec = options.find((p) => p.id === providerId) ?? options[0];
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!spec) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const apiKey = String(data.get("api_key") ?? "");
    const baseUrl = String(data.get("base_url") ?? "");
    setBusy(true);
    setError(null);
    setDone(null);
    const { data: created, error: err } = await api.POST("/providers/configs", {
      body: {
        capability,
        provider: spec.id,
        model: String(data.get("model")),
        label: null,
        api_key: apiKey || null,
        base_url: baseUrl || null,
        is_default: data.get("is_default") === "on",
      },
    });
    setBusy(false);
    if (!created) {
      setError(errorMessage(err, "Could not add the provider."));
      return;
    }
    form.reset();
    setDone(`${spec.name} added. Use “Check” to confirm the key and model work.`);
    await onAdded();
  }

  return (
    <section className="card" aria-labelledby="add-heading">
      <div className="card-header">
        <h2 id="add-heading">Add a provider</h2>
      </div>
      <form className="form" method="post" onSubmit={onSubmit}>
        <fieldset className="row" style={{ border: 0, padding: 0, margin: 0, gap: 16 }}>
          <legend className="label" style={{ marginBottom: 6 }}>
            Capability
          </legend>
          {CAPABILITIES.map((c) => (
            <label key={c} className="check">
              <input
                type="radio"
                name="capability"
                value={c}
                checked={capability === c}
                onChange={() => {
                  setCapability(c);
                  setProviderId(catalog.find((p) => p.capabilities.includes(c))?.id ?? "");
                }}
              />
              {CAPABILITY_LABEL[c]}
            </label>
          ))}
        </fieldset>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="provider">Provider</label>
            <select id="provider" value={spec?.id ?? ""} onChange={(e) => setProviderId(e.target.value)}>
              {options.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="model">Model ID</label>
            {spec && spec.models.length > 0 ? (
              <select
                id="model"
                name="model"
                key={spec.id}
                defaultValue={spec.models.includes("small") ? "small" : spec.models[0]}
                aria-describedby="model-hint"
              >
                {spec.models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            ) : (
              <input id="model" name="model" type="text" required maxLength={128} aria-describedby="model-hint" />
            )}
            <span id="model-hint" className="hint">
              {spec?.id === "faster_whisper"
                ? "Larger is more accurate and slower. Downloaded once, the first time it’s used (small ≈ 0.5 GB, large-v3 ≈ 3 GB). Runs on the GPU if the worker has one."
                : "Exactly as the provider names it."}
            </span>
          </div>
          {spec && (spec.requires_api_key || spec.base_url_configurable) ? (
            <div className="field">
              <label htmlFor="api_key">API key</label>
              <input id="api_key" name="api_key" type="password" autoComplete="off" aria-describedby="key-hint" />
              <span id="key-hint" className="hint">
                {spec && !spec.requires_api_key
                  ? "Usually not needed for this provider."
                  : "Stored encrypted and never shown again. Leave empty to use the platform’s key, if the operator set one."}
              </span>
            </div>
          ) : null}
          {spec?.base_url_configurable ? (
            <div className="field">
              <label htmlFor="base_url">Base URL</label>
              <input
                id="base_url"
                name="base_url"
                type="url"
                placeholder={spec.default_base_url ?? "https://…/v1"}
                required={!spec.default_base_url}
                aria-describedby="url-hint"
              />
              <span id="url-hint" className="hint">
                {spec.default_base_url ? `Leave empty for ${spec.default_base_url}.` : "Required."}
                {spec.default_base_url && !spec.base_url_verified
                  ? " This preset hasn’t been verified by CreatorOS yet."
                  : ""}
              </span>
            </div>
          ) : null}
        </div>
        {spec ? (
          <Notice tone={spec.sends_data_to_third_party ? "warn" : "info"}>
            Content sent to this provider goes to: <strong>{spec.data_destination}</strong>.
            {spec.docs_url ? (
              <>
                {" "}
                <a href={spec.docs_url} target="_blank" rel="noreferrer">
                  Provider documentation
                </a>
              </>
            ) : null}
          </Notice>
        ) : null}
        <label className="check">
          <input type="checkbox" name="is_default" defaultChecked />
          Use as the default {CAPABILITY_LABEL[capability].toLowerCase()} provider
        </label>
        {error ? <Notice tone="error">{error}</Notice> : null}
        {done ? <Notice tone="ok">{done}</Notice> : null}
        <div>
          <button type="submit" className="btn btn-primary" disabled={busy || !spec}>
            Add provider
          </button>
        </div>
      </form>
    </section>
  );
}
