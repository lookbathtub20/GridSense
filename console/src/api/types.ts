export type UserRole = "operator" | "engineer" | "planner" | "admin";

export interface ApiErrorEnvelope {
  code: string;
  message: string;
  request_id: string;
}

export interface TokenOut {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface UserOut {
  username: string;
  role: UserRole;
}

// ---------- Platform & MLOps ----------
export interface PipelineRun {
  run_id: string;
  status: string;
  started: string;
  rows_in: number;
  rows_quarantined: number;
}

export interface PipelineStatusOut {
  runs: PipelineRun[];
  bronze_blobs: Record<string, number>;
}

export interface DriftItem {
  model: string;
  feature: string;
  psi: number;
  status: "stable" | "moderate_drift" | "major_drift" | string;
}

export interface DriftReportOut {
  items: DriftItem[];
}

export interface ModelItem {
  name: string;
  champion: string | null;
  challenger: string | null;
  metric: number | null;
}

export interface ModelListOut {
  models: ModelItem[];
}

export interface BronzeUploadOut {
  blob_path: string;
  sha256_hash: string;
  file_size_bytes: number;
  status: string;
  skipped: boolean;
}

// ---------- Anomaly Intelligence ----------
export interface AnomalyItem {
  meter_id: string;
  score: number;
  rank: number;
  reasons: string[];
  model_version: string;
  run_id: string;
  scored_at: string;
  feeder_id?: string | null;
  category?: string | null;
  inspection_status?: string;
}

export interface AnomalyListOut {
  items: AnomalyItem[];
  model_version: string;
  run_id?: string | null;
  scored_at?: string | null;
  latest_reading_ts?: string | null;
  data_stale?: boolean;
  categories?: string[];
}

export interface AnomalyDetailOut {
  meter_id: string;
  feeder_id: string;
  category: string;
  history_kwh: number[];
  peer_band_kwh: number[];
  features: Record<string, unknown>;
}

export type InspectionOutcome = "confirmed" | "false_positive" | "no_issue" | "access_denied";

export interface FeedbackIn {
  outcome: InspectionOutcome;
  inspector: string;
  notes?: string;
}

export interface FeedbackOut {
  inspection_id: string;
  status: string;
}

// ---------- Forecasting ----------
export interface HistoryPoint {
  ts_start: string;
  load_kw: number;
  is_estimated: boolean;
}

export interface ForecastPoint {
  target_ts: string;
  predicted_kw: number;
}

export interface ForecastOut {
  feeder_id: string;
  model_version: string;
  issued_at: string;
  source: "database" | "on_demand";
  degraded: boolean;
  notes: string[];
  history?: HistoryPoint[];
  points: ForecastPoint[];
}

export interface ForecastSummaryItem {
  feeder_id: string;
  peak_kw: number;
  peak_ts: string;
  energy_kwh: number;
}

export interface ForecastSummaryOut {
  day: string | null;
  model_version: string;
  items: ForecastSummaryItem[];
  unavailable: string[];
}

export interface AccuracyMetrics {
  wape: number;
  rmse: number;
  mae: number;
}

export interface ForecastAccuracyOut {
  feeder_id: string;
  window: string;
  n_hours: number;
  wape: number;
  rmse: number;
  mae: number;
  baselines: Record<string, AccuracyMetrics>;
  model_version: string;
}

// ---------- Knowledge Assistant ----------
export interface QuestionIn {
  question: string;
  filters?: Record<string, unknown>;
}

export interface Citation {
  document: string;
  section: string;
  page: number;
  score: number;
  snippet: string;
  doc_title?: string | null;
  chunk_id?: string | null;
}

export interface AnswerOut {
  answer: string;
  refused: boolean;
  reason?: string | null;
  citations: Citation[];
  index_version: string;
}

export interface DocOut {
  doc_id: string;
  title: string;
  version: string;
  effective: string;
  status: string;
}

export interface DocListOut {
  items: DocOut[];
}

// ---------- Operations Agent ----------
export interface ComplaintIn {
  text: string;
  consumer_ref?: string;
  area_text?: string;
  channel?: string;
}

export interface DispatchActionOut {
  action_id: string;
  run_id: string;
  crew_id: string;
  feeder_id?: string | null;
  priority_tier: string;
  approved_by: string;
  notes?: string | null;
  dispatched_at: string;
}

export interface TriagePlan {
  summary?: string;
  feeder_id?: string | null;
  fault_type?: string;
  priority_tier?: string;
  priority_score?: number;
  escalated?: boolean;
  escalation_reason?: string | null;
  requires_human_approval?: boolean;
  recommended_crew_id?: string | null;
  recommended_crew?: {
    crew_id: string;
    zone: string;
    skill?: string;
    status?: string;
    base?: string;
  } | null;
  proposed_actions?: string[];
  sop_guidance?: string | null;
  sop_citations?: Citation[];
  degraded_sources?: string[];
  forecast_peak_kw?: number | null;
  flagged_anomalies_count?: number;
}

export interface RunOut {
  run_id: string;
  status: string;
  priority_score: number;
  priority_tier?: string | null;
  feeder_id?: string | null;
  fault_type?: string | null;
  escalated: boolean;
  degraded_sources: string[];
  plan?: TriagePlan | null;
  dispatch_action?: DispatchActionOut | null;
  created_at?: string | null;
}

export interface RunListOut {
  items: RunOut[];
}

export interface StepTrace {
  step_no: number;
  tool: string;
  args: Record<string, unknown>;
  result: Record<string, unknown>;
  ts: string;
}

export interface RunDetailOut {
  run_id: string;
  status: string;
  priority_score: number;
  priority_tier?: string | null;
  steps: StepTrace[];
  plan: TriagePlan;
  priority_breakdown: {
    priority_tier?: string;
    priority_score?: number;
    safety_hazard_points?: number;
    critical_load_points?: number;
    outage_overlap_points?: number;
    scope_density_points?: number;
    rationale?: string[];
  };
  degraded_sources: string[];
  dispatch_action?: DispatchActionOut | null;
}

export interface DecisionIn {
  decision: "approve" | "reject";
  approved_by?: string;
  notes?: string;
  crew_id?: string;
}

export interface BriefingOut {
  text: string;
  sources: string[];
}
