import { useState } from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  Cpu,
  Database,
  Network,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Spotlight } from "@/components/ui/spotlight";
import type { CustomIncidentDraft, IncidentScenario, Metric } from "@/types/sentinel";

interface TelemetryPanelProps {
  incidents: IncidentScenario[];
  selectedIncidentId: string;
  onSelectIncident: (id: string) => void;
  activeIncident: IncidentScenario | null;
  activeMetrics: Metric;
  metricsHistory: Record<string, Metric>[];
  onTriggerIncident: () => void;
  onResolveIncident: () => void;
  onCreateCustomIncident: (draft: CustomIncidentDraft) => Promise<void>;
  onDeleteCustomIncident: (id: string) => Promise<void>;
}

const SPARKLINE_MAX: Record<keyof Metric, number> = {
  cpu: 100,
  memory: 512,
  db_connections: 100,
  latency: 2000,
  error_rate: 100,
};

export function TelemetryPanel({
  incidents,
  selectedIncidentId,
  onSelectIncident,
  activeIncident,
  activeMetrics,
  metricsHistory,
  onTriggerIncident,
  onResolveIncident,
  onCreateCustomIncident,
  onDeleteCustomIncident,
}: TelemetryPanelProps) {
  const [showCustomConfigurator, setShowCustomConfigurator] = useState(false);
  const [customIncident, setCustomIncident] = useState<CustomIncidentDraft>({
    id: "",
    name: "",
    severity: "CRITICAL",
    service: "",
    description: "",
    logs: "",
  });
  const [customStatus, setCustomStatus] = useState("");

  const selectedScenario = incidents.find((inc) => inc.id === selectedIncidentId);
  const trackedService = activeIncident?.service || selectedScenario?.service || "payment-service";

  const getMetricValue = (snapshot: Record<string, Metric>, key: keyof Metric): number => {
    const svcMetrics = snapshot[trackedService];
    if (svcMetrics && typeof svcMetrics[key] === "number") return svcMetrics[key];
    return 0;
  };

  const isAlertMetric = (key: keyof Metric, val: number): boolean => {
    if (key === "cpu") return val > 70;
    if (key === "memory") return val > 450;
    if (key === "db_connections") return val >= 90;
    if (key === "latency") return val > 1000;
    return val > 5;
  };

  const renderSparkline = (key: keyof Metric) => {
    if (metricsHistory.length === 0) return null;
    const values = metricsHistory.map((snap) => getMetricValue(snap, key));
    const currentVal = values[values.length - 1] ?? 0;
    const maxVal = Math.max(SPARKLINE_MAX[key], ...values, 1);
    const alert = isAlertMetric(key, currentVal);
    const stroke = alert ? "var(--cyber-red)" : "var(--cyber-green)";
    const fill = alert ? "rgba(239, 68, 68, 0.10)" : "rgba(var(--threat-primary-rgb), 0.10)";

    const denom = Math.max(values.length - 1, 1);
    const points = values.map((val, idx) => {
      const x = (idx / denom) * 120;
      const y = 32 - (Math.max(0, val) / maxVal) * 28;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });

    const pathData = `M ${points.join(" L ")}`;
    const areaData = `${pathData} L 120,36 L 0,36 Z`;

    return (
      <svg className="w-20 h-6 opacity-90 transition-all duration-300" viewBox="0 0 120 36">
        <path d={areaData} fill={fill} />
        <path d={pathData} fill="none" stroke={stroke} strokeWidth="1.6" />
      </svg>
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!customIncident.id || !customIncident.name || !customIncident.service) {
      setCustomStatus("Error: ID, Name, and Service are required.");
      return;
    }
    setCustomStatus("Registering fault...");
    try {
      await onCreateCustomIncident(customIncident);
      setCustomIncident({
        id: "",
        name: "",
        severity: "CRITICAL",
        service: "",
        description: "",
        logs: "",
      });
      setCustomStatus("Registered and persisted to SQLite.");
      setShowCustomConfigurator(false);
    } catch (err) {
      setCustomStatus(err instanceof Error ? err.message : "Failed to register fault.");
    }
  };

  const metricRows: Array<{
    key: keyof Metric;
    label: string;
    sublabel: string;
    icon: React.ReactNode;
    formatted: string;
  }> = [
    {
      key: "cpu",
      label: "CPU Util",
      sublabel: "cgroup quota",
      icon: <Cpu className="h-4 w-4 text-cyber-green" />,
      formatted: `${activeMetrics.cpu.toFixed(1)}%`,
    },
    {
      key: "memory",
      label: "Heap Alloc",
      sublabel: "v8 heap limit",
      icon: <Network className="h-4 w-4 text-cyber-green" />,
      formatted: `${activeMetrics.memory.toFixed(0)}M`,
    },
    {
      key: "db_connections",
      label: "Active DB Pools",
      sublabel: "pool capacity",
      icon: <Database className="h-4 w-4 text-cyber-green" />,
      formatted: `${activeMetrics.db_connections.toFixed(0)}`,
    },
    {
      key: "latency",
      label: "API Latency",
      sublabel: "p99 response",
      icon: <Clock className="h-4 w-4 text-cyber-green" />,
      formatted:
        activeMetrics.latency >= 1000
          ? `${(activeMetrics.latency / 1000).toFixed(1)}s`
          : `${activeMetrics.latency.toFixed(0)}ms`,
    },
    {
      key: "error_rate",
      label: "Nginx Error",
      sublabel: "HTTP 5xx rate",
      icon: <AlertTriangle className="h-4 w-4 text-cyber-green" />,
      formatted: `${activeMetrics.error_rate.toFixed(1)}%`,
    },
  ];

  return (
    <>
      {/* Outage Control Deck */}
      <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative group overflow-hidden flex-shrink-0">
        <Spotlight size={250} />
        <h2 className="text-xs font-semibold tracking-widest text-white border-b border-white/[0.04] pb-2 flex items-center gap-2 uppercase font-mono relative z-10">
          <Activity className="h-4 w-4 text-cyber-green" /> Outage Control Deck
        </h2>

        <div className="flex flex-col gap-2 relative z-10">
          <label className="text-[11px] text-gray-400 font-mono">Incident Fault Profile</label>
          <div className="flex gap-1.5">
            <select
              value={selectedIncidentId}
              onChange={(e) => onSelectIncident(e.target.value)}
              disabled={activeIncident !== null}
              className="flex-grow min-w-0 bg-black/70 border border-white/[0.08] rounded-xl px-2.5 py-2 text-white font-mono text-xs focus:outline-none focus:border-cyber-green transition-colors cursor-pointer"
            >
              {incidents.map((inc) => (
                <option key={inc.id} value={inc.id}>
                  [{inc.severity}] {inc.name} {inc.is_custom ? "(Custom)" : ""}
                </option>
              ))}
            </select>
            {selectedScenario?.is_custom && !activeIncident && (
              <button
                type="button"
                onClick={() => onDeleteCustomIncident(selectedScenario.id)}
                className="px-2 py-2 bg-cyber-red/10 border border-cyber-red/30 text-cyber-red hover:bg-cyber-red/20 rounded-xl cursor-pointer transition-colors"
                title="Delete custom incident"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setShowCustomConfigurator(!showCustomConfigurator);
                setCustomStatus("");
              }}
              disabled={activeIncident !== null}
              className="px-2.5 py-2 bg-white/[0.04] border border-white/[0.08] text-gray-300 hover:text-white rounded-xl font-mono text-[11px] cursor-pointer hover:bg-white/[0.08] transition-colors"
              title="Configure custom fault scenario"
            >
              {showCustomConfigurator ? "Close" : "New"}
            </button>
          </div>
        </div>

        {showCustomConfigurator && (
          <form onSubmit={handleSubmit} className="border-t border-white/[0.04] pt-3 mt-1 flex flex-col gap-2 relative z-10">
            <p className="text-[10px] text-cyber-green font-mono uppercase tracking-wider font-bold">
              Custom Fault Registration
            </p>
            <div className="grid grid-cols-2 gap-2">
              <input
                type="text"
                placeholder="FAULT_ID"
                value={customIncident.id}
                onChange={(e) => setCustomIncident((prev) => ({ ...prev, id: e.target.value }))}
                className="bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1.5 text-white font-mono text-[10px] focus:outline-none focus:border-cyber-green"
              />
              <input
                type="text"
                placeholder="service-name"
                value={customIncident.service}
                onChange={(e) => setCustomIncident((prev) => ({ ...prev, service: e.target.value }))}
                className="bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1.5 text-white font-mono text-[10px] focus:outline-none focus:border-cyber-green"
              />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <input
                type="text"
                placeholder="Scenario Name"
                value={customIncident.name}
                onChange={(e) => setCustomIncident((prev) => ({ ...prev, name: e.target.value }))}
                className="col-span-2 bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1.5 text-white font-mono text-[10px] focus:outline-none focus:border-cyber-green"
              />
              <select
                value={customIncident.severity}
                onChange={(e) =>
                  setCustomIncident((prev) => ({
                    ...prev,
                    severity: e.target.value as CustomIncidentDraft["severity"],
                  }))
                }
                className="bg-black/80 border border-white/[0.08] rounded-lg px-1.5 py-1.5 text-white font-mono text-[10px] focus:outline-none focus:border-cyber-green"
              >
                <option value="LOW">LOW</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="HIGH">HIGH</option>
                <option value="CRITICAL">CRITICAL</option>
              </select>
            </div>
            <textarea
              placeholder="Incident description..."
              rows={2}
              value={customIncident.description}
              onChange={(e) => setCustomIncident((prev) => ({ ...prev, description: e.target.value }))}
              className="bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1 text-white font-mono text-[10px] focus:outline-none focus:border-cyber-green resize-none"
            />
            <textarea
              placeholder={"[ERROR] Redis OOM limit reached\n[CRITICAL] Eviction storm"}
              rows={2}
              value={customIncident.logs}
              onChange={(e) => setCustomIncident((prev) => ({ ...prev, logs: e.target.value }))}
              className="bg-black/80 border border-white/[0.08] rounded-lg px-2 py-1 text-white font-mono text-[9.5px] focus:outline-none focus:border-cyber-green resize-none"
            />
            <button
              type="submit"
              className="w-full bg-cyber-green/20 hover:bg-cyber-green/30 border border-cyber-green/50 text-cyber-green font-bold py-1.5 rounded-lg font-mono text-[10px] tracking-wide transition-all cursor-pointer"
            >
              REGISTER FAULT
            </button>
          </form>
        )}

        {customStatus && (
          <p className="text-[10px] font-mono text-center text-cyber-amber relative z-10">{customStatus}</p>
        )}

        <div className="flex gap-2.5 mt-1 relative z-10">
          <button
            onClick={onTriggerIncident}
            disabled={activeIncident !== null}
            className="flex-1 flex justify-center items-center gap-2 bg-gradient-to-r from-cyber-red to-rose-600 hover:from-rose-500 hover:to-cyber-red disabled:from-zinc-950 disabled:to-zinc-950 disabled:text-zinc-700 disabled:border disabled:border-zinc-800/40 text-white font-bold py-2.5 px-3 rounded-xl shadow-xl shadow-cyber-red/10 transition-all font-mono text-xs cursor-pointer active:scale-95 border-none"
          >
            <Play className="h-3 w-3" /> INJECT CRASH
          </button>

          <button
            onClick={onResolveIncident}
            disabled={activeIncident === null}
            className="flex justify-center items-center gap-2 bg-cyber-green/10 hover:bg-cyber-green/20 border border-cyber-green/30 disabled:border-zinc-900 disabled:text-zinc-700 disabled:bg-transparent text-cyber-green font-bold py-2.5 px-4 rounded-xl transition-all font-mono text-xs cursor-pointer active:scale-95"
          >
            <RefreshCw className="h-3.5 w-3.5" /> REMEDY
          </button>
        </div>
      </div>

      {/* Service Telemetry Monitor */}
      <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-2.5 flex-grow min-h-0 relative overflow-hidden group">
        <Spotlight size={300} />
        <div className="flex justify-between items-center border-b border-white/[0.04] pb-2 relative z-10">
          <h2 className="text-xs font-semibold tracking-widest text-white flex items-center gap-2 uppercase font-mono">
            <Activity className="h-4 w-4 text-cyber-green animate-pulse" /> Telemetry stream
          </h2>
          <span className="text-[10px] text-cyber-green bg-cyber-green/10 border border-cyber-green/25 px-2 py-0.5 rounded-lg font-mono font-bold truncate max-w-[120px]">
            {trackedService}
          </span>
        </div>

        <div className="flex flex-col gap-2 py-1 flex-grow justify-between relative z-10 overflow-y-auto">
          {metricRows.map((row) => {
            const alert = isAlertMetric(row.key, activeMetrics[row.key]);
            return (
              <div
                key={row.key}
                className="flex items-center justify-between p-2 rounded-xl bg-black/40 border border-white/[0.03] hover:border-white/[0.08] transition-all gap-2"
              >
                <div className="flex items-center gap-2 min-w-[115px]">
                  {row.icon}
                  <div>
                    <p className="text-[11px] font-semibold text-white font-mono leading-none">{row.label}</p>
                    <p className="text-[9px] text-gray-500 mt-1">{row.sublabel}</p>
                  </div>
                </div>
                <div className="flex-grow flex justify-center opacity-80">{renderSparkline(row.key)}</div>
                <div className="text-right min-w-[46px]">
                  <p
                    className={cn(
                      "font-mono text-xs font-bold transition-all duration-300",
                      alert ? "text-cyber-red glow-text-red animate-pulse" : "text-cyber-green"
                    )}
                  >
                    {row.formatted}
                  </p>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </>
  );
}
