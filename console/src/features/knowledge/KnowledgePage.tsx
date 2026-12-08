import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { BookOpen, FileText, Send, ShieldAlert } from "lucide-react";
import { apiClient } from "../../api/client";
import type { AnswerOut, Citation } from "../../api/types";
import { useAuth } from "../../app/auth";
import {
  DegradedBanner,
  EmptyState,
  ErrorBanner,
  LoadingState,
} from "../../shared/StateViews";

interface ChatMessage {
  id: string;
  question: string;
  response: AnswerOut;
}

const SAMPLE_QUESTIONS = [
  "What is the manual re-energisation rule after a feeder trip in urban areas?",
  "When is a transformer overload alert raised and when is action required?",
  "How far must callers keep away from a fallen conductor?",
  "How do I bake sourdough bread? (out-of-scope refusal test)",
];

function renderAnswerWithClickableCitations(
  answer: string,
  citations: Citation[],
  onSelectCitation: (citation: Citation) => void,
) {
  const parts = answer.split(/(\[[^\]]+\])/g);
  return parts.map((part, idx) => {
    if (part.startsWith("[") && part.endsWith("]")) {
      const matched =
        citations.find(
          (c) =>
            (c.chunk_id && part.includes(c.chunk_id)) ||
            (c.doc_title && part.includes(c.doc_title)),
        ) ?? citations[0];

      if (matched) {
        return (
          <button
            key={idx}
            type="button"
            onClick={() => onSelectCitation(matched)}
            className="mx-0.5 inline-flex items-center rounded border border-sky-500/50 bg-sky-500/15 px-1.5 py-0.5 font-mono text-[11px] text-sky-300 hover:bg-sky-500/30"
          >
            {part}
          </button>
        );
      }
    }
    return <span key={idx}>{part}</span>;
  });
}

export function KnowledgePage() {
  const { hasRole } = useAuth();
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<ChatMessage[]>([]);
  const [activeCitation, setActiveCitation] = useState<Citation | null>(null);

  const canListDocs = hasRole("engineer", "admin");

  const docsQuery = useQuery({
    queryKey: ["knowledge-documents"],
    queryFn: () => apiClient.listDocuments(),
    enabled: canListDocs,
  });

  const askMutation = useMutation({
    mutationFn: (q: string) => apiClient.askKnowledge({ question: q }),
    onSuccess: (res, q) => {
      setHistory((prev) => [
        { id: `${Date.now()}`, question: q, response: res },
        ...prev,
      ]);
      if (res.citations.length > 0) {
        setActiveCitation(res.citations[0]);
      }
      setQuestion("");
    },
  });

  function submitQuestion(qText: string) {
    const trimmed = qText.trim();
    if (!trimmed) return;
    askMutation.mutate(trimmed);
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-white">Knowledge Assistant (Hybrid RAG)</h1>
        <p className="text-xs text-slate-400">
          Dense + BM25 + RRF + Cross-Encoder Reranking over current SOPs with inline clickable citations &amp; refusal enforcement
        </p>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        {/* Left: Chat & Answers */}
        <div className="xl:col-span-8 space-y-4">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submitQuestion(question);
            }}
            className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 space-y-3"
          >
            <div className="flex flex-wrap gap-1.5">
              {SAMPLE_QUESTIONS.map((sq) => (
                <button
                  key={sq}
                  type="button"
                  onClick={() => submitQuestion(sq)}
                  className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-300 hover:border-sky-500/60"
                >
                  {sq}
                </button>
              ))}
            </div>

            <div className="flex gap-2">
              <input
                type="text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ask a question about GridSense SOPs, feeder trips, safety hazards, or standards..."
                className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={askMutation.isPending || !question.trim()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-sky-400 disabled:opacity-50"
              >
                <Send className="h-4 w-4" />
                Ask
              </button>
            </div>

            {askMutation.isPending && <LoadingState label="Retrieving SOPs & reranking..." />}
            {askMutation.isError && <ErrorBanner error={askMutation.error} />}
          </form>

          {history.length === 0 ? (
            <EmptyState
              title="Ask an SOP question"
              description="Answers include clickable [doc_title, page, chunk_id] citations. Out-of-scope questions trigger an explicit refusal."
            />
          ) : (
            <div className="space-y-4">
              {history.map((item) => (
                <div
                  key={item.id}
                  className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3"
                >
                  <div className="text-xs font-semibold text-sky-300">Q: {item.question}</div>

                  {item.response.refused ? (
                    <div className="rounded-lg border border-amber-700/70 bg-amber-950/30 p-3.5 text-sm text-amber-100">
                      <div className="flex items-center gap-2 font-semibold text-amber-200">
                        <ShieldAlert className="h-4 w-4 text-amber-400" />
                        Refusal Enforced — Insufficient SOP Evidence
                      </div>
                      <p className="mt-1">{item.response.answer}</p>
                      {item.response.reason && (
                        <p className="mt-1 text-xs text-amber-200/80 font-mono">
                          Reason: {item.response.reason}
                        </p>
                      )}
                    </div>
                  ) : (
                    <div className="text-sm text-slate-100 leading-relaxed">
                      {renderAnswerWithClickableCitations(
                        item.response.answer,
                        item.response.citations,
                        setActiveCitation,
                      )}
                    </div>
                  )}

                  {item.response.citations.length > 0 && (
                    <div className="pt-2 border-t border-slate-800 flex flex-wrap items-center gap-2">
                      <span className="text-[11px] text-slate-400">Sources:</span>
                      {item.response.citations.map((cit, i) => (
                        <button
                          key={i}
                          type="button"
                          onClick={() => setActiveCitation(cit)}
                          className={[
                            "inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-mono transition-colors",
                            activeCitation?.chunk_id === cit.chunk_id
                              ? "border-sky-400 bg-sky-500/20 text-sky-200"
                              : "border-slate-700 bg-slate-950 text-slate-300 hover:border-sky-500/50",
                          ].join(" ")}
                        >
                          <FileText className="h-3 w-3" />
                          {cit.doc_title ?? cit.document} · p.{cit.page} ({cit.score.toFixed(2)})
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Right: Citation Inspector + Indexed Documents */}
        <div className="xl:col-span-4 space-y-6">
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <BookOpen className="h-4 w-4 text-sky-400" />
              Citation Inspector
            </div>
            {activeCitation ? (
              <div className="space-y-2 text-xs">
                <div className="font-semibold text-sky-300">{activeCitation.document}</div>
                <div className="text-slate-400">
                  Section: <span className="text-slate-200">{activeCitation.section}</span>
                </div>
                <div className="flex items-center gap-3 font-mono text-[11px] text-slate-300">
                  <span>Page {activeCitation.page}</span>
                  <span>Chunk: {activeCitation.chunk_id ?? "—"}</span>
                  <span>Rerank: {activeCitation.score.toFixed(4)}</span>
                </div>
                <blockquote className="rounded-lg border border-slate-800 bg-slate-950 p-3 text-slate-200 leading-relaxed">
                  {activeCitation.snippet}
                </blockquote>
              </div>
            ) : (
              <p className="text-xs text-slate-400">
                Click any inline citation badge in an answer to inspect the exact SOP page, section, and chunk snippet.
              </p>
            )}
          </div>

          {canListDocs && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
              <div className="text-sm font-semibold text-white">SOP Corpus Versions</div>
              {docsQuery.isLoading ? (
                <LoadingState label="Loading SOP manifest..." />
              ) : docsQuery.isError ? (
                <DegradedBanner details="Could not load /api/v1/documents manifest." />
              ) : (
                <div className="space-y-1.5 max-h-72 overflow-y-auto">
                  {docsQuery.data?.items.map((d) => (
                    <div
                      key={`${d.doc_id}-${d.version}`}
                      className="flex items-center justify-between rounded border border-slate-800 bg-slate-950/70 px-3 py-1.5 text-xs"
                    >
                      <div className="truncate pr-2">
                        <span className="font-mono text-sky-300">{d.doc_id}</span>{" "}
                        <span className="text-slate-300">v{d.version}</span>
                      </div>
                      <span
                        className={
                          d.status === "current"
                            ? "rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-300"
                            : "rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] text-rose-300"
                        }
                      >
                        {d.status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
