import type {
  AgentRunMetrics,
  HealthInfo,
  IncidentScenario,
  Metric,
  PostmortemDetail,
  PostmortemSummary,
  QueuedIncident,
  QueuedIncidentDetail,
  RagSearchResult,
  Runbook,
  SimulatorStatus,
} from "@/types/sentinel";

export const API_BASE_URL = (import.meta.env.VITE_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }

  return response.json() as Promise<T>;
}

export const api = {
  getHealth: () => request<HealthInfo>("/api/health"),

  // Real v3 multi-incident queue, HITL & telemetry endpoints
  listIncidentQueue: (status?: string) =>
    request<QueuedIncident[]>(`/api/incidents/active${status ? `?status=${encodeURIComponent(status)}` : ""}`),

  getIncidentDetail: (incidentId: string) =>
    request<QueuedIncidentDetail>(`/api/incidents/active/${encodeURIComponent(incidentId)}`),

  investigateIncident: (incidentId: string) =>
    request<{ incident: QueuedIncidentDetail; postmortem_id: string | null; interrupted: boolean }>(
      `/api/incidents/active/${encodeURIComponent(incidentId)}/investigate`,
      { method: "POST" }
    ),

  approveIncident: (incidentId: string, operator: string, comment: string, dryRun: boolean) =>
    request<{ incident: QueuedIncidentDetail; execution: Record<string, unknown> | null; verification: Record<string, unknown> | null }>(
      `/api/incidents/active/${encodeURIComponent(incidentId)}/approve`,
      {
        method: "POST",
        body: JSON.stringify({ operator, comment, dry_run: dryRun }),
      }
    ),

  rejectIncident: (incidentId: string, operator: string, comment: string) =>
    request<{ incident: QueuedIncidentDetail }>(
      `/api/incidents/active/${encodeURIComponent(incidentId)}/reject`,
      {
        method: "POST",
        body: JSON.stringify({ operator, comment }),
      }
    ),

  sendTestAlertmanagerWebhook: (alertname: string, service: string, severity: string, description: string, fingerprint: string) =>
    request<{ received: number; results: Array<{ action: string; incident_id: string; alert_count: number }> }>(
      "/api/webhooks/alertmanager",
      {
        method: "POST",
        body: JSON.stringify({
          alerts: [
            {
              status: "firing",
              labels: { alertname, service, severity },
              annotations: { description },
              fingerprint,
            },
          ],
        }),
      }
    ),

  getAgentMetrics: () => request<AgentRunMetrics>("/api/runs/metrics"),

  // Simulator & legacy dashboard routes
  listIncidents: () => request<IncidentScenario[]>("/api/incidents"),

  createCustomIncident: (payload: {
    id: string;
    name: string;
    severity: string;
    service: string;
    description: string;
    logs: string[];
  }) =>
    request<{ status: string; incident_id: string }>("/api/incidents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteCustomIncident: (incidentId: string) =>
    request<{ status: string; incident_id: string }>(`/api/incidents/${encodeURIComponent(incidentId)}`, {
      method: "DELETE",
    }),

  getSimulatorStatus: () => request<SimulatorStatus>("/api/simulator/status"),

  triggerIncident: (incidentId: string) =>
    request<{ status: string; incident_id: string; state: SimulatorStatus }>("/api/simulator/trigger", {
      method: "POST",
      body: JSON.stringify({ incident_id: incidentId }),
    }),

  resolveIncident: () =>
    request<{ status: string; had_active: boolean; state: SimulatorStatus }>("/api/simulator/resolve", {
      method: "POST",
    }),

  listRunbooks: () => request<Runbook[]>("/api/runbooks"),

  upsertRunbook: (payload: { id: string; title: string; category: string; tags: string; content: string }) =>
    request<Runbook[]>("/api/runbooks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteRunbook: (runbookId: string) =>
    request<{ status: string; id: string; runbooks: Runbook[] }>(
      `/api/runbooks/${encodeURIComponent(runbookId)}`,
      { method: "DELETE" }
    ),

  searchRunbooks: (query: string, k = 3, mode: "hybrid" | "bm25" | "tfidf" | "dense" = "hybrid") =>
    request<RagSearchResult[]>("/api/rag/search", {
      method: "POST",
      body: JSON.stringify({ query, k, mode }),
    }),

  listPostmortems: () => request<PostmortemSummary[]>("/api/postmortems"),

  getPostmortem: (id: string) => request<PostmortemDetail>(`/api/postmortems/${encodeURIComponent(id)}`),

  deletePostmortem: (id: string) =>
    request<{ status: string; id: string }>(`/api/postmortems/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),

  interpretVoice: (transcript: string, activeIncidentId?: string | null, availableIncidents?: string[]) =>
    request<{ intent: string; params: Record<string, string>; mode?: string; model?: string }>(
      "/assistant/interpret",
      {
        method: "POST",
        body: JSON.stringify({
          transcript,
          active_incident_id: activeIncidentId || null,
          available_incidents: availableIncidents || [],
        }),
      }
    ),

  askAssistant: (question: string, activeIncident?: IncidentScenario | null, metricsSummary?: Metric | null) =>
    request<{ answer: string; mode?: string; model?: string }>("/assistant/query", {
      method: "POST",
      body: JSON.stringify({
        question,
        active_incident: activeIncident || null,
        metrics_summary: metricsSummary || null,
      }),
    }),

  swarmStreamUrl: () => `${API_BASE_URL}/api/swarm/analyze`,
};
