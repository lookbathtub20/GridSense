import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiClient } from "../../api/client";
import type { InspectionOutcome } from "../../api/types";
import { useAuth } from "../../app/auth";
import {
  DegradedBanner,
  EmptyState,
  ErrorBanner,
  LoadingState,
  SuccessBanner,
  formatIstTime,
} from "../../shared/StateViews";

const FEEDERS = ["", "F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "F09", "F10", "F11", "F12"];

export function AnomaliesPage() {
  const { user } = useAuth();
  const [feederFilter, setFeederFilter] = useState("");
  const [topK, setTopK] = useState(25);
  const [selectedMeterId, setSelectedMeterId] = useState<string | null>(null);

  const [outcome, setOutcome] = useState<InspectionOutcome>("confirmed");
  const [inspector, setInspector] = useState(user?.username ?? "operator");
  const [notes, setNotes] = useState("");

  const listQuery = useQuery({
    queryKey: ["anomalies", feederFilter, topK],
    queryFn: () =>
      apiClient.listAnomalies({
        feeder_id: feederFilter || undefined,
        top_k: topK,
      }),
  });

  const activeMeterId = selectedMeterId ?? listQuery.data?.items[0]?.meter_id ?? null;

  const detailQuery = useQuery({
    queryKey: ["anomaly-detail", activeMeterId],
    queryFn: () => apiClient.getAnomalyDetail(activeMeterId!),
    enabled: Boolean(activeMeterId),
  });

  const feedbackMutation = useMutation({
    mutationFn: () =>
      apiClient.submitAnomalyFeedback(activeMeterId!, {
        outcome,
        inspector: inspector || "operator",
        notes: notes || undefined,
      }),
  });

  const chartData = useMemo(() => {
    const d = detailQuery.data;
    if (!d) return [];
    const len = Math.max(d.history_kwh.length, d.peer_band_kwh.length);
    return Array.from({ length: len }, (_, i) => ({
      hour: `H-${len - i}`,
      meterKwh: d.history_kwh[i] ?? null,
      peerBandKwh: d.peer_band_kwh[i] ?? null,
    }));
  }, [detailQuery.data]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-white">Anomaly Inbox</h1>
          <p className="text-xs text-slate-400">
            Ranked meter tampering / fault suspects, 168h consumption vs. peer-band chart &amp; inspection feedback
          </p>
        </div>

        <div className="flex items-center gap-3">
          <select
            aria-label="Filter by feeder"
            value={feederFilter}
            onChange={(e) => {
              setFeederFilter(e.target.value);
              setSelectedMeterId(null);
            }}
            className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
          >
            {FEEDERS.map((f) => (
              <option key={f || "ALL"} value={f}>
                {f ? `Feeder ${f}` : "All Feeders"}
              </option>
            ))}
          </select>

          <select
            aria-label="Top K limit"
            value={topK}
            onChange={(e) => setTopK(Number(e.target.value))}
            className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
          >
            <option value={10}>Top 10</option>
            <option value={25}>Top 25</option>
            <option value={50}>Top 50</option>
          </select>
        </div>
      </div>

      {listQuery.data?.model_version === "none" && (
        <DegradedBanner
          title="No Anomaly Scoring Run Found"
          details="Anomaly model has not scored any batch run yet. Showing empty inbox."
        />
      )}

      {listQuery.isLoading ? (
        <LoadingState label="Loading ranked anomaly meters..." />
      ) : listQuery.isError ? (
        <ErrorBanner error={listQuery.error} onRetry={() => listQuery.refetch()} />
      ) : !listQuery.data?.items.length ? (
        <EmptyState
          title="No suspicious meters found"
          description="No meters matched the current feeder filter or no anomaly scoring run is stored."
        />
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
          {/* Ranked Table */}
          <div className="xl:col-span-6 rounded-xl border border-slate-800 bg-slate-900/70 overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-800 flex items-center justify-between text-xs">
              <span className="font-semibold text-white">
                Ranked Suspects ({listQuery.data.items.length})
              </span>
              <span className="font-mono text-slate-400">
                model: {listQuery.data.model_version}
              </span>
            </div>
            <div className="overflow-x-auto max-h-[540px] overflow-y-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-950/70 text-slate-400 sticky top-0">
                  <tr>
                    <th className="px-3 py-2.5">Rank</th>
                    <th className="px-3 py-2.5">Meter ID</th>
                    <th className="px-3 py-2.5">Score</th>
                    <th className="px-3 py-2.5">Reasons</th>
                    <th className="px-3 py-2.5">Scored (IST)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {listQuery.data.items.map((item) => (
                    <tr
                      key={item.meter_id}
                      onClick={() => setSelectedMeterId(item.meter_id)}
                      className={[
                        "cursor-pointer transition-colors",
                        item.meter_id === activeMeterId
                          ? "bg-sky-950/40"
                          : "hover:bg-slate-800/40",
                      ].join(" ")}
                    >
                      <td className="px-3 py-2.5 font-mono text-slate-300">#{item.rank}</td>
                      <td className="px-3 py-2.5 font-mono font-semibold text-sky-300">
                        {item.meter_id}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-rose-300">
                        {item.score.toFixed(3)}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap gap-1">
                          {item.reasons.slice(0, 2).map((r, i) => (
                            <span
                              key={i}
                              className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300"
                            >
                              {r}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-slate-400">
                        {formatIstTime(item.scored_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* 168h Chart + Inspection Feedback */}
          <div className="xl:col-span-6 space-y-6">
            {detailQuery.isLoading ? (
              <LoadingState label={`Loading 168h history for ${activeMeterId}...`} />
            ) : detailQuery.isError ? (
              <ErrorBanner error={detailQuery.error} onRetry={() => detailQuery.refetch()} />
            ) : detailQuery.data ? (
              <>
                <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h2 className="text-sm font-semibold text-white">
                        168h Meter vs. Peer Band —{" "}
                        <span className="font-mono text-sky-300">{detailQuery.data.meter_id}</span>
                      </h2>
                      <p className="text-xs text-slate-400">
                        Feeder {detailQuery.data.feeder_id} · Category: {detailQuery.data.category} ·
                        Sanctioned: {String(detailQuery.data.features.sanctioned_kw ?? "—")} kW
                      </p>
                    </div>
                  </div>

                  {chartData.length === 0 ? (
                    <EmptyState
                      title="No 168h readings available"
                      description="No recent meter readings were found for this meter in PostgreSQL."
                    />
                  ) : (
                    <div className="h-64 w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={chartData}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                          <XAxis dataKey="hour" stroke="#94a3b8" tick={{ fontSize: 10 }} interval={23} />
                          <YAxis stroke="#94a3b8" tick={{ fontSize: 10 }} unit=" kWh" />
                          <Tooltip
                            contentStyle={{
                              backgroundColor: "#0f172a",
                              borderColor: "#334155",
                              fontSize: 12,
                            }}
                          />
                          <Legend />
                          <Line
                            type="monotone"
                            dataKey="meterKwh"
                            name="Meter kWh"
                            stroke="#38bdf8"
                            dot={false}
                            strokeWidth={2}
                          />
                          <Line
                            type="monotone"
                            dataKey="peerBandKwh"
                            name="Category Peer Avg kWh"
                            stroke="#f59e0b"
                            dot={false}
                            strokeDasharray="4 4"
                            strokeWidth={2}
                          />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </div>

                {/* Inspection Feedback Form */}
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    feedbackMutation.mutate();
                  }}
                  className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3"
                >
                  <h3 className="text-sm font-semibold text-white">
                    Record Field Inspection Outcome ({detailQuery.data.meter_id})
                  </h3>

                  {feedbackMutation.isError && <ErrorBanner error={feedbackMutation.error} />}
                  {feedbackMutation.isSuccess && (
                    <SuccessBanner
                      message={`Inspection ${feedbackMutation.data.inspection_id} recorded (${feedbackMutation.data.status}).`}
                    />
                  )}

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs text-slate-400 mb-1">Outcome</label>
                      <select
                        value={outcome}
                        onChange={(e) => setOutcome(e.target.value as InspectionOutcome)}
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                      >
                        <option value="confirmed">confirmed</option>
                        <option value="false_positive">false_positive</option>
                        <option value="no_issue">no_issue</option>
                        <option value="access_denied">access_denied</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs text-slate-400 mb-1">Inspector</label>
                      <input
                        type="text"
                        required
                        value={inspector}
                        onChange={(e) => setInspector(e.target.value)}
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-xs text-slate-400 mb-1">Field Notes</label>
                    <input
                      type="text"
                      value={notes}
                      onChange={(e) => setNotes(e.target.value)}
                      placeholder="Seal check, terminal photo reference..."
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={feedbackMutation.isPending}
                    className="rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
                  >
                    {feedbackMutation.isPending ? "Recording..." : "Submit Inspection Outcome"}
                  </button>
                </form>
              </>
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
}
