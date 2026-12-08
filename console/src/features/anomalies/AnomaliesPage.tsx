import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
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
} from "../../shared/StateViews";

const FEEDERS = ["", "F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "F09", "F10", "F11", "F12"];
const DEFAULT_CATEGORIES = ["commercial", "household", "industrial"];

function formatIstHeader(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toLocaleString("en-GB", {
    timeZone: "Asia/Kolkata",
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })} IST`;
}

function reasonChipClass(index: number, text: string): string {
  const lower = text.toLowerCase();
  if (index === 0 || lower.includes("zero") || lower.includes("drop") || lower.includes("tamper")) {
    return "border-rose-500/30 bg-rose-500/15 text-rose-200";
  }
  if (index === 1 || lower.includes("shift") || lower.includes("week") || lower.includes("ratio")) {
    return "border-amber-500/30 bg-amber-500/15 text-amber-200";
  }
  return "border-slate-700 bg-slate-800/90 text-slate-300";
}

function statusPillClass(status: string): string {
  switch (status) {
    case "confirmed":
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
    case "false_positive":
      return "border-amber-500/40 bg-amber-500/15 text-amber-300";
    case "no_issue":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    case "access_denied":
      return "border-sky-500/40 bg-sky-500/15 text-sky-300";
    default:
      return "border-slate-700 bg-slate-800/80 text-slate-300";
  }
}

export function AnomaliesPage() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const detailRef = useRef<HTMLDivElement | null>(null);

  const [feederFilter, setFeederFilter] = useState("");
  const [topK, setTopK] = useState(20);
  const [categoryFilter, setCategoryFilter] = useState("");
  const [sinceIst, setSinceIst] = useState("");
  const [selectedMeterId, setSelectedMeterId] = useState<string | null>(null);

  const [outcome, setOutcome] = useState<InspectionOutcome>("confirmed");
  const [inspector, setInspector] = useState(user?.username ?? "operator");
  const [notes, setNotes] = useState("");

  const clampedTopK = Number.isFinite(topK) ? Math.min(600, Math.max(1, Math.trunc(topK))) : 20;
  const sinceIso = sinceIst ? `${sinceIst}:00+05:30` : undefined;

  const listQuery = useQuery({
    queryKey: ["anomalies", feederFilter, categoryFilter, clampedTopK, sinceIso ?? ""],
    queryFn: () =>
      apiClient.listAnomalies({
        feeder_id: feederFilter || undefined,
        category: categoryFilter || undefined,
        top_k: clampedTopK,
        since: sinceIso,
      }),
  });

  const categories = useMemo(() => {
    const apiCats = listQuery.data?.categories ?? [];
    const merged = Array.from(new Set([...DEFAULT_CATEGORIES, ...apiCats])).sort();
    return merged;
  }, [listQuery.data?.categories]);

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
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["anomalies"] });
      if (activeMeterId) {
        qc.invalidateQueries({ queryKey: ["anomaly-detail", activeMeterId] });
      }
    },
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

  const handleResetFilters = () => {
    setFeederFilter("");
    setTopK(20);
    setCategoryFilter("");
    setSinceIst("");
    setSelectedMeterId(null);
  };

  const handleReviewMeter = (meterId: string) => {
    setSelectedMeterId(meterId);
    detailRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="space-y-4">
      {/* Header & Responsible Framing */}
      <div>
        <h1 className="text-xl font-bold text-white">Anomaly inspection queue</h1>
        <p className="mt-0.5 text-xs text-slate-400">
          Ranked meter patterns help plan inspections. Scores are not proof of theft or a customer accusation.
        </p>
      </div>

      {/* Primary Guidance Callout */}
      <div className="rounded-xl border border-amber-700/40 bg-amber-950/20 px-4 py-2.5 text-xs text-amber-200/90">
        Review findings with an inspector. Anomaly scores are relative ranking indices, not calibrated probabilities.
      </div>

      {/* Filter Controls Card */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-12 gap-3 items-end">
          <div className="lg:col-span-3">
            <label htmlFor="anomaly-feeder" className="block text-[11px] font-medium text-slate-400 mb-1">
              Feeder ID
            </label>
            <select
              id="anomaly-feeder"
              aria-label="Feeder ID"
              value={feederFilter}
              onChange={(e) => {
                setFeederFilter(e.target.value);
                setSelectedMeterId(null);
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
            >
              {FEEDERS.map((f) => (
                <option key={f || "ALL"} value={f}>
                  {f ? `Feeder ${f}` : "All feeders"}
                </option>
              ))}
            </select>
          </div>

          <div className="lg:col-span-2">
            <label htmlFor="anomaly-topk" className="block text-[11px] font-medium text-slate-400 mb-1">
              Inspection capacity (top K)
            </label>
            <input
              id="anomaly-topk"
              aria-label="Inspection capacity (top K)"
              type="number"
              min={1}
              max={600}
              value={topK}
              onChange={(e) => setTopK(Number(e.target.value) || 20)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
            />
          </div>

          <div className="lg:col-span-2">
            <label htmlFor="anomaly-category" className="block text-[11px] font-medium text-slate-400 mb-1">
              Category
            </label>
            <select
              id="anomaly-category"
              aria-label="Category"
              value={categoryFilter}
              onChange={(e) => {
                setCategoryFilter(e.target.value);
                setSelectedMeterId(null);
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
            >
              <option value="">All categories</option>
              {categories.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
          </div>

          <div className="lg:col-span-3">
            <label htmlFor="anomaly-since" className="block text-[11px] font-medium text-slate-400 mb-1">
              Scored since (IST)
            </label>
            <input
              id="anomaly-since"
              aria-label="Scored since (IST)"
              type="datetime-local"
              value={sinceIst}
              onChange={(e) => {
                setSinceIst(e.target.value);
                setSelectedMeterId(null);
              }}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none [color-scheme:dark]"
            />
          </div>

          <div className="lg:col-span-2">
            <button
              type="button"
              onClick={handleResetFilters}
              className="w-full rounded-lg border border-slate-700 bg-slate-800/80 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 hover:border-slate-600 transition-colors"
            >
              Reset filters
            </button>
          </div>
        </div>
      </div>

      {/* Stale / Missing Meter Reading Warning */}
      {listQuery.data?.model_version === "none" ? (
        <DegradedBanner
          title="No Anomaly Scoring Run Found"
          details="Anomaly model has not scored any batch run yet or none matched the selected time filter."
        />
      ) : listQuery.data?.data_stale ? (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-700/60 bg-amber-950/30 px-4 py-2.5 text-xs text-amber-200">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
          <span className="font-semibold text-amber-300">Degraded data warning</span>
          <span>meter reading data may be unavailable or stale.</span>
          {listQuery.data.latest_reading_ts && (
            <span className="text-amber-200/80">
              Latest meter reading: {formatIstHeader(listQuery.data.latest_reading_ts)}
            </span>
          )}
        </div>
      ) : null}

      {/* Secondary Non-Probabilistic Framing Strip */}
      <div className="rounded-xl border border-amber-700/30 bg-amber-950/15 px-4 py-2.5 text-xs text-amber-200/85">
        Scores are ranking indices, not calibrated theft probabilities. Inspections are sparse and non-random.
      </div>

      {/* Queue Table */}
      {listQuery.isLoading ? (
        <LoadingState label="Loading ranked inspection candidates..." />
      ) : listQuery.isError ? (
        <ErrorBanner error={listQuery.error} onRetry={() => listQuery.refetch()} />
      ) : !listQuery.data?.items.length ? (
        <EmptyState
          title="No suspicious meters found"
          description="No meters matched the active feeder, category, or time filters."
        />
      ) : (
        <div className="space-y-6">
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 overflow-hidden">
            {/* Queue Metadata Bar */}
            <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  MODEL {listQuery.data.model_version}
                </div>
                <div className="text-sm font-semibold text-white">
                  {listQuery.data.items.length} ranked inspection candidates
                </div>
              </div>
              <div className="text-right">
                <div className="font-mono text-xs text-slate-300">
                  Run {listQuery.data.run_id ?? listQuery.data.items[0]?.run_id ?? "—"}
                </div>
                <div className="text-[11px] text-slate-400">
                  {formatIstHeader(listQuery.data.scored_at ?? listQuery.data.items[0]?.scored_at)}
                </div>
              </div>
            </div>

            <div className="overflow-x-auto max-h-[540px] overflow-y-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-950/80 text-[11px] uppercase tracking-wider text-slate-400 sticky top-0 z-10">
                  <tr>
                    <th className="px-4 py-3">Rank</th>
                    <th className="px-4 py-3">Meter ID</th>
                    <th className="px-4 py-3">Feeder</th>
                    <th className="px-4 py-3">Category</th>
                    <th className="px-4 py-3">Anomaly Score</th>
                    <th className="px-4 py-3">Reason Chips</th>
                    <th className="px-4 py-3">Inspection Status</th>
                    <th className="px-4 py-3 text-right">Quick Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {listQuery.data.items.map((item) => {
                    const status = item.inspection_status ?? "pending";
                    const pct = Math.min(100, Math.max(0, item.score * 100));
                    const isSelected = item.meter_id === activeMeterId;
                    return (
                      <tr
                        key={item.meter_id}
                        onClick={() => setSelectedMeterId(item.meter_id)}
                        className={[
                          "cursor-pointer transition-colors",
                          isSelected ? "bg-sky-950/35" : "hover:bg-slate-800/40",
                        ].join(" ")}
                      >
                        <td className="px-4 py-3 font-mono text-slate-300">#{item.rank}</td>
                        <td className="px-4 py-3">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleReviewMeter(item.meter_id);
                            }}
                            className="font-mono font-semibold text-sky-300 underline decoration-sky-500/50 underline-offset-2 hover:text-sky-200"
                          >
                            {item.meter_id}
                          </button>
                        </td>
                        <td className="px-4 py-3 font-mono text-slate-200">
                          {item.feeder_id ?? "—"}
                        </td>
                        <td className="px-4 py-3 text-slate-300">
                          {item.category ?? "—"}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2.5 min-w-[140px]">
                            <div className="h-2 w-24 rounded-full bg-slate-800 overflow-hidden">
                              <div
                                className="h-full rounded-full bg-gradient-to-r from-amber-500 to-rose-500"
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className="font-mono font-semibold text-slate-100">
                              {item.score.toFixed(3)}
                            </span>
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex flex-wrap gap-1.5 max-w-md">
                            {item.reasons.map((r, i) => (
                              <span
                                key={i}
                                className={`rounded-full border px-2.5 py-0.5 text-[11px] ${reasonChipClass(i, r)}`}
                              >
                                {r}
                              </span>
                            ))}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <span
                            className={`inline-block rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${statusPillClass(status)}`}
                          >
                            {status}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleReviewMeter(item.meter_id);
                            }}
                            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1 text-xs font-medium text-slate-200 hover:border-sky-500 hover:text-sky-300 transition-colors"
                          >
                            Review
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Selected Meter Inspection Detail: 168h Chart + Field Feedback */}
          <div ref={detailRef} className="grid grid-cols-1 xl:grid-cols-12 gap-6">
            {detailQuery.isLoading ? (
              <div className="xl:col-span-12">
                <LoadingState label={`Loading 168h history for ${activeMeterId}...`} />
              </div>
            ) : detailQuery.isError ? (
              <div className="xl:col-span-12">
                <ErrorBanner error={detailQuery.error} onRetry={() => detailQuery.refetch()} />
              </div>
            ) : detailQuery.data ? (
              <>
                <div className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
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
                  className="xl:col-span-5 rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3"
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
