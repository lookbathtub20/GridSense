import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiClient } from "../../api/client";
import {
  DegradedBanner,
  EmptyState,
  ErrorBanner,
  LoadingState,
  formatIstTime,
} from "../../shared/StateViews";

export function ForecastPage() {
  const [selectedFeeder, setSelectedFeeder] = useState("F01");
  const [windowParam, setWindowParam] = useState("7d");

  const summaryQuery = useQuery({
    queryKey: ["forecast-summary"],
    queryFn: () => apiClient.getForecastSummary(),
  });

  const forecastQuery = useQuery({
    queryKey: ["feeder-forecast", selectedFeeder],
    queryFn: () => apiClient.getFeederForecast(selectedFeeder, 24),
  });

  const accuracyQuery = useQuery({
    queryKey: ["feeder-accuracy", selectedFeeder, windowParam],
    queryFn: () => apiClient.getFeederAccuracy(selectedFeeder, windowParam),
  });

  const { chartPoints, originKey } = useMemo(() => {
    const formatIstAxis = (iso: string) =>
      new Date(iso).toLocaleString("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });

    const historyRows = (forecastQuery.data?.history ?? []).map((pt) => ({
      tsIso: pt.ts_start,
      tsLabel: formatIstAxis(pt.ts_start),
      historyKw: Number(pt.load_kw.toFixed(2)),
      predictedKw: null as number | null,
      isEstimated: pt.is_estimated,
    }));

    const forecastRows = (forecastQuery.data?.points ?? []).map((pt) => ({
      tsIso: pt.target_ts,
      tsLabel: formatIstAxis(pt.target_ts),
      historyKw: null as number | null,
      predictedKw: Number(pt.predicted_kw.toFixed(2)),
      isEstimated: false,
    }));

    const lastHistoryIso = historyRows.length
      ? historyRows[historyRows.length - 1].tsIso
      : null;

    return {
      chartPoints: [...historyRows, ...forecastRows],
      originKey: lastHistoryIso,
    };
  }, [forecastQuery.data]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white">Forecast Explorer</h1>
          <p className="text-xs text-slate-400">
            12-feeder peak summary, 24h GRU load forecast &amp; rolling WAPE/RMSE baseline comparison
          </p>
        </div>
        <select
          aria-label="Accuracy window"
          value={windowParam}
          onChange={(e) => setWindowParam(e.target.value)}
          className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white"
        >
          <option value="7d">Window: 7d</option>
          <option value="14d">Window: 14d</option>
          <option value="30d">Window: 30d</option>
        </select>
      </div>

      {/* 12-Feeder Peak Summary Grid */}
      {summaryQuery.isLoading ? (
        <LoadingState label="Loading 12-feeder peak summary..." />
      ) : summaryQuery.isError ? (
        <ErrorBanner error={summaryQuery.error} onRetry={() => summaryQuery.refetch()} />
      ) : !summaryQuery.data?.items.length ? (
        <EmptyState
          title="No feeder summaries available"
          description="Forecast summary returned zero feeders."
        />
      ) : (
        <div className="space-y-3">
          {summaryQuery.data.unavailable.length > 0 && (
            <DegradedBanner
              details={`Unavailable feeders in summary: ${summaryQuery.data.unavailable.join(", ")}`}
            />
          )}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
            {summaryQuery.data.items.map((item) => (
              <button
                key={item.feeder_id}
                type="button"
                onClick={() => setSelectedFeeder(item.feeder_id)}
                className={[
                  "rounded-xl border p-3 text-left transition-colors",
                  item.feeder_id === selectedFeeder
                    ? "border-sky-500 bg-sky-950/40"
                    : "border-slate-800 bg-slate-900/70 hover:border-slate-700",
                ].join(" ")}
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs font-bold text-sky-300">
                    {item.feeder_id}
                  </span>
                  <span className="text-[10px] text-slate-400">Peak</span>
                </div>
                <div className="mt-1 text-base font-bold text-white">
                  {item.peak_kw.toFixed(1)} kW
                </div>
                <div className="mt-0.5 text-[10px] text-slate-400">
                  {item.energy_kwh.toFixed(0)} kWh · {formatIstTime(item.peak_ts)}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* 24h Forecast Chart & Accuracy */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        <div className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-white">
                168h Input &amp; 24h GRU Forecast — Feeder {selectedFeeder}
              </h2>
              {forecastQuery.data && (
                <p className="text-xs text-slate-400">
                  {forecastQuery.data.history?.length ?? 0}h history → {forecastQuery.data.points.length}h forecast · Model{" "}
                  {forecastQuery.data.model_version} · Source: {forecastQuery.data.source} · Issued{" "}
                  {formatIstTime(forecastQuery.data.issued_at)}
                </p>
              )}
            </div>
          </div>

          {forecastQuery.data?.degraded && (
            <DegradedBanner
              title="Forecast Running in Degraded Mode"
              details={forecastQuery.data.notes.join("; ") || "Using fallback inference."}
            />
          )}

          {forecastQuery.isLoading ? (
            <LoadingState label={`Loading 24h curve for ${selectedFeeder}...`} />
          ) : forecastQuery.isError ? (
            <ErrorBanner error={forecastQuery.error} onRetry={() => forecastQuery.refetch()} />
          ) : chartPoints.length === 0 ? (
            <EmptyState title="No forecast points" description="No hourly points returned." />
          ) : (
            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={chartPoints}>
                  <defs>
                    <linearGradient id="histGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#34d399" stopOpacity={0.28} />
                      <stop offset="95%" stopColor="#34d399" stopOpacity={0.0} />
                    </linearGradient>
                    <linearGradient id="kwGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#38bdf8" stopOpacity={0.35} />
                      <stop offset="95%" stopColor="#38bdf8" stopOpacity={0.0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis
                    dataKey="tsIso"
                    stroke="#94a3b8"
                    tick={{ fontSize: 10 }}
                    minTickGap={42}
                    tickFormatter={(iso: string) =>
                      new Date(iso).toLocaleString("en-IN", {
                        timeZone: "Asia/Kolkata",
                        day: "2-digit",
                        month: "short",
                        hour: "2-digit",
                        hour12: false,
                      })
                    }
                  />
                  <YAxis stroke="#94a3b8" tick={{ fontSize: 10 }} unit=" kW" />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#0f172a",
                      borderColor: "#334155",
                      fontSize: 12,
                    }}
                    labelFormatter={(iso) => `${formatIstTime(String(iso))} IST`}
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  {originKey && (
                    <ReferenceLine
                      x={originKey}
                      stroke="#f59e0b"
                      strokeDasharray="4 4"
                      label={{
                        value: "Issued",
                        position: "top",
                        fill: "#fbbf24",
                        fontSize: 10,
                      }}
                    />
                  )}
                  <Area
                    type="monotone"
                    dataKey="historyKw"
                    name="168h Input Load (kW)"
                    stroke="#34d399"
                    fill="url(#histGrad)"
                    strokeWidth={1.75}
                    dot={false}
                    connectNulls={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="predictedKw"
                    name="24h Predicted Load (kW)"
                    stroke="#38bdf8"
                    fill="url(#kwGrad)"
                    strokeWidth={2.25}
                    dot={false}
                    connectNulls={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        {/* Rolling WAPE / RMSE Baseline Comparison */}
        <div className="xl:col-span-5 rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-white">
              Rolling WAPE / RMSE vs. Baselines ({selectedFeeder})
            </h2>
            <p className="text-xs text-slate-400">Window: {windowParam}</p>
          </div>

          {accuracyQuery.isLoading ? (
            <LoadingState label="Loading accuracy comparison..." />
          ) : accuracyQuery.isError ? (
            <ErrorBanner error={accuracyQuery.error} onRetry={() => accuracyQuery.refetch()} />
          ) : accuracyQuery.data ? (
            <div className="space-y-4">
              <div className="text-xs text-slate-400">
                Evaluated over <strong className="text-slate-200">{accuracyQuery.data.n_hours}</strong>{" "}
                hours · Model <span className="font-mono">{accuracyQuery.data.model_version}</span>
              </div>
              <table className="w-full text-left text-xs border border-slate-800 rounded-lg overflow-hidden">
                <thead className="bg-slate-950 text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Model</th>
                    <th className="px-3 py-2">WAPE</th>
                    <th className="px-3 py-2">RMSE (kW)</th>
                    <th className="px-3 py-2">MAE (kW)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  <tr className="bg-sky-950/30 font-semibold text-sky-200">
                    <td className="px-3 py-2">GRU Champion</td>
                    <td className="px-3 py-2 font-mono">
                      {accuracyQuery.data.wape.toFixed(2)}%
                    </td>
                    <td className="px-3 py-2 font-mono">{accuracyQuery.data.rmse.toFixed(2)}</td>
                    <td className="px-3 py-2 font-mono">{accuracyQuery.data.mae.toFixed(2)}</td>
                  </tr>
                  {Object.entries(accuracyQuery.data.baselines).map(([name, m]) => (
                    <tr key={name} className="text-slate-300">
                      <td className="px-3 py-2 capitalize">{name.replace(/_/g, " ")}</td>
                      <td className="px-3 py-2 font-mono">{m.wape.toFixed(2)}%</td>
                      <td className="px-3 py-2 font-mono">{m.rmse.toFixed(2)}</td>
                      <td className="px-3 py-2 font-mono">{m.mae.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              title="No accuracy history"
              description="No historical forecast evaluation metrics recorded for this window."
            />
          )}
        </div>
      </div>
    </div>
  );
}
