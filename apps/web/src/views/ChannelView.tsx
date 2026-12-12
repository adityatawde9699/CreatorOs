"use client";

import { Suspense, useCallback, useRef, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { ChannelSummary } from "@/components/channel/ChannelSummary";
import { CompareCard } from "@/components/channel/CompareCard";
import { SuggestLabels } from "@/components/channel/SuggestLabels";
import { formatPeriod } from "@/components/channel/format";
import { ImportMapper } from "@/components/channel/ImportMapper";
import { ConnectResult, YouTubeConnect } from "@/components/channel/YouTubeConnect";
import { VideoTable } from "@/components/channel/VideoTable";
import { ConfirmDialog, Empty, Notice, PageHeader, StatusBadge } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import type { ChannelImportOut } from "@/lib/api/types";
import { formatDate, formatInt } from "@/lib/format";
import { must, useLoad } from "@/lib/useLoad";

export function ChannelView() {
  const { canWrite } = useAuth();
  const overview = useLoad(async () => must(await api.GET("/channel"), "channel"), "channel");
  const data = overview.data;
  const input = useRef<HTMLInputElement>(null);
  const [mapping, setMapping] = useState<ChannelImportOut | null>(null);
  const [result, setResult] = useState<ChannelImportOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toDelete, setToDelete] = useState<ChannelImportOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const reload = overview.reload;
  const changed = useCallback(() => {
    setVersion((v) => v + 1);
    void reload();
  }, [reload]);

  async function upload(file: File) {
    setError(null);
    setResult(null);
    if (file.size > 2_000_000) {
      setError("The file is larger than 2 MB. Export a shorter date range or fewer columns.");
      return;
    }
    const content = await file.text();
    const { data: imp, error: err } = await api.POST("/channel/imports", { body: { filename: file.name, content } });
    if (imp) setMapping(imp);
    else setError(errorMessage(err, "Could not read the file."));
  }

  async function remap(id: string) {
    setError(null);
    const { data: imp, error: err } = await api.GET("/channel/imports/{import_id}", { params: { path: { import_id: id } } });
    if (imp) setMapping(imp);
    else setError(errorMessage(err, "Could not open the import."));
  }

  async function remove() {
    if (!toDelete) return;
    setBusy(true);
    const { response, error: err } = await api.DELETE("/channel/imports/{import_id}", {
      params: { path: { import_id: toDelete.id } },
    });
    setBusy(false);
    if (!response.ok) setError(errorMessage(err, "Could not delete the import."));
    setToDelete(null);
    setResult(null);
    await overview.reload();
  }

  return (
    <div className="stack">
      <PageHeader
        title="Channel"
        description="Your YouTube videos and their numbers, read from YouTube once connected or imported from files you export from YouTube Studio."
      />
      <Suspense fallback={null}>
        <ConnectResult />
      </Suspense>
      {overview.error ? <Notice tone="error">{overview.error}</Notice> : null}
      <YouTubeConnect onSynced={changed} />
      {canWrite ? (
        <section className="card stack">
          <div>
            <h2>Import from YouTube Studio</h2>
            <p className="muted">
              In YouTube Studio, open Analytics, choose Advanced mode, pick the date range and columns, then Export current view as CSV
              (YouTube limits exports to 500 rows). Import files of totals per video, or files with one row per video per day.
            </p>
          </div>
          {mapping && data ? (
            <ImportMapper
              imp={mapping}
              metrics={data.metrics}
              onCancel={() => setMapping(null)}
              onDone={(imp) => {
                setMapping(null);
                setResult(imp);
                void overview.reload();
              }}
            />
          ) : (
            <div className="row">
              <input
                ref={input}
                type="file"
                accept=".csv,text/csv"
                className="visually-hidden"
                aria-label="CSV file"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void upload(f);
                  e.target.value = "";
                }}
              />
              <button type="button" className="btn" onClick={() => input.current?.click()}>
                Choose a CSV file
              </button>
            </div>
          )}
          {error ? <Notice tone="error">{error}</Notice> : null}
          {result ? (
            <Notice tone={result.skipped_count ? "warn" : "ok"}>
              Imported {formatInt(result.values_imported)} values for {result.videos_matched} videos from {result.filename}.
              {result.skipped_count ? ` Left out ${result.skipped_count}:` : ""}
              {result.skipped.length ? (
                <ul>
                  {result.skipped.slice(0, 10).map((s, i) => (
                    <li key={i}>
                      Row {s.row}: {s.reason}
                    </li>
                  ))}
                </ul>
              ) : null}
            </Notice>
          ) : null}
        </section>
      ) : null}

      {data && data.imports.length ? (
        <section className="card stack">
          <h2>Imported files</h2>
          <ul className="import-list">
            {data.imports.map((imp) => (
              <li key={imp.id} className="row">
                <div style={{ flex: 1 }}>
                  <strong>{imp.filename}</strong> <StatusBadge status={imp.status === "imported" ? "ready" : "pending"} label={imp.status === "imported" ? "Imported" : "Columns not matched"} />
                  <div className="subtle">
                    {imp.status === "imported"
                      ? `${formatInt(imp.values_imported)} values, ${imp.videos_matched} videos, ${imp.period_start && imp.period_end ? `totals for ${formatPeriod(imp.period_start, imp.period_end)}` : "daily rows"}${imp.skipped_count ? `, ${imp.skipped_count} left out` : ""} · ${formatDate(imp.imported_at)}`
                      : `${imp.row_count} rows · uploaded ${formatDate(imp.created_at)}`}
                  </div>
                </div>
                {canWrite ? (
                  <>
                    <button type="button" className="btn btn-sm" onClick={() => void remap(imp.id)}>
                      {imp.status === "imported" ? "Change columns" : "Match columns"}
                    </button>
                    <button type="button" className="btn btn-sm btn-danger" onClick={() => setToDelete(imp)}>
                      Delete
                    </button>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {data ? <ChannelSummary data={data} /> : null}
      {data && data.videos.length ? <CompareCard data={data} version={version} /> : null}
      {data && data.videos.length && canWrite ? <SuggestLabels data={data} onDone={changed} /> : null}
      {data && data.videos.length ? <VideoTable data={data} canWrite={canWrite} onChanged={changed} /> : null}
      {data && !data.videos.length && !mapping ? <Empty>No videos yet. Connect YouTube, or import a YouTube Studio export, to see your channel’s numbers.</Empty> : null}

      <ConfirmDialog
        open={toDelete !== null}
        title="Delete this import?"
        confirmLabel="Delete import"
        danger
        busy={busy}
        onConfirm={() => void remove()}
        onClose={() => setToDelete(null)}
      >
        Every value imported from {toDelete?.filename} is removed. Videos stay in the list.
      </ConfirmDialog>
    </div>
  );
}
