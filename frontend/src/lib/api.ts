export interface HealthResponse {
  status: string;
  app_db: { dialect: string; connected: boolean; journal_mode?: string | null };
  upstream_connector: {
    connector_type: string;
    dialect: string;
    read_only: boolean;
    connected: boolean;
    engine_version?: string;
    db_path?: string;
  };
  llm_mode: string;
}

export interface ColumnMeta {
  column_name: string;
  data_type: string;
  is_nullable: boolean;
  ordinal_position: number;
  is_sensitive: boolean;
  description?: string | null;
}

export interface EnumProfile {
  column_name: string;
  distinct_count: number;
  top_values_json: { value: string; count: number; ratio: number }[];
  profiled_at: string;
}

export interface TrustState {
  status: "healthy" | "warning" | "blocked" | string;
  summary: string;
  blocking_reasons_json: Record<string, unknown>[];
  warning_reasons_json: Record<string, unknown>[];
  executed_sql_count: number;
  last_checked_at: string;
}

export interface TableMeta {
  id: number;
  schema_name: string;
  table_name: string;
  table_type: string;
  row_count: number;
  time_column?: string | null;
  primary_key_column?: string | null;
  latest_data_at?: string | null;
  last_synced_at: string;
  columns: ColumnMeta[];
  enum_profiles: EnumProfile[];
  trust_state?: TrustState | null;
}

export interface SemanticField {
  field_type: string;
  name: string;
  label: string;
  data_type: string;
  expr: string;
  filters_json: string[];
  synonyms_json: string[];
  description: string;
  is_certified: boolean;
}

export interface SemanticModel {
  id: number;
  name: string;
  source_schema: string;
  source_table: string;
  description: string;
  status: string;
  broken_reason?: string | null;
  updated_at: string;
  fields: SemanticField[];
}

export interface ChatAskResponse {
  status: string;
  audit_log_id?: number;
  mode?: string;
  answer: string;
  trust_gate?: {
    status: string;
    ai_allowed: boolean;
    requires_warning?: boolean;
    latest_data_at?: string | null;
    blocking_reasons: Record<string, unknown>[];
    warning_reasons: Record<string, unknown>[];
  };
  intent?: Record<string, unknown>;
  compiled_sql?: string;
  dialect?: string;
  tables_used?: string[];
  applied_rls?: string[];
  masked_columns?: string[];
  metrics_explained?: {
    name: string;
    label: string;
    type: string;
    expr: string;
    filters: string[];
    description: string;
  }[];
  columns?: string[];
  rows?: Record<string, unknown>[];
  row_count?: number;
  cache_hit?: boolean;
  elapsed_ms?: number;
  chart?: {
    chart_type: string;
    reason?: string;
    option?: Record<string, unknown>;
    cards?: { metric: string; value: unknown }[];
  };
  retrieval_trace?: Record<string, unknown>;
}

export interface SqlCopilotResponse {
  status: "needs_clarification" | "ready" | "validation_error";
  requirement: string;
  model_name?: string;
  target_dialect?: string;
  message?: string;
  error?: string;
  candidate_tables?: string[];
  clarification_questions?: {
    key: string;
    question: string;
    options: string[];
    recommended_default: string;
  }[];
  applied_clarifications?: Record<string, string>;
  analysis_steps?: string[];
  generated_sql?: string;
  ast_summary?: Record<string, unknown>;
  verification?: {
    readonly_ast_passed: boolean;
    explain_valid: boolean;
    explain_error?: string | null;
    explain_plan?: string;
    sample_row_count: number;
    sample_elapsed_ms: number;
    sample_error?: string | null;
  };
  sample_preview?: {
    columns: string[];
    rows: Record<string, unknown>[];
  };
  dbt_artifact?: {
    model_file: string;
    model_sql: string;
    schema_yml: string;
  };
  suggested_quality_checks?: {
    column: string;
    check: string;
    sql_hint: string;
  }[];
}

export interface MetricDocSummary {
  id: number;
  doc_key: string;
  title: string;
  doc_type: string;
  target_table?: string | null;
  version: number;
  status: string;
  updated_at: string;
}

export interface MetricDocDetail extends MetricDocSummary {
  source_sql?: string | null;
  ast_summary_json: Record<string, unknown>;
  markdown_content: string;
  previous_markdown?: string | null;
  diff_from_previous?: string;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`HTTP ${res.status}: ${text}`);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => requestJson<HealthResponse>("/health"),
  syncMetadata: () => requestJson<Record<string, unknown>>("/api/v1/metadata/sync", { method: "POST" }),
  listTables: () => requestJson<TableMeta[]>("/api/v1/metadata/tables"),
  runQuality: (table_name?: string) =>
    requestJson<Record<string, unknown>>("/api/v1/quality/run", {
      method: "POST",
      body: JSON.stringify(table_name ? { table_name } : {}),
    }),
  syncSemantic: () => requestJson<Record<string, unknown>>("/api/v1/semantic/sync", { method: "POST" }),
  listSemanticModels: () => requestJson<SemanticModel[]>("/api/v1/semantic/models"),
  chatAsk: (payload: { question: string; session_id: string; user_role: string }) =>
    requestJson<ChatAskResponse>("/api/v1/chat/ask", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  chatFeedback: (payload: { audit_log_id: number; feedback: "up" | "down"; note?: string }) =>
    requestJson<Record<string, unknown>>("/api/v1/chat/feedback", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  analyzeSqlCopilot: (payload: {
    requirement: string;
    target_dialect: "duckdb" | "doris" | "trino";
    clarifications?: Record<string, string>;
    use_defaults?: boolean;
  }) =>
    requestJson<SqlCopilotResponse>("/api/v1/sql-copilot/analyze", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listDocs: () => requestJson<MetricDocSummary[]>("/api/v1/docs"),
  getDoc: (docKey: string) =>
    requestJson<MetricDocDetail>(`/api/v1/docs/${encodeURIComponent(docKey)}`),
  generateSqlDoc: (payload: { doc_key: string; title: string; sql: string; dialect?: string }) =>
    requestJson<MetricDocDetail>("/api/v1/docs/generate-from-sql", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  generateTableDoc: (tableName: string) =>
    requestJson<MetricDocDetail>(`/api/v1/docs/generate-from-table/${encodeURIComponent(tableName)}`, {
      method: "POST",
    }),
  certifyDoc: (
    docKey: string,
    register_terms: {
      term: string;
      target_model: string;
      target_field: string;
      canonical_value: string;
    }[]
  ) =>
    requestJson<Record<string, unknown>>(`/api/v1/docs/${encodeURIComponent(docKey)}/certify`, {
      method: "POST",
      body: JSON.stringify({ register_terms }),
    }),
};
