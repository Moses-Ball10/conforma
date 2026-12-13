export type FieldType = "string" | "number" | "boolean";
export type Severity = "info" | "warning" | "error";
export type RuleType = "required" | "regex" | "equals" | "date_window" | "formula" | "csv_lookup" | "dataset_row_compare";
export type RunStatus = "IMPORTING" | "REJECTED_PREFLIGHT" | "NEEDS_REVIEW" | "APPROVED" | "EXPORTED" | "PURGED";

export type CompareOperator = "==" | "!=" | "<=" | "<" | ">=" | ">" | "contains";

export interface DatasetRowMapping {
  field: string;
  column: string;
  operator: CompareOperator;
  tolerance?: number;
  case_sensitive?: boolean;
}

export interface DatasetFirstRow {
  dataset_id: string;
  dataset_name: string;
  row_count: number;
  columns: { name: string; original: string; type: string }[];
  key: string | null;
  row: Record<string, any> | null;
}

export interface FieldSpec {
  name: string;
  label: string;
  section: string;
  type: FieldType;
  description: string;
}

export interface RuleSpec {
  id: string;
  type: RuleType;
  field: string | null;
  enabled: boolean;
  severity: Severity;
  automation_blocker: boolean;
  description: string;
  message: string;
  params: Record<string, any>;
}

export interface QueueCounts {
  importing: number;
  to_review: number;
  approved: number;
  exported: number;
  rejected: number;
  purged: number;
  total: number;
}

export interface Queue {
  id: string;
  name: string;
  description: string;
  schema_json: FieldSpec[];
  rules_json: RuleSpec[];
  min_confidence: number;
  zero_retention_mode: boolean;
  auto_purge_ttl_hours: number;
  created_at: string;
  updated_at: string;
  counts: QueueCounts;
}

export interface RunSummary {
  id: string;
  queue_id: string;
  filename: string;
  status: RunStatus;
  status_detail: string | null;
  created_at: string;
  updated_at: string;
  preview: Record<string, any>;
  error_count: number;
  warning_count: number;
  duplicate: boolean;
  page_count: number;
  has_export: boolean;
}

export interface ExtractedField {
  value: any;
  confidence: number | null;
  model_confidence?: number | null;
  evidence_quote?: string | null;
  page: number | null;
  bbox: [number, number, number, number] | null;
  grounding_score?: number | null;
  source: "ai" | "human" | "repair" | "missing";
  original_value?: any;
  purged?: boolean;
}

export interface RuleResult {
  rule_id: string;
  type: string;
  field: string | null;
  fields: string[];
  passed: boolean;
  skipped: boolean;
  severity: Severity;
  automation_blocker: boolean;
  message: string;
  description?: string;
  details?: Record<string, any>;
  source?: "rule" | "system" | "confidence";
}

export interface LookupMatch {
  rule_id: string;
  dataset_id: string;
  dataset_name: string;
  field: string;
  query: string;
  match_type: "exact" | "fuzzy" | "ambiguous" | "none";
  score: number | null;
  matched_key: string | null;
  row: Record<string, any> | null;
  candidates: { key: string; score: number; row: Record<string, any> }[];
  stale: boolean;
  days_since_update: number;
  passed: boolean;
  message: string;
  compare?: { field: string; operator: string; column: string; left: number | null; right: number | null; tolerance: number };
  mode?: "first_row";
  comparisons?: {
    field: string;
    field_label: string;
    column: string;
    operator: string;
    tolerance?: number;
    extracted: any;
    expected: any;
    passed: boolean;
    reason: string;
  }[];
}

export interface PageImage {
  page: number;
  width: number;
  height: number;
  blur_score?: number | null;
}

export interface RunDetail {
  id: string;
  queue_id: string;
  filename: string;
  content_type: string;
  status: RunStatus;
  status_detail: string | null;
  sha256_hash: string;
  preflight_json: Record<string, any>;
  page_images_json: PageImage[];
  extracted_json: Record<string, ExtractedField>;
  rule_results_json: RuleResult[];
  lookup_matches_json: Record<string, LookupMatch>;
  retry_count: number;
  processing_ms: number | null;
  created_at: string;
  updated_at: string;
  confirmed_at: string | null;
  queue: Queue;
  can_confirm: boolean;
  blocking_errors: string[];
}

export interface Word {
  t: string;
  b: [number, number, number, number];
}

export interface RevalidateResponse {
  extracted_json: Record<string, ExtractedField>;
  rule_results_json: RuleResult[];
  lookup_matches_json: Record<string, LookupMatch>;
  can_confirm: boolean;
  blocking_errors: string[];
  projected_status: RunStatus;
  latency_ms: number;
}

export interface ConfirmResponse {
  run: RunSummary;
  export: Record<string, any>;
  export_csv: string;
  purged: boolean;
  deletion_receipt: Record<string, any> | null;
}

export interface Dataset {
  id: string;
  queue_id: string;
  name: string;
  primary_key_column: string;
  columns_json: { name: string; original: string; type: string }[];
  row_count: number;
  created_at: string;
  updated_at: string;
  days_since_update: number;
  stale: boolean;
}

export interface DatasetPreview {
  upload_token: string;
  filename: string;
  columns: { name: string; original: string; type: string; decimal_separator: string | null }[];
  preview_rows: Record<string, any>[];
  row_count: number;
  suggested_key: string | null;
}

export interface LookupTest {
  query: string;
  normalized: string;
  match_type: "exact" | "fuzzy" | "ambiguous" | "none";
  best: { key: string; score: number; row: Record<string, any> } | null;
  candidates: { key: string; score: number; row: Record<string, any> }[];
  latency_ms: number;
  stale: boolean;
}

export interface Preset {
  key: string;
  name: string;
  description: string;
  field_count: number;
  rule_count: number;
}

export interface Stats {
  queue_id: string;
  totals: Record<string, number>;
  processed: number;
  straight_through: number;
  straight_through_rate: number;
  avg_processing_ms: number | null;
  top_failing_rules: { rule_id: string; count: number; severity: Severity; type: string; description: string }[];
  field_accuracy: { field: string; label: string; confirmed_documents: number; corrections: number; accuracy: number | null }[];
  corrections_total: number;
  tva_checked_da: number | null;
  tva_at_risk_da: number | null;
  tva_documents: number;
  tva_at_risk_documents: number;
}

export interface AuditLog {
  id: string;
  run_id: string | null;
  queue_id: string | null;
  action: string;
  details_json: Record<string, any>;
  created_at: string;
}

export interface Health {
  database: boolean;
  redis: boolean;
  pg_trgm?: boolean;
  ollama?: {
    reachable: boolean;
    model?: string;
    model_available?: boolean;
    capabilities?: string[];
    cloud_models_blocked?: string[];
    version?: string | null;
    error?: string | null;
  };
}
