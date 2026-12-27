import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle,
  Database,
  FileText,
  Info,
  Network,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { api } from "@/lib/api";
import { LimelightNav } from "@/components/ui/limelight-nav";
import { PixelLogoGrid } from "@/components/ui/pixel-logo-grid";
import { CpuArchitecture } from "@/components/ui/cpu-architecture";
import { TelemetryPanel } from "@/components/TelemetryPanel";
import { VoiceAssistantCard } from "@/components/VoiceAssistantCard";
import { SwarmCommsPanel } from "@/components/SwarmCommsPanel";
import { LogsAndPostmortemPanel } from "@/components/LogsAndPostmortemPanel";
import { LiveOpsPanel } from "@/components/LiveOpsPanel";
import { RunbooksPanel } from "@/components/RunbooksPanel";
import type {
  Alert,
  CustomIncidentDraft,
  HealthInfo,
  IncidentScenario,
  LogLine,
  Metric,
  PostmortemSummary,
  Runbook,
  SwarmConversation,
} from "@/types/sentinel";

const EMPTY_METRIC: Metric = {
  cpu: 4.8,
  memory: 78.4,
  db_connections: 3,
  latency: 15,
  error_rate: 0,
};

export default function App() {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [incidents, setIncidents] = useState<IncidentScenario[]>([]);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string>("DB_CONNECTION_EXHAUSTION");
  const [activeIncident, setActiveIncident] = useState<IncidentScenario | null>(null);
  const [elapsedSeconds, setElapsedSeconds] = useState<number>(0);
  const [metrics, setMetrics] = useState<Record<string, Metric>>({});
  const [metricsHistory, setMetricsHistory] = useState<Record<string, Metric>[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [logs, setLogs] = useState<LogLine[]>([]);

  // Swarm state
  const [swarmConversations, setSwarmConversations] = useState<SwarmConversation[]>([]);
  const [swarmStatus, setSwarmStatus] = useState<"idle" | "running" | "complete" | "error">("idle");
  const [swarmMode, setSwarmMode] = useState<string | null>(null);
  const [swarmModel, setSwarmModel] = useState<string | null>(null);
  const [swarmConfidence, setSwarmConfidence] = useState<number | null>(null);
  const [retrievedDocs, setRetrievedDocs] = useState<Runbook[]>([]);
  const [activeAgentName, setActiveAgentName] = useState<string>("none");
  const [postmortemReport, setPostmortemReport] = useState<string>("");
  const [postmortemHistory, setPostmortemHistory] = useState<PostmortemSummary[]>([]);
  const [selectedPostmortemId, setSelectedPostmortemId] = useState<string | null>(null);

  // Simulated SSH terminal state
  const [terminalLines, setTerminalLines] = useState<string[]>([]);
  const [terminalActive, setTerminalActive] = useState(false);

  // Runbooks state
  const [runbooks, setRunbooks] = useState<Runbook[]>([]);

  // Voice synthesis toggle
  const [voiceBriefingActive, setVoiceBriefingActive] = useState(true);
  const voiceBriefingActiveRef = useRef(voiceBriefingActive);
  const spokenIncidentIdRef = useRef<string | null>(null);

  // Cleanup refs
  const eventSourceRef = useRef<EventSource | null>(null);
  const sshTimerRef = useRef<number | null>(null);

  const [activeNavIndex, setActiveNavIndex] = useState(0);

  useEffect(() => {
    voiceBriefingActiveRef.current = voiceBriefingActive;
  }, [voiceBriefingActive]);

  useEffect(() => {
    document.documentElement.classList.toggle("threat-alert", activeIncident !== null);
  }, [activeIncident]);

  const speakText = useCallback((text: string) => {
    if (!voiceBriefingActiveRef.current || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 0.92;
    utterance.pitch = 0.72;
    const voices = window.speechSynthesis.getVoices();
    const preferred =
      voices.find((v) => /male|david|guy|george/i.test(v.name)) ||
      voices.find((v) => v.lang.toLowerCase().startsWith("en")) ||
      voices[0];
    if (preferred) utterance.voice = preferred;
    window.speechSynthesis.speak(utterance);
  }, []);

  const refreshPostmortems = useCallback(async () => {
    try {
      const list = await api.listPostmortems();
      setPostmortemHistory(list);
    } catch {
      // ignore transient error
    }
  }, []);

  const refreshIncidents = useCallback(async () => {
    try {
      const list = await api.listIncidents();
      setIncidents(list);
      setSelectedIncidentId((prev) => (list.some((i) => i.id === prev) ? prev : list[0]?.id || ""));
    } catch {
      // ignore transient error
    }
  }, []);

  // Initial load
  useEffect(() => {
    api.getHealth().then(setHealth).catch(() => {});
    void refreshIncidents();
    void refreshPostmortems();
    api.listRunbooks().then(setRunbooks).catch(() => {});
  }, [refreshIncidents, refreshPostmortems]);

  // Poll simulator status
  useEffect(() => {
    const fetchStatus = () => {
      api
        .getSimulatorStatus()
        .then((data) => {
          setActiveIncident(data.active_incident);
          setElapsedSeconds(data.elapsed_seconds);
          setMetrics(data.metrics);
          setAlerts(data.alerts);
          setLogs(data.logs);
          setMetricsHistory((prev) => {
            const next = [...prev, data.metrics];
            return next.length > 20 ? next.slice(next.length - 20) : next;
          });
        })
        .catch(() => {});
    };

    fetchStatus();
    const interval = window.setInterval(fetchStatus, 1000);
    return () => window.clearInterval(interval);
  }, []);

  // Spoken briefing on active incident transitions
  useEffect(() => {
    if (activeIncident) {
      if (spokenIncidentIdRef.current !== activeIncident.id) {
        spokenIncidentIdRef.current = activeIncident.id;
        speakText(
          `System Alert. ${activeIncident.severity} incident detected affecting ${activeIncident.service}. ` +
            `Fault profile: ${activeIncident.name}.`
        );
      }
    } else if (spokenIncidentIdRef.current !== null) {
      spokenIncidentIdRef.current = null;
      speakText("Remediation complete. All systems operating within nominal parameters.");
    }
  }, [activeIncident, speakText]);

  // Clean up SSE stream & SSH interval on unmount
  useEffect(() => {
    return () => {
      eventSourceRef.current?.close();
      if (sshTimerRef.current !== null) window.clearInterval(sshTimerRef.current);
    };
  }, []);

  const stopSshSimulation = () => {
    if (sshTimerRef.current !== null) {
      window.clearInterval(sshTimerRef.current);
      sshTimerRef.current = null;
    }
  };

  const runSshSimulation = (commands: string[]) => {
    stopSshSimulation();
    setTerminalLines(["[SYSTEM] SRE Remediator initializing SSH link..."]);
    setTerminalActive(true);

    let index = 0;
    sshTimerRef.current = window.setInterval(() => {
      if (index < commands.length) {
        const line = commands[index];
        setTerminalLines((prev) => [...prev, line]);
        index++;
      } else {
        setTerminalLines((prev) => [...prev, "[SUCCESS] SSH connection terminated. SRE containment complete."]);
        stopSshSimulation();
      }
    }, 650);
  };

  const handleAbortSwarm = useCallback(() => {
    eventSourceRef.current?.close();
    eventSourceRef.current = null;
    setActiveAgentName("none");
    setSwarmStatus((prev) => (prev === "running" ? "idle" : prev));
    setSwarmConversations((prev) => [
      ...prev,
      {
        agent: "Orchestrator Swarm",
        message: "Analysis stream aborted by operator.",
        timestamp: new Date().toLocaleTimeString(),
      },
    ]);
  }, []);

  const handleTriggerIncident = useCallback(
    (overrideId?: string) => {
      const targetId = overrideId || selectedIncidentId;
      if (!targetId) return;
      eventSourceRef.current?.close();
      stopSshSimulation();
      setSwarmConversations([]);
      setSwarmStatus("idle");
      setSwarmMode(null);
      setSwarmModel(null);
      setSwarmConfidence(null);
      setRetrievedDocs([]);
      setActiveAgentName("none");
      setPostmortemReport("");
      setSelectedPostmortemId(null);
      setTerminalLines([]);
      setTerminalActive(false);

      api
        .triggerIncident(targetId)
        .then((res) => {
          setSelectedIncidentId(targetId);
          setActiveIncident(res.state.active_incident);
          setElapsedSeconds(res.state.elapsed_seconds);
          setMetrics(res.state.metrics);
          setAlerts(res.state.alerts);
          setLogs(res.state.logs);
        })
        .catch(() => {});
    },
    [selectedIncidentId]
  );

  const handleResolveIncident = useCallback(() => {
    eventSourceRef.current?.close();
    stopSshSimulation();
    api
      .resolveIncident()
      .then(() => {
        setActiveIncident(null);
        setElapsedSeconds(0);
        setAlerts([]);
        setActiveAgentName("none");
        setSwarmConversations((prev) => [
          ...prev,
          {
            agent: "Orchestrator Node",
            message: "[RESOLVED] Remediation executed. Service restarted and telemetry returning to baseline.",
            timestamp: new Date().toLocaleTimeString(),
          },
        ]);
      })
      .catch(() => {});
  }, []);

  const handleTriggerSwarm = useCallback(() => {
    if (!activeIncident) return;
    eventSourceRef.current?.close();
    stopSshSimulation();

    setSwarmConversations([]);
    setSwarmStatus("running");
    setSwarmMode(null);
    setSwarmModel(null);
    setSwarmConfidence(null);
    setRetrievedDocs([]);
    setPostmortemReport("");
    setSelectedPostmortemId(null);
    setTerminalLines([]);
    setTerminalActive(false);
    speakText("Swarm agents online. Commencing automated diagnostic analysis.");

    const es = new EventSource(api.swarmStreamUrl());
    eventSourceRef.current = es;

    es.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.event === "swarm_init") {
          setSwarmConversations((prev) => [
            ...prev,
            { agent: "Orchestrator Swarm", message: data.message, timestamp: data.timestamp },
          ]);
        } else if (data.event === "agent_active") {
          setActiveAgentName(data.agent);
        } else if (data.event === "agent_thought") {
          setSwarmConversations((prev) => [
            ...prev,
            { agent: data.agent, message: data.thought, timestamp: data.timestamp, mode: data.mode },
          ]);
        } else if (data.event === "swarm_complete") {
          setSwarmStatus("complete");
          setPostmortemReport(data.postmortem || "");
          setSelectedPostmortemId(data.postmortem_id || null);
          setSwarmMode(data.mode || "fallback");
          setSwarmModel(data.model || null);
          setSwarmConfidence(typeof data.confidence === "number" ? data.confidence : null);
          setRetrievedDocs(Array.isArray(data.retrieved_docs) ? data.retrieved_docs : []);
          setActiveAgentName("none");
          if (Array.isArray(data.ssh_commands) && data.ssh_commands.length > 0) {
            runSshSimulation(data.ssh_commands);
          }
          void refreshPostmortems();
          speakText("Diagnostic complete. Postmortem report generated and saved.");
          es.close();
          eventSourceRef.current = null;
        } else if (data.event === "error") {
          setSwarmStatus("error");
          setActiveAgentName("none");
          setSwarmConversations((prev) => [
            ...prev,
            {
              agent: "Orchestrator Swarm",
              message: data.message || "Diagnostic swarm encountered an error.",
              timestamp: new Date().toLocaleTimeString(),
            },
          ]);
          es.close();
          eventSourceRef.current = null;
        }
      } catch {
        // ignore malformed SSE frame
      }
    };

    es.onerror = () => {
      es.close();
      eventSourceRef.current = null;
      setSwarmStatus("error");
      setActiveAgentName("none");
      speakText("Diagnostic stream interrupted.");
      setSwarmConversations((prev) => [
        ...prev,
        {
          agent: "Orchestrator Swarm",
          message: "Diagnostic swarm stream interrupted. Check backend logs and try again.",
          timestamp: new Date().toLocaleTimeString(),
        },
      ]);
    };
  }, [activeIncident, refreshPostmortems, speakText]);

  const handleCreateCustomIncident = async (draft: CustomIncidentDraft) => {
    const logsList = draft.logs
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    const res = await api.createCustomIncident({
      id: draft.id.toUpperCase().replace(/[^A-Z0-9_]/g, "_"),
      name: draft.name,
      severity: draft.severity,
      service: draft.service,
      description: draft.description,
      logs: logsList,
    });
    await refreshIncidents();
    setSelectedIncidentId(res.incident_id);
  };

  const handleDeleteCustomIncident = async (id: string) => {
    if (!window.confirm(`Delete custom incident scenario '${id}'?`)) return;
    await api.deleteCustomIncident(id);
    await refreshIncidents();
  };

  const handleSelectHistoryItem = async (id: string) => {
    try {
      const detail = await api.getPostmortem(id);
      setSelectedPostmortemId(detail.id);
      setPostmortemReport(detail.postmortem_markdown);
      setSwarmMode(detail.mode);
      setSwarmModel(detail.model || null);
      setSwarmConfidence(detail.confidence);
      setRetrievedDocs(detail.retrieved_docs || []);
      if (detail.ssh_commands?.length) {
        stopSshSimulation();
        setTerminalLines([
          ...detail.ssh_commands,
          "[SUCCESS] SSH connection terminated. SRE containment complete.",
        ]);
        setTerminalActive(true);
      }
    } catch {
      // ignore missing record
    }
  };

  const handleDeleteHistoryItem = async (id: string) => {
    await api.deletePostmortem(id);
    if (selectedPostmortemId === id) {
      setSelectedPostmortemId(null);
      setPostmortemReport("");
    }
    await refreshPostmortems();
  };

  const trackedService =
    activeIncident?.service ||
    incidents.find((i) => i.id === selectedIncidentId)?.service ||
    "payment-service";
  const activeMetrics: Metric = metrics[trackedService] || EMPTY_METRIC;

  const navItems = [
    { id: "dashboard", label: "OVERVIEW DECK", icon: <Activity /> },
    { id: "liveops", label: "LIVE HITL OPS", icon: <ShieldCheck /> },
    { id: "agents", label: "AGENT NETWORK", icon: <Network /> },
    { id: "telemetry", label: "TELEMETRY LOGS", icon: <Terminal /> },
    { id: "postmortem", label: "INCIDENT AUDITS", icon: <FileText /> },
    { id: "runbooks", label: "RAG RUNBOOKS", icon: <Database /> },
  ];

  return (
    <div className="h-screen w-screen grid-bg p-4 flex flex-col gap-4 text-[14.5px] transition-colors duration-500 selection:bg-white/10 overflow-hidden relative">
      {/* Ambient Theme Glows */}
      <div className="absolute inset-0 overflow-hidden pointer-events-none z-0">
        <div className="absolute top-[-10%] left-[-10%] w-[50%] h-[50%] rounded-full bg-[var(--threat-primary)]/10 blur-[130px] animate-blob-float-1" />
        <div className="absolute bottom-[-10%] right-[-10%] w-[60%] h-[60%] rounded-full bg-[var(--cyber-blue)]/5 blur-[150px] animate-blob-float-2" />
        <div className="absolute top-[30%] right-[20%] w-[40%] h-[40%] rounded-full bg-[var(--threat-bg-glow)]/40 blur-[110px] animate-blob-float-3" />
      </div>

      {/* Header */}
      <header
        className={cn(
          "glass-panel rounded-2xl p-4 flex flex-col md:flex-row justify-between items-center gap-4 shadow-2xl border transition-all duration-500 relative z-10",
          activeIncident ? "border-cyber-red/20 shadow-red-950/10" : "border-white/[0.04]"
        )}
      >
        <div className="flex items-center gap-4 w-full md:w-auto">
          <PixelLogoGrid className="w-14 h-14 flex-shrink-0" isThreat={!!activeIncident} />
          <div>
            <h1 className="text-2xl font-bold tracking-wider text-white flex items-center gap-2">
              SENTINELOPS AI
            </h1>
            <p className="text-xs text-gray-400 font-mono mt-0.5">
              Autonomous SRE Swarm &amp; Cybernetic Telemetry Hub
            </p>
          </div>
        </div>

        <LimelightNav items={navItems} defaultActiveIndex={activeNavIndex} onTabChange={setActiveNavIndex} />

        <div className="flex items-center gap-3 w-full md:w-auto justify-end">
          {activeIncident ? (
            <div className="flex items-center gap-2 px-3 py-2 rounded-xl bg-cyber-red/10 border border-cyber-red/35 text-cyber-red animate-pulse">
              <AlertTriangle className="h-4 w-4" />
              <span className="font-semibold font-mono tracking-wide text-xs">
                OUTAGE ACTIVE ({elapsedSeconds}s)
              </span>
            </div>
          ) : (
            <div className="flex items-center gap-2 px-3 py-2 rounded-xl bg-cyber-green/10 border border-cyber-green/20 text-cyber-green">
              <CheckCircle className="h-4 w-4" />
              <span className="font-semibold font-mono tracking-wide text-xs">SYSTEM NOMINAL</span>
            </div>
          )}
        </div>
      </header>

      {/* Main Content */}
      <main className="grid grid-cols-1 lg:grid-cols-12 gap-4 flex-grow items-stretch min-h-0 overflow-hidden relative z-10">
        {/* Left Panel */}
        <section
          className={cn(
            "flex flex-col gap-4 transition-all duration-300 h-full min-h-0 overflow-hidden",
            activeNavIndex === 0 || activeNavIndex === 3 ? "lg:col-span-3 flex" : "hidden"
          )}
        >
          <TelemetryPanel
            incidents={incidents}
            selectedIncidentId={selectedIncidentId}
            onSelectIncident={setSelectedIncidentId}
            activeIncident={activeIncident}
            activeMetrics={activeMetrics}
            metricsHistory={metricsHistory}
            onTriggerIncident={() => handleTriggerIncident()}
            onResolveIncident={handleResolveIncident}
            onCreateCustomIncident={handleCreateCustomIncident}
            onDeleteCustomIncident={handleDeleteCustomIncident}
          />
          {activeNavIndex === 0 && (
            <VoiceAssistantCard
              activeIncident={activeIncident}
              activeMetrics={activeMetrics}
              availableIncidentIds={incidents.map((i) => i.id)}
              voiceBriefingActive={voiceBriefingActive}
              onToggleBriefing={() => {
                setVoiceBriefingActive((prev) => {
                  const next = !prev;
                  if (!next && "speechSynthesis" in window) window.speechSynthesis.cancel();
                  return next;
                });
              }}
              speakText={speakText}
              onTriggerIncident={handleTriggerIncident}
              onTriggerSwarm={handleTriggerSwarm}
              onResolveIncident={handleResolveIncident}
            />
          )}
        </section>

        {/* Live HITL Ops Panel (real v3 multi-incident queue, tool calls & metrics) */}
        <section
          className={cn(
            "grid grid-cols-1 lg:grid-cols-12 gap-4 transition-all duration-300 h-full min-h-0 overflow-hidden lg:col-span-12",
            activeNavIndex === 1 ? "grid" : "hidden"
          )}
        >
          <LiveOpsPanel />
        </section>

        {/* Middle Panel: Swarm */}
        <section
          className={cn(
            "flex flex-col gap-4 transition-all duration-300 h-full min-h-0 overflow-hidden",
            activeNavIndex === 0 ? "lg:col-span-5 flex" : activeNavIndex === 2 ? "lg:col-span-12 flex" : "hidden"
          )}
        >
          <SwarmCommsPanel
            activeIncident={activeIncident}
            activeAgentName={activeAgentName}
            swarmStatus={swarmStatus}
            swarmMode={swarmMode}
            swarmModel={swarmModel}
            swarmConfidence={swarmConfidence}
            retrievedDocs={retrievedDocs}
            conversations={swarmConversations}
            onTriggerSwarm={handleTriggerSwarm}
            onAbortSwarm={handleAbortSwarm}
          />
        </section>

        {/* Right Panel: Logs & Postmortem */}
        <section
          className={cn(
            "flex flex-col gap-4 transition-all duration-300 h-full min-h-0 overflow-hidden",
            activeNavIndex === 0
              ? "lg:col-span-4 flex"
              : activeNavIndex === 3
                ? "lg:col-span-9 flex"
                : activeNavIndex === 4
                  ? "lg:col-span-12 flex"
                  : "hidden"
          )}
        >
          <LogsAndPostmortemPanel
            activeNavIndex={activeNavIndex === 0 ? 0 : activeNavIndex - 1}
            alerts={alerts}
            logs={logs}
            swarmStatus={swarmStatus}
            postmortemReport={postmortemReport}
            postmortemHistory={postmortemHistory}
            selectedPostmortemId={selectedPostmortemId}
            onSelectHistoryItem={(id) => void handleSelectHistoryItem(id)}
            onDeleteHistoryItem={(id) => void handleDeleteHistoryItem(id)}
            terminalLines={terminalLines}
            terminalActive={terminalActive}
            onSpeakPostmortem={speakText}
          />
        </section>

        {/* RAG Runbooks Panel */}
        <section
          className={cn(
            "grid grid-cols-1 lg:grid-cols-12 gap-4 transition-all duration-300 h-full min-h-0 overflow-hidden lg:col-span-12",
            activeNavIndex === 5 ? "grid" : "hidden"
          )}
        >
          <RunbooksPanel runbooks={runbooks} onRunbooksChange={setRunbooks} />
        </section>
      </main>

      {/* Footer */}
      <footer className="glass-panel rounded-2xl p-3 flex flex-col md:flex-row justify-between items-center text-[10px] text-gray-500 font-mono gap-2 shadow-xl border border-white/[0.04] relative z-10">
        <div className="flex items-center gap-2">
          <div className="w-16 h-7 opacity-75">
            <CpuArchitecture text="SRE" animateLines animateMarkers />
          </div>
          <span className="flex items-center gap-1.5">
            <Info className="h-3.5 w-3.5 text-cyber-green" />
            {health
              ? `SQLite RAG (${health.runbooks_count} runbooks, ${health.postmortems_count} audits) • LLM: ${
                  health.llm_configured ? health.llm_model : "Offline Fallback"
                }`
              : "Connecting to SentinelOps API..."}
          </span>
        </div>
        <span>© 2026 SentinelOps AI • Developed by Arjun R</span>
      </footer>
    </div>
  );
}
