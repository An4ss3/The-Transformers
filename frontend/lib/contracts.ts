export type Mode = "deterministic" | "simulation" | "live";
export type Route = "automatic" | "human_review" | "fraud_review";
export type Coverage = "covered" | "not_covered" | "undetermined";
export type Risk = "low" | "high" | "unknown";
export type Fact = { evidence_id: string; value: unknown; currency: string | null; status: string | null };

export type Claim = {
  claim_id: string;
  source_file: string;
  incident_type: string | null;
  incident_date: string | null;
  declared_amount: number | null;
  attachment_count: number;
  image_count: number;
  document_count: number;
};

export type Run = {
  run_id: string;
  claim_id: string;
  created_at: string;
  status: string;
  input_origin: "catalogue" | "upload" | "other";
  marker: string;
  published: boolean;
  validation_status: string;
  requested_mode: Mode;
  simulated: boolean;
  coverage_decision: Coverage | null;
  route: Route | null;
  fraud_risk: Risk | null;
  fraud_score: number | null;
  fraud_concern: string | null;
  eligible_amount_eur: number | null;
  confidence: number | null;
  facts: {
    incident_type?: string;
    incident_date?: string;
    declared_amount?: number;
    declared_currency?: string | null;
    documented_repair_amounts?: Fact[];
  };
  errors: string[];
  missing_evidence: string[];
  modalities: { modality: string; status: string; observed: boolean; simulated: boolean; live: boolean; evidence_count: number }[];
  timings_ms: Record<string, number>;
};

export type LivePlan = {
  gemini_configured: boolean;
  model: string | null;
  image_requests: number;
  document_requests_max: number;
  max_attempts: number;
};

export type Workspace = { claims: Claim[]; runs: Run[]; online: boolean };

export type Evidence = {
  evidence_id: string;
  source_type: string;
  field: string | null;
  value: unknown;
  confidence: number;
  extraction_method: string | null;
  source_ref: string | null;
  claim: string;
  role: string;
  cited_by_decision: boolean;
  simulated: boolean;
  attachment_id: string | null;
  quality: string | null;
  observation_status: string | null;
  model_input_size: [number, number] | null;
  bbox: {
    x_min: number; x_max: number; y_min: number; y_max: number; coordinate_system: string;
  } | null;
};
export type EvidenceResponse = { evidence: Evidence[]; official_evidence_store: unknown };

export type DecisionResponse = {
  decision: {
    claim_id: string; decision: Coverage; route: Route; fraud_risk: Risk;
    fraud_score: number | null; eligible_amount_eur: number | null;
    citations: string[]; explanation: string;
  };
  metadata: { marker: string; published: boolean; validation_status: string };
};

export type ReasoningResponse = {
  reasoning: { rule_id: string; statement: string; evidence_ids: string[] }[];
  findings: {rule_id: string; explanation: string; evidence_ids: string[]}[];
  clauses: { rule_ids: string[]; case_evidence_ids: string[]; effect: string; evidence_id: string | null; clause_id: string; title: string | null; applicability: string; explanation: string; cited_by_decision: boolean }[];
  fraud: {
    contributions: { rule_id: string; category: string; weight: number; evidence_ids: string[] }[];
    thresholds: {low_below: number; high_at_or_above: number};
    suppressed: {rule_id: string; reason: string}[];
    ineligible: {rule_id: string; reason: string}[];
    missing_prerequisites: string[];
  } | null;
  recommended_actions: { priority: string; requested_information: string; reason: string }[];
};

export type GraphResponse = {
  nodes: { id: string; label: string; source_type: string }[];
  edges: { relation_id: string; source: string; target: string; type: string }[];
};

export type AuditResponse = {
  snapshot_digest?: string | null;
  stages: { stage: string; status: string; duration_ms: number | null; detail: string | null }[];
};

type ScenarioOutcome = { coverage_decision: Coverage | null; eligible_amount_eur: number | null; route: Route; fraud_score: number | null };

export type WhatIf = {
  changes: {kind: string; evidence_id?: string; value?: unknown}[];
  remaining_material_findings?: string[];
  removed_material_findings: string[];
  changed_fields: string[];
  original: ScenarioOutcome;
  hypothetical_outcome: ScenarioOutcome;
  hypothetical_explanation: string | null;
};

export type Evaluation = {
  experiments: {name: string; result: string}[];
  commit: string;
  system: string;
  total: number;
  conforming: number;
  accepted: number;
  rejected12: number;
  rejected123: number;
  invalid: number;
  timings: { label: string; count: number; median: number | null; p95: number | null }[];
};

export type ImagePreview = {
  attachment_id: string;
  file_name: string;
  width: number;
  height: number;
  has_original: boolean;
};

export type ScenarioOptions = {
  parts: string[];
  damage_types: string[];
  severities: string[];
  image_qualities: string[];
};

export type AssistantReply = {
  answer: string;
  citations: string[];
  result:
    | { kind: "run"; run: Run }
    | { kind: "download"; name: string; payload: unknown }
    | { kind: "replay"; identical: boolean }
    | { kind: "what_if"; outcome: WhatIf }
    | null;
};
