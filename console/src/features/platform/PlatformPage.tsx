import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Upload } from "lucide-react";
import { apiClient } from "../../api/client";
import {
  DegradedBanner,
  EmptyState,
  ErrorBanner,
  LoadingState,
  SuccessBanner,
  formatIstTime,
} from "../../shared/StateViews";

function psiBadgeClass(status: string): string {
  switch (status) {
    case "stable":
      return "bg-emerald-500/20 text-emerald-300 border-emerald-500/50";
    case "moderate_drift":
      return "bg-amber-500/20 text-amber-300 border-amber-500/50";
    default:
      return "bg-rose-500/20 text-rose-300 border-rose-500/50";
  }
}

export function PlatformPage() {
  const qc = useQueryClient();
  const [dataset, setDataset] = useState("manual");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);

  const pipelineQuery = useQuery({
    queryKey: ["platform-pipeline-status"],
    queryFn: () => apiClient.getPipelineStatus(),
  });

  const driftQuery = useQuery({
    queryKey: ["platform-drift"],
    queryFn: () => apiClient.getDriftReport(),
  });

  const modelsQuery = useQuery({
    queryKey: ["platform-models"],
    queryFn: () => apiClient.getModels(),
  });

  const uploadMutation = useMutation({
    mutationFn: () => apiClient.uploadBronzeBlob(selectedFile!, dataset),
    onSuccess: () => {
      setSelectedFile(null);
      qc.invalidateQueries({ queryKey: ["platform-pipeline-status"] });
    },
  });

  const bronze = pipelineQuery.data?.bronze_blobs ?? {};

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white">Platform Health &amp; MLOps</h1>
          <p className="text-xs text-slate-400">
            Azurite Bronze ingestion, Silver/Gold quarantine metrics, PSI feature drift &amp; MLflow champion/challenger registry
          </p>
        </div>

        {/* Embedded Observability & Registry Links */}
        <div className="flex flex-wrap items-center gap-2">
          <a
            href="http://localhost:3001"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-sky-300 hover:border-sky-500"
          >
            Grafana (:3001)
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
          <a
            href="http://localhost:5000"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-sky-300 hover:border-sky-500"
          >
            MLflow (:5000)
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
          <a
            href="http://localhost:9090"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-300 hover:border-sky-500"
          >
            Prometheus (:9090)
            <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      </div>

      {/* Azurite Bronze Stats + Silver/Gold Runs */}
      {pipelineQuery.isLoading ? (
        <LoadingState label="Loading Bronze & Silver/Gold pipeline metrics..." />
      ) : pipelineQuery.isError ? (
        <ErrorBanner error={pipelineQuery.error} onRetry={() => pipelineQuery.refetch()} />
      ) : pipelineQuery.data ? (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
          <div className="xl:col-span-5 space-y-4">
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
              <h2 className="text-sm font-semibold text-white">Azurite Bronze Blob Stats</h2>
              <div className="grid grid-cols-3 gap-3">
                <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                  <div className="text-[11px] text-slate-400">Landed</div>
                  <div className="mt-1 text-xl font-bold text-sky-300">
                    {bronze.landed ?? 0}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                  <div className="text-[11px] text-slate-400">Processed</div>
                  <div className="mt-1 text-xl font-bold text-emerald-300">
                    {bronze.processed ?? 0}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950 p-3">
                  <div className="text-[11px] text-slate-400">Dup Skipped</div>
                  <div className="mt-1 text-xl font-bold text-amber-300">
                    {bronze.duplicate_skipped ?? 0}
                  </div>
                </div>
              </div>

              {/* Bronze Upload Form */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (selectedFile) uploadMutation.mutate();
                }}
                className="pt-3 border-t border-slate-800 space-y-2.5"
              >
                <div className="text-xs font-medium text-slate-300">Upload Raw CSV to Azurite Bronze</div>
                {uploadMutation.isError && <ErrorBanner error={uploadMutation.error} />}
                {uploadMutation.isSuccess && (
                  <SuccessBanner
                    message={`Blob ${uploadMutation.data.blob_path}: ${uploadMutation.data.status}`}
                  />
                )}
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={dataset}
                    onChange={(e) => setDataset(e.target.value)}
                    placeholder="dataset"
                    className="w-28 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                  />
                  <input
                    type="file"
                    accept=".csv,.gz"
                    onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                    className="flex-1 text-xs text-slate-300"
                  />
                </div>
                <button
                  type="submit"
                  disabled={!selectedFile || uploadMutation.isPending}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
                >
                  <Upload className="h-3.5 w-3.5" />
                  {uploadMutation.isPending ? "Uploading..." : "Upload to Bronze"}
                </button>
              </form>
            </div>
          </div>

          <div className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-white">
              Silver / Gold Ingestion &amp; Quarantine Runs
            </h2>
            {!pipelineQuery.data.runs.length ? (
              <EmptyState
                title="No pipeline runs recorded"
                description="Run the platform medallion ingestion pipeline to populate run metrics."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-950 text-slate-400">
                    <tr>
                      <th className="px-3 py-2">Run ID</th>
                      <th className="px-3 py-2">Status</th>
                      <th className="px-3 py-2">Rows In</th>
                      <th className="px-3 py-2">Quarantined</th>
                      <th className="px-3 py-2">Started (IST)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {pipelineQuery.data.runs.map((r) => (
                      <tr key={r.run_id}>
                        <td className="px-3 py-2 font-mono text-sky-300">{r.run_id}</td>
                        <td className="px-3 py-2">{r.status}</td>
                        <td className="px-3 py-2 font-mono">{r.rows_in.toLocaleString()}</td>
                        <td className="px-3 py-2 font-mono text-amber-300">
                          {r.rows_quarantined.toLocaleString()}
                        </td>
                        <td className="px-3 py-2 text-slate-400">{formatIstTime(r.started)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      ) : null}

      {/* Drift & MLflow Models */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
          <h2 className="text-sm font-semibold text-white">Feature Drift Status (PSI)</h2>
          {driftQuery.isLoading ? (
            <LoadingState label="Computing PSI drift..." />
          ) : driftQuery.isError ? (
            <ErrorBanner error={driftQuery.error} onRetry={() => driftQuery.refetch()} />
          ) : !driftQuery.data?.items.length ? (
            <EmptyState
              title="No drift telemetry"
              description="Clean load and weather tables have insufficient data for PSI comparison."
            />
          ) : (
            <div className="space-y-2">
              {driftQuery.data.items.map((d) => (
                <div
                  key={`${d.model}-${d.feature}`}
                  className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3 text-xs"
                >
                  <div>
                    <span className="font-semibold text-white">{d.model}</span> ·{" "}
                    <span className="font-mono text-slate-300">{d.feature}</span>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="font-mono text-slate-200">PSI {d.psi.toFixed(4)}</span>
                    <span
                      className={`rounded border px-2 py-0.5 font-mono text-[11px] ${psiBadgeClass(d.status)}`}
                    >
                      {d.status}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
          <h2 className="text-sm font-semibold text-white">MLflow Champion / Challenger Registry</h2>
          {modelsQuery.isLoading ? (
            <LoadingState label="Querying MLflow registered models..." />
          ) : modelsQuery.isError ? (
            <ErrorBanner error={modelsQuery.error} onRetry={() => modelsQuery.refetch()} />
          ) : !modelsQuery.data?.models.length ? (
            <DegradedBanner
              title="No MLflow Registered Models Returned"
              details="MLflow tracking server may be unreachable or no models with champion/challenger aliases are registered yet."
            />
          ) : (
            <table className="w-full text-left text-xs border border-slate-800 rounded-lg overflow-hidden">
              <thead className="bg-slate-950 text-slate-400">
                <tr>
                  <th className="px-3 py-2">Model Name</th>
                  <th className="px-3 py-2">Champion</th>
                  <th className="px-3 py-2">Challenger</th>
                  <th className="px-3 py-2">Primary Metric</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {modelsQuery.data.models.map((m) => (
                  <tr key={m.name}>
                    <td className="px-3 py-2 font-semibold text-sky-300">{m.name}</td>
                    <td className="px-3 py-2 font-mono">{m.champion ?? "—"}</td>
                    <td className="px-3 py-2 font-mono">{m.challenger ?? "—"}</td>
                    <td className="px-3 py-2 font-mono">
                      {m.metric !== null ? m.metric.toFixed(4) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
