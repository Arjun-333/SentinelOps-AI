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
  runbooks_count: number;
  custom_incidents_count: number;
  postmortems_count: number;
  llm_configured: boolean;
  llm_model: string | null;
  llm_provider: string;
}

export interface CustomIncidentDraft {
  id: string;
  name: string;
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  service: string;
  description: string;
  logs: string;
}
