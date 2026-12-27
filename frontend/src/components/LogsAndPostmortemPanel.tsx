import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Copy, FileText, History, Terminal, Trash2, Volume2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Spotlight } from "@/components/ui/spotlight";
import { MarkdownRenderer } from "@/components/MarkdownRenderer";
import type { Alert, LogLine, PostmortemSummary } from "@/types/sentinel";

interface LogsAndPostmortemPanelProps {
  activeNavIndex: number;
  alerts: Alert[];
  logs: LogLine[];
  swarmStatus: "idle" | "running" | "complete" | "error";
  postmortemReport: string;
  postmortemHistory: PostmortemSummary[];
  selectedPostmortemId: string | null;
  onSelectHistoryItem: (id: string) => void;
  onDeleteHistoryItem: (id: string) => void;
  terminalLines: string[];
  terminalActive: boolean;
  onSpeakPostmortem: (text: string) => void;
}

export function LogsAndPostmortemPanel({
  activeNavIndex,
  alerts,
  logs,
  swarmStatus,
  postmortemReport,
  postmortemHistory,
  selectedPostmortemId,
  onSelectHistoryItem,
  onDeleteHistoryItem,
  terminalLines,
  terminalActive,
  onSpeakPostmortem,
}: LogsAndPostmortemPanelProps) {
  const [copied, setCopied] = useState(false);
  const logTerminalRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (logTerminalRef.current) {
      logTerminalRef.current.scrollTop = logTerminalRef.current.scrollHeight;
    }
  }, [logs]);

  const handleCopy = () => {
    void navigator.clipboard.writeText(postmortemReport);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };

  return (
    <>
      {alerts.length > 0 && (
        <div className="bg-cyber-red/10 border border-cyber-red/25 rounded-2xl p-3 flex gap-3 shadow-xl shadow-cyber-red/5 animate-pulse relative overflow-hidden flex-shrink-0">
          <AlertTriangle className="h-6 w-6 text-cyber-red flex-shrink-0 mt-0.5" />
          <div>
            <p className="font-bold text-white font-mono text-xs">TELEMETRY ANOMALY WARNING</p>
            <p className="text-gray-300 font-mono text-[10px] leading-relaxed mt-1">{alerts[0].description}</p>
          </div>
        </div>
      )}

      {/* Live Telemetry Log Feed */}
      <div
        className={cn(
          "glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative overflow-hidden min-h-0",
          activeNavIndex === 2 ? "h-full" : activeNavIndex === 3 ? "hidden" : "h-1/2"
        )}
      >
        <Spotlight size={300} />
        <div className="flex justify-between items-center border-b border-white/[0.04] pb-2 relative z-10">
          <h2 className="text-xs font-semibold tracking-widest text-white flex items-center gap-2 uppercase font-mono">
            <Terminal className="h-4 w-4 text-cyber-green" /> Live Telemetry Log Feed
          </h2>
          <span className="text-[10px] text-gray-500 font-mono">{logs.length} buffered</span>
        </div>

        <div
          ref={logTerminalRef}
          className="flex-grow code-terminal rounded-xl p-3 overflow-y-auto pr-1 flex flex-col gap-1.5 font-mono text-[11.5px] relative z-10"
        >
          {logs.length === 0 ? (
            <div className="h-full flex items-center justify-center text-center text-gray-600 font-mono text-[10px]">
              Awaiting telemetry cluster streaming node link...
            </div>
          ) : (
            logs.map((log, idx) => {
              let color = "text-gray-400";
              if (log.level === "ERROR" || log.level === "CRITICAL") {
                color = "text-red-400 glow-text-red font-semibold";
              } else if (log.level === "WARN") {
                color = "text-amber-400";
              } else if (log.level === "INFO") {
                color = "text-cyber-green opacity-85";
              }
              return (
                <div key={idx} className={`${color} leading-relaxed py-0.5 border-b border-white/[0.01]`}>
                  <span className="text-gray-600 font-mono">[{log.timestamp}]</span>{" "}
                  <span className="font-bold">[{log.level}]</span>{" "}
                  <span className="opacity-75">{log.service}:</span> {log.message}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Postmortem Report + History + SSH Shell */}
      <div
        className={cn(
          "glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative overflow-hidden min-h-0",
          activeNavIndex === 3 ? "h-full" : activeNavIndex === 2 ? "hidden" : "h-1/2"
        )}
      >
        <Spotlight size={300} />
        <div className="flex justify-between items-center border-b border-white/[0.04] pb-2 relative z-10 flex-shrink-0 gap-2">
          <h2 className="text-xs font-semibold tracking-widest text-white flex items-center gap-2 uppercase font-mono">
            <FileText className="h-4 w-4 text-cyber-green" /> Swarm Postmortem Audit
          </h2>

          {postmortemReport && (
            <div className="flex items-center gap-2">
              <button
                onClick={() => onSpeakPostmortem(postmortemReport.replace(/[#*|`-]/g, ""))}
                className="flex items-center gap-1.5 text-[10px] font-mono px-2.5 py-1 rounded-lg border border-white/[0.08] text-cyber-green hover:text-white hover:bg-white/[0.04] bg-black/40 cursor-pointer"
              >
                <Volume2 className="h-3 w-3" /> Audio Brief
              </button>
              <button
                onClick={handleCopy}
                className="flex items-center gap-1.5 text-[10px] font-mono px-2.5 py-1 rounded-lg border border-white/[0.08] text-gray-300 hover:text-white hover:bg-white/[0.04] bg-black/40 cursor-pointer"
              >
                <Copy className="h-3 w-3" /> {copied ? "Copied!" : "Copy MD"}
              </button>
            </div>
          )}
        </div>

        <div className="flex-grow min-h-0 relative z-10 flex flex-col lg:flex-row gap-3">
          {/* Postmortem History Sidebar on Audits Tab */}
          {activeNavIndex === 3 && (
            <div className="lg:w-64 flex-shrink-0 code-terminal rounded-xl p-3 overflow-y-auto flex flex-col gap-2 border border-white/[0.04]">
              <div className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-gray-400 font-bold border-b border-white/[0.06] pb-1.5">
                <History className="h-3 w-3 text-cyber-green" /> Audit History ({postmortemHistory.length})
              </div>
              {postmortemHistory.length === 0 ? (
                <p className="text-[10px] text-gray-600 font-mono py-3 text-center">
                  No persisted audits yet.
                </p>
              ) : (
                postmortemHistory.map((item) => (
                  <div
                    key={item.id}
                    onClick={() => onSelectHistoryItem(item.id)}
                    className={cn(
                      "p-2 rounded-lg border cursor-pointer transition-all font-mono flex flex-col gap-1 group",
                      selectedPostmortemId === item.id
                        ? "bg-cyber-green/10 border-cyber-green/50 text-white"
                        : "bg-black/40 border-white/[0.04] text-gray-400 hover:border-white/[0.1]"
                    )}
                  >
                    <div className="flex justify-between items-start gap-1">
                      <span className="text-[10px] font-bold truncate">{item.incident_name}</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteHistoryItem(item.id);
                        }}
                        className="opacity-40 hover:opacity-100 text-cyber-red cursor-pointer"
                        title="Delete audit"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                    <div className="flex justify-between text-[8.5px] text-gray-500">
                      <span>{item.service}</span>
                      <span className={item.mode === "llm" ? "text-cyber-green" : "text-cyber-amber"}>
                        {item.mode.toUpperCase()}
                      </span>
                    </div>
                    <span className="text-[8px] text-gray-600">
                      {new Date(item.created_at).toLocaleString()}
                    </span>
                  </div>
                ))
              )}
            </div>
          )}

          {/* Postmortem Markdown Viewer */}
          <div
            className={cn(
              "overflow-y-auto code-terminal rounded-xl p-4 font-mono border border-white/[0.02] min-h-0",
              activeNavIndex === 3 ? "flex-1" : "w-full"
            )}
          >
            {postmortemReport ? (
              <MarkdownRenderer content={postmortemReport} />
            ) : (
              <div className="h-full flex flex-col items-center justify-center text-center p-6 text-gray-500 font-mono text-xs">
                <FileText className="h-10 w-10 text-gray-800 mb-2 animate-pulse" />
                <p className="font-bold text-gray-400">Postmortem report standby.</p>
                {swarmStatus === "running" ? (
                  <p className="text-cyber-green mt-1.5 animate-pulse">
                    Postmortem Agent is drafting report...
                  </p>
                ) : (
                  <p className="text-gray-600 mt-1.5">
                    Deploy the swarm agent network to auto-generate and save audits.
                  </p>
                )}
              </div>
            )}
          </div>

          {/* SRE Remediation Shell Session */}
          {activeNavIndex === 3 && (
            <div className="lg:w-[34%] overflow-y-auto code-terminal rounded-xl p-4 font-mono text-[11px] bg-black/95 border border-white/[0.04] flex flex-col gap-1.5 select-text">
              <div className="flex justify-between items-center border-b border-white/[0.06] pb-1.5 mb-1 flex-shrink-0 text-gray-500 uppercase text-[9px] tracking-wider font-bold">
                <span>Remediation Shell (simulated)</span>
                <span
                  className={cn(
                    "h-2 w-2 rounded-full",
                    terminalActive ? "bg-cyber-green animate-pulse" : "bg-gray-600"
                  )}
                />
              </div>

              {terminalActive ? (
                <div className="flex flex-col gap-1">
                  {terminalLines.map((line, lIdx) => {
                    let textCol = "text-gray-300";
                    if (line.startsWith("[SYSTEM]") || line.startsWith("[SUCCESS]")) {
                      textCol = "text-cyber-green font-bold";
                    } else if (
                      line.includes("Error") ||
                      line.includes("KeyError") ||
                      line.includes("Traceback") ||
                      line.includes("NXDOMAIN")
                    ) {
                      textCol = "text-cyber-red font-semibold";
                    } else if (line.startsWith("ssh") || line.includes("# ")) {
                      textCol = "text-cyber-blue font-bold";
                    }
                    return (
                      <div key={lIdx} className={cn("leading-relaxed whitespace-pre-wrap font-mono", textCol)}>
                        {line}
                      </div>
                    );
                  })}
                  {terminalLines.length > 0 &&
                    terminalLines[terminalLines.length - 1] !==
                      "[SUCCESS] SSH connection terminated. SRE containment complete." && (
                      <span className="inline-block w-1.5 h-3 bg-cyber-green animate-ping ml-1" />
                    )}
                </div>
              ) : (
                <div className="h-full flex flex-col items-center justify-center text-center p-6 text-gray-600 font-mono text-xs">
                  <Terminal className="h-8 w-8 text-gray-800 mb-1.5" />
                  <p className="font-bold text-gray-500">Remediation Shell Standby.</p>
                  <p className="text-gray-700 mt-1">Awaiting Remediator node output.</p>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
