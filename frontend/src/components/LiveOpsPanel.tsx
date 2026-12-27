import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Cpu,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Wrench,
  XCircle,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { api } from "@/lib/api";
import type { AgentRunMetrics, QueuedIncident, QueuedIncidentDetail } from "@/types/sentinel";

const STATUS_BADGE: Record<string, string> = {
  open: "bg-cyber-amber/15 border-cyber-amber/40 text-cyber-amber",
  investigating: "bg-blue-500/15 border-blue-400/40 text-blue-300",
  awaiting_approval: "bg-cyber-red/15 border-cyber-red/40 text-cyber-red animate-pulse",
  remediating: "bg-purple-500/15 border-purple-400/40 text-purple-300",
  resolved: "bg-cyber-green/15 border-cyber-green/40 text-cyber-green",
  rejected: "bg-zinc-700/30 border-zinc-600 text-zinc-300",
  failed: "bg-red-900/30 border-red-500/60 text-red-300",
};

export function LiveOpsPanel() {
  const [queue, setQueue] = useState<QueuedIncident[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<QueuedIncidentDetail | null>(null);
  const [metrics, setMetrics] = useState<AgentRunMetrics | null>(null);
  const [operator, setOperator] = useState("arjun");
  const [comment, setComment] = useState("");
  const [dryRun, setDryRun] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState("");

  const refresh = useCallback(async () => {
    try {
      const [items, agg] = await Promise.all([api.listIncidentQueue(), api.getAgentMetrics()]);
      setQueue(items);
      setMetrics(agg);
      if (items.length > 0 && !selectedId) {
        setSelectedId(items[0].id);
      }
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Failed to load queue");
    }
  }, [selectedId]);

  const loadDetail = useCallback(async (id: string) => {
    try {
      const d = await api.getIncidentDetail(id);
      setDetail(d);
    } catch {
      setDetail(null);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      void refresh();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    if (selectedId) void loadDetail(selectedId);
    else setDetail(null);
  }, [selectedId, loadDetail]);

  const handleSimulateWebhook = async () => {
    setBusy("webhook");
    setStatusMsg("");
    try {
      const res = await api.sendTestAlertmanagerWebhook(
        "DemoServiceDbPoolExhausted",
        "sentinelops-demo-service",
        "critical",
        "PostgreSQL connection pool utilization exceeded 85%.",
        `ui-demo-${Date.now().toString(36)}`
      );
      const id = res.results[0]?.incident_id;
      setStatusMsg(`Ingested via /api/webhooks/alertmanager -> ${id}`);
      await refresh();
      if (id) {
        setSelectedId(id);
        await loadDetail(id);
      }
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Webhook failed");
    } finally {
      setBusy(null);
    }
  };

  const handleInvestigate = async (id: string) => {
    setBusy("investigate");
    setStatusMsg("Running async LangGraph investigation (LLM + read-only tools + hybrid RAG)...");
    try {
      const res = await api.investigateIncident(id);
      setDetail(res.incident);
      setStatusMsg(
        res.interrupted
          ? `Paused at HITL gate before execute_node (status=${res.incident.status}).`
          : `Investigation finished (status=${res.incident.status}).`
      );
      await refresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Investigation failed");
    } finally {
      setBusy(null);
    }
  };

  const handleDecision = async (decision: "approve" | "reject") => {
    if (!detail) return;
    setBusy(decision);
    setStatusMsg("");
    try {
      const res =
        decision === "approve"
          ? await api.approveIncident(detail.id, operator.trim() || "operator", comment.trim(), dryRun)
          : await api.rejectIncident(detail.id, operator.trim() || "operator", comment.trim());
      setDetail(res.incident);
      setComment("");
      setStatusMsg(
        decision === "approve"
          ? `Approved (${dryRun ? "dry-run" : "live"}) -> status=${res.incident.status}`
          : `Rejected -> status=${res.incident.status} (executor skipped)`
      );
      await refresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="col-span-1 lg:col-span-12 flex flex-col gap-4 h-full min-h-0 overflow-hidden">
      {/* Real Telemetry Strip from SQLite agent_runs */}
      <div className="glass-panel rounded-2xl p-3 border border-white/[0.06] grid grid-cols-2 md:grid-cols-6 gap-2 font-mono text-xs flex-shrink-0">
        <div className="bg-black/40 rounded-xl px-3 py-2 border border-white/[0.04]">
          <span className="text-[9px] text-gray-500 uppercase block">Node Runs</span>
          <span className="text-white font-bold text-sm">
            {metrics ? metrics.total_node_runs : "—"}
          </span>
          <span className="text-[9px] text-gray-500 ml-1.5">
            ({metrics?.llm_runs ?? 0} llm / {metrics?.fallback_runs ?? 0} fb)
          </span>
        </div>
        <div className="bg-black/40 rounded-xl px-3 py-2 border border-white/[0.04]">
          <span className="text-[9px] text-gray-500 uppercase block">Input Tokens</span>
          <span className="text-cyber-green font-bold text-sm">
            {metrics ? metrics.total_input_tokens.toLocaleString() : "—"}
          </span>
        </div>
        <div className="bg-black/40 rounded-xl px-3 py-2 border border-white/[0.04]">
          <span className="text-[9px] text-gray-500 uppercase block">Output Tokens</span>
          <span className="text-cyber-green font-bold text-sm">
            {metrics ? metrics.total_output_tokens.toLocaleString() : "—"}
          </span>
        </div>
        <div className="bg-black/40 rounded-xl px-3 py-2 border border-white/[0.04]">
          <span className="text-[9px] text-gray-500 uppercase block">Est. Total Cost</span>
          <span className="text-white font-bold text-sm">
            {metrics ? `$${metrics.total_cost_usd.toFixed(6)}` : "—"}
          </span>
        </div>
        <div className="bg-black/40 rounded-xl px-3 py-2 border border-white/[0.04]">
          <span className="text-[9px] text-gray-500 uppercase block">Avg Node Latency</span>
          <span className="text-white font-bold text-sm">
            {metrics ? `${metrics.avg_latency_ms.toFixed(0)}ms` : "—"}
          </span>
        </div>
        <div className="bg-black/40 rounded-xl px-3 py-2 border border-white/[0.04] flex items-center justify-between">
          <div>
            <span className="text-[9px] text-gray-500 uppercase block">Errors</span>
            <span className={cn("font-bold text-sm", (metrics?.error_runs ?? 0) > 0 ? "text-cyber-red" : "text-cyber-green")}>
              {metrics ? metrics.error_runs : "—"}
            </span>
          </div>
          <button
            onClick={() => void refresh()}
            className="p-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] text-gray-300 cursor-pointer"
            title="Refresh live queue & metrics"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Main Split: Multi-Incident Queue | Detail & HITL Gate */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 flex-1 min-h-0 overflow-hidden">
        {/* Left: Queue */}
        <div className="lg:col-span-4 glass-panel rounded-2xl p-4 flex flex-col gap-3 min-h-0 overflow-hidden border border-white/[0.06]">
          <div className="flex items-center justify-between border-b border-white/[0.04] pb-2 flex-shrink-0">
            <h2 className="text-xs font-mono font-bold uppercase tracking-widest text-white flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-cyber-green" /> Incident Queue ({queue.length})
            </h2>
            <button
              onClick={() => void handleSimulateWebhook()}
              disabled={busy !== null}
              className="px-2.5 py-1 rounded-lg bg-cyber-green text-black font-mono text-[10px] font-bold cursor-pointer hover:opacity-90 disabled:opacity-50"
            >
              + Alert Webhook
            </button>
          </div>

          {statusMsg && (
            <div className="text-[10px] font-mono text-cyber-amber bg-cyber-amber/10 border border-cyber-amber/30 rounded-lg px-2.5 py-1.5 flex-shrink-0">
              {statusMsg}
            </div>
          )}

          <div className="flex-1 min-h-0 overflow-y-auto flex flex-col gap-2 pr-1">
            {queue.length === 0 ? (
              <p className="text-xs font-mono text-gray-500 text-center py-8">
                No queued incidents yet. Trigger a Prometheus alert or click &ldquo;+ Alert Webhook&rdquo;.
              </p>
            ) : (
              queue.map((item) => (
                <button
                  key={item.id}
                  onClick={() => setSelectedId(item.id)}
                  className={cn(
                    "text-left p-3 rounded-xl border transition-all cursor-pointer font-mono flex flex-col gap-1.5",
                    selectedId === item.id
                      ? "bg-white/[0.06] border-cyber-green/50"
                      : "bg-black/40 border-white/[0.04] hover:border-white/[0.12]"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-bold text-white truncate">{item.title}</span>
                    <span
                      className={cn(
                        "text-[9px] px-1.5 py-0.5 rounded border uppercase font-bold flex-shrink-0",
                        STATUS_BADGE[item.status] || "bg-white/5 border-white/10 text-gray-300"
                      )}
                    >
                      {item.status.replace("_", " ")}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[10px] text-gray-400">
                    <span>{item.id} · {item.service}</span>
                    <span>×{item.alert_count} · {item.severity}</span>
                  </div>
                </button>
              ))
            )}
          </div>
        </div>

        {/* Right: Incident Detail, Tool Evidence, Node Telemetry & HITL Controls */}
        <div className="lg:col-span-8 glass-panel rounded-2xl p-4 flex flex-col gap-3 min-h-0 overflow-y-auto border border-white/[0.06] font-mono text-xs">
          {!detail ? (
            <div className="h-full flex items-center justify-center text-gray-500">
              Select an incident from the queue to inspect real tool evidence and HITL approval controls.
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.04] pb-2">
                <div>
                  <h3 className="text-sm font-bold text-white flex items-center gap-2">
                    {detail.title}
                    <span className={cn("text-[9px] px-2 py-0.5 rounded border uppercase", STATUS_BADGE[detail.status] || "")}>
                      {detail.status.replace("_", " ")}
                    </span>
                  </h3>
                  <p className="text-[10px] text-gray-400 mt-0.5">
                    {detail.id} · thread={detail.thread_id || "—"} · source={detail.source} · alerts=×{detail.alert_count}
                  </p>
                </div>

                {detail.status === "open" && (
                  <button
                    onClick={() => void handleInvestigate(detail.id)}
                    disabled={busy !== null}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-cyber-green text-black font-bold text-xs cursor-pointer disabled:opacity-50"
                  >
                    <Play className="h-3.5 w-3.5" /> {busy === "investigate" ? "Investigating..." : "Run Investigation"}
                  </button>
                )}
              </div>

              {/* Proposed Action & HITL Gate */}
              {detail.proposed_action && (
                <div className="bg-black/50 border border-cyber-amber/30 rounded-xl p-3 flex flex-col gap-2">
                  <div className="flex items-center gap-2 text-cyber-amber font-bold text-[11px] uppercase">
                    <ShieldCheck className="h-4 w-4" /> Proposed Allowlisted Action
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px]">
                    <div>
                      <span className="text-gray-500">Action:</span>{" "}
                      <span className="text-white font-bold">{detail.proposed_action.action_type}</span>
                    </div>
                    <div>
                      <span className="text-gray-500">Target:</span>{" "}
                      <span className="text-white font-bold">{detail.proposed_action.target}</span>
                    </div>
                  </div>
                  <p className="text-gray-300 text-[11px]">{detail.proposed_action.rationale}</p>
                  <p className="text-gray-400 text-[10px]">Expected SLO: {detail.proposed_action.expected_outcome}</p>

                  {detail.status === "awaiting_approval" && (
                    <div className="border-t border-white/[0.06] pt-2.5 mt-1 flex flex-col gap-2">
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                        <input
                          value={operator}
                          onChange={(e) => setOperator(e.target.value)}
                          placeholder="operator name"
                          className="bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1.5 text-white text-[11px]"
                        />
                        <input
                          value={comment}
                          onChange={(e) => setComment(e.target.value)}
                          placeholder="approval / rejection note"
                          className="md:col-span-2 bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1.5 text-white text-[11px]"
                        />
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <label className="flex items-center gap-2 text-[11px] text-gray-300 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={dryRun}
                            onChange={(e) => setDryRun(e.target.checked)}
                          />
                          Dry-run mode (log without mutating container)
                        </label>
                        <div className="flex gap-2">
                          <button
                            onClick={() => void handleDecision("reject")}
                            disabled={busy !== null}
                            className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-cyber-red/15 border border-cyber-red/40 text-cyber-red font-bold text-[11px] cursor-pointer disabled:opacity-50"
                          >
                            <XCircle className="h-3.5 w-3.5" /> Reject
                          </button>
                          <button
                            onClick={() => void handleDecision("approve")}
                            disabled={busy !== null}
                            className="flex items-center gap-1 px-3 py-1.5 rounded-lg bg-cyber-green text-black font-bold text-[11px] cursor-pointer disabled:opacity-50"
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" /> {dryRun ? "Approve (Dry-Run)" : "Approve & Execute"}
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* Real Diagnostic Tool Calls */}
              {detail.tool_calls.length > 0 && (
                <div className="bg-black/40 border border-white/[0.05] rounded-xl p-3 flex flex-col gap-1.5">
                  <div className="text-[10px] text-gray-400 uppercase font-bold flex items-center gap-1.5">
                    <Wrench className="h-3.5 w-3.5 text-cyber-green" /> Diagnostic Tool Calls ({detail.tool_calls.length})
                  </div>
                  <div className="flex flex-col gap-1">
                    {detail.tool_calls.map((tc, idx) => (
                      <div key={idx} className="flex items-center justify-between gap-2 text-[10.5px] bg-black/40 px-2 py-1 rounded border border-white/[0.03]">
                        <span className="truncate">
                          <span className={tc.ok ? "text-cyber-green font-bold" : "text-cyber-red font-bold"}>
                            {tc.ok ? "OK" : "ERR"}
                          </span>{" "}
                          <span className="text-white">{tc.tool}</span>{" "}
                          <span className="text-gray-400">{tc.summary || tc.error || ""}</span>
                        </span>
                        <span className="text-gray-500 flex-shrink-0">{tc.latency_ms ?? 0}ms</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Real Per-Node Telemetry */}
              {detail.node_telemetry.length > 0 && (
                <div className="bg-black/40 border border-white/[0.05] rounded-xl p-3 flex flex-col gap-1.5">
                  <div className="text-[10px] text-gray-400 uppercase font-bold flex items-center gap-1.5">
                    <Cpu className="h-3.5 w-3.5 text-cyber-green" /> Per-Node Execution Telemetry
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-[10.5px] text-left">
                      <thead className="text-gray-500 border-b border-white/[0.06]">
                        <tr>
                          <th className="py-1 pr-2">Node</th>
                          <th className="py-1 pr-2">Mode / Model</th>
                          <th className="py-1 pr-2 text-right">Latency</th>
                          <th className="py-1 pr-2 text-right">In / Out Tok</th>
                          <th className="py-1 text-right">Cost</th>
                        </tr>
                      </thead>
                      <tbody>
                        {detail.node_telemetry.map((nt, idx) => (
                          <tr key={idx} className="border-b border-white/[0.02]">
                            <td className="py-1 pr-2 text-white font-semibold">{nt.node_name}</td>
                            <td className="py-1 pr-2 text-gray-400">{nt.model || nt.mode}</td>
                            <td className="py-1 pr-2 text-right text-gray-300">{nt.latency_ms.toFixed(0)}ms</td>
                            <td className="py-1 pr-2 text-right text-cyber-green">{nt.input_tokens} / {nt.output_tokens}</td>
                            <td className="py-1 text-right text-gray-300">${nt.est_cost_usd.toFixed(6)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Execution, Verification & Approval Audit */}
              {(detail.execution || detail.verification || detail.approvals.length > 0) && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {detail.verification && (
                    <div className="bg-black/40 border border-white/[0.05] rounded-xl p-3">
                      <div className="text-[10px] text-gray-400 uppercase font-bold flex items-center gap-1.5 mb-1.5">
                        <Activity className="h-3.5 w-3.5 text-cyber-green" /> SLO Verification
                      </div>
                      <pre className="text-[10px] text-gray-300 whitespace-pre-wrap break-words">
                        {JSON.stringify(detail.verification, null, 2)}
                      </pre>
                    </div>
                  )}
                  {detail.approvals.length > 0 && (
                    <div className="bg-black/40 border border-white/[0.05] rounded-xl p-3">
                      <div className="text-[10px] text-gray-400 uppercase font-bold flex items-center gap-1.5 mb-1.5">
                        <Terminal className="h-3.5 w-3.5 text-cyber-green" /> Approval Audit Trail
                      </div>
                      {detail.approvals.map((a) => (
                        <div key={a.id} className="text-[10.5px] text-gray-300 border-b border-white/[0.03] py-1">
                          <span className={a.decision === "approved" ? "text-cyber-green font-bold" : "text-cyber-red font-bold"}>
                            {a.decision.toUpperCase()}
                          </span>{" "}
                          by <span className="text-white">{a.operator}</span>
                          {a.dry_run ? " (dry-run)" : " (live)"} — {a.comment || "no comment"}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
