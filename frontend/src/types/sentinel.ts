export interface IncidentScenario {
  id: string;
  name: string;
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" | string;
  service: string;
  description: string;
  is_custom?: boolean;
}

export interface Metric {
  cpu: number;
  memory: number;
  db_connections: number;
  latency: number;
  error_rate: number;
}

export interface Alert {
  id: string;
  name: string;
  severity: string;
  service: string;
  description: string;
  triggered_at: string;
}

export interface LogLine {
  timestamp: string;
  level: string;
  service: string;
  message: string;
}

export interface SimulatorStatus {
  active_incident: IncidentScenario | null;
  elapsed_seconds: number;
  metrics: Record<string, Metric>;
  alerts: Alert[];
  logs: LogLine[];
}

export interface SwarmConversation {
  agent: string;
  message: string;
  timestamp: string;
  mode?: "llm" | "fallback" | "rag-local" | string;
}

export interface Runbook {
  id: string;
  title: string;
  category: string;
  tags: string[];
  content: string;
  updated_at?: string;
  score?: number;
}

export interface RagSearchResult {
  score: number;
  mode?: string;
  doc: Runbook;
}

export interface PostmortemSummary {
  id: string;
  incident_id: string;
  incident_name: string;
  service: string;
  severity: string;
  mode: string;
  model?: string | null;
  confidence: number;
  created_at: string;
}

export interface PostmortemDetail extends PostmortemSummary {
  detection_report: Record<string, unknown> | null;
  rca_report: Record<string, unknown> | null;
  retrieved_docs: Runbook[];
  remediation: string;
  postmortem_markdown: string;
  conversations: SwarmConversation[];
  ssh_commands: string[];
}

export interface HealthInfo {
  status: string;
  version?: string;
  runbooks_count: number;
  custom_incidents_count: number;
  postmortems_count: number;
  incidents_queue_count?: number;
  llm_configured: boolean;
  llm_model: string | null;
  llm_provider: string;
  embeddings_configured?: boolean;
  embedding_model?: string | null;
  auth_enforced?: boolean;
}

export interface CustomIncidentDraft {
  id: string;
  name: string;
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  service: string;
  description: string;
  logs: string;
}

// ---------------------------------------------------------------------------
// Real v3 Multi-Incident Queue, HITL Approval & Agent Telemetry Types
// ---------------------------------------------------------------------------
export interface ToolCallRecord {
  tool: string;
  args?: Record<string, unknown>;
  ok: boolean;
  latency_ms?: number;
  summary?: string;
  error?: string | null;
  mode?: string;
}

export interface NodeTelemetryRecord {
  node_name: string;
  mode: string;
  model?: string | null;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  est_cost_usd: number;
  status: string;
  error?: string | null;
}

export interface ProposedAction {
  action_type: "reset_demo_fault" | "restart_container" | "manual_review" | string;
  target: string;
  rationale: string;
  expected_outcome: string;
  rollback_plan: string;
}

export interface ApprovalRecord {
  id: number;
  decision: "approved" | "rejected" | string;
  operator: string;
  comment: string;
  dry_run: boolean;
  action: ProposedAction | null;
  created_at: string;
}

export interface QueuedIncident {
  id: string;
  fingerprint: string;
  source: string;
  title: string;
  service: string;
  severity: string;
  status: string;
  description: string;
  alert_count: number;
  thread_id: string | null;
  postmortem_id: string | null;
  resolution_note: string | null;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface QueuedIncidentDetail extends QueuedIncident {
  detection_report: Record<string, unknown> | null;
  rca_report: Record<string, unknown> | null;
  retrieved_docs: Runbook[];
  proposed_action: ProposedAction | null;
  tool_calls: ToolCallRecord[];
  node_telemetry: NodeTelemetryRecord[];
  execution: Record<string, unknown> | null;
  verification: Record<string, unknown> | null;
  conversations: SwarmConversation[];
  remediation: string;
  approvals: ApprovalRecord[];
}

export interface AgentRunMetrics {
  total_node_runs: number;
  llm_runs: number;
  fallback_runs: number;
  error_runs: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  avg_latency_ms: number;
  by_node: Array<{
    node_name: string;
    runs: number;
    avg_latency_ms: number;
    input_tokens: number;
    output_tokens: number;
    total_cost_usd: number;
  }>;
  by_model: Array<{
    model: string;
    runs: number;
    input_tokens: number;
    output_tokens: number;
    total_cost_usd: number;
  }>;
}
