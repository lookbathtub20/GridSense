import { AlertTriangle, CheckCircle2, Inbox, Loader2, RefreshCw, ShieldAlert } from "lucide-react";
import { ApiClientError } from "../api/client";

export function formatIstTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    dateStyle: "short",
    timeStyle: "short",
  });
}

export function LoadingState({ label = "Loading operational telemetry..." }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-3 rounded-xl border border-slate-800 bg-slate-900/60 p-8 text-sm text-slate-300">
      <Loader2 className="h-5 w-5 animate-spin text-sky-400" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorBanner({
  error,
  onRetry,
}: {
  error: unknown;
  onRetry?: () => void;
}) {
  const err =
    error instanceof ApiClientError
      ? error
      : new ApiClientError(
          500,
          "CLIENT_ERROR",
          error instanceof Error ? error.message : "Unexpected error",
          "local-ui",
        );

  return (
    <div
      role="alert"
      className="rounded-xl border border-rose-700/70 bg-rose-950/40 p-4 text-sm text-rose-100"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
          <div>
            <div className="font-semibold text-rose-200">
              Request Failed ({err.status || "NET"} · {err.code})
            </div>
            <p className="mt-0.5 text-rose-100/90">{err.message}</p>
            <div className="mt-1.5 inline-flex items-center gap-1.5 rounded bg-rose-950/80 px-2 py-0.5 font-mono text-xs text-rose-300 border border-rose-800/70">
              <span>X-Request-ID:</span>
              <span>{err.requestId}</span>
            </div>
          </div>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-600/60 bg-rose-900/40 px-3 py-1.5 text-xs font-medium text-rose-100 hover:bg-rose-900/70"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </button>
        )}
      </div>
    </div>
  );
}

export function DegradedBanner({
  title = "Degraded Dependency Mode",
  details,
}: {
  title?: string;
  details: string;
}) {
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-amber-700/70 bg-amber-950/30 p-3.5 text-sm text-amber-100">
      <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-400" />
      <div>
        <div className="font-semibold text-amber-200">{title}</div>
        <p className="mt-0.5 text-xs text-amber-200/85">{details}</p>
      </div>
    </div>
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-800 bg-slate-900/40 p-8 text-center">
      <Inbox className="h-8 w-8 text-slate-500" />
      <div className="mt-2 text-sm font-medium text-slate-200">{title}</div>
      <p className="mt-1 max-w-md text-xs text-slate-400">{description}</p>
    </div>
  );
}

export function SuccessBanner({ message }: { message: string }) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-emerald-700/60 bg-emerald-950/30 px-4 py-2.5 text-sm text-emerald-200">
      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
      <span>{message}</span>
    </div>
  );
}
