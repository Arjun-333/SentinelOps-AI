import { useEffect, useRef } from "react";
import {
  Activity,
  Clock,
  Database,
  FileText,
  Network,
  Search,
  Sparkles,
  Square,
  Terminal,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Spotlight } from "@/components/ui/spotlight";
import { SwarmAgentNetwork } from "@/components/ui/swarm-agent-network";
import type { IncidentScenario, Runbook, SwarmConversation } from "@/types/sentinel";

interface SwarmCommsPanelProps {
  activeIncident: IncidentScenario | null;
  activeAgentName: string;
  swarmStatus: "idle" | "running" | "complete" | "error";
  swarmMode: string | null;
  swarmModel: string | null;
  swarmConfidence: number | null;
  retrievedDocs: Runbook[];
  conversations: SwarmConversation[];
  onTriggerSwarm: () => void;
  onAbortSwarm: () => void;
}

export function SwarmCommsPanel({
  activeIncident,
  activeAgentName,
  swarmStatus,
  swarmMode,
  swarmModel,
  swarmConfidence,
  retrievedDocs,
  conversations,
  onTriggerSwarm,
  onAbortSwarm,
}: SwarmCommsPanelProps) {
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [conversations]);

  return (
    <>
      <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative overflow-hidden group flex-[5] min-h-[200px]">
        <Spotlight size={300} />
        <h2 className="text-xs font-semibold tracking-widest text-white border-b border-white/[0.04] pb-2 flex items-center justify-between uppercase font-mono relative z-10">
          <span className="flex items-center gap-2">
            <Network className="h-4 w-4 text-cyber-green" /> Cybernetic Swarm Agent Network
          </span>
          {swarmMode && (
            <span
              className={cn(
                "text-[9px] px-2 py-0.5 rounded-lg border font-bold tracking-wider flex items-center gap-1",
                swarmMode === "llm"
                  ? "bg-cyber-green/10 border-cyber-green/40 text-cyber-green"
                  : "bg-cyber-amber/10 border-cyber-amber/40 text-cyber-amber"
              )}
            >
              <Sparkles className="h-2.5 w-2.5" />
              {swarmMode === "llm" ? swarmModel || "LIVE LLM" : "FALLBACK HEURISTIC"}
            </span>
          )}
        </h2>

        <div className="relative z-10 flex-1 min-h-0">
          <SwarmAgentNetwork isThreat={!!activeIncident} activeAgentName={activeAgentName} />
        </div>
      </div>

      <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 flex-[5] min-h-[180px] overflow-hidden relative">
        <Spotlight size={350} />
        <div className="flex justify-between items-center border-b border-white/[0.04] pb-2 relative z-10 gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-xs font-semibold tracking-widest text-white flex items-center gap-2 uppercase font-mono">
              <Terminal className="h-4 w-4 text-cyber-green" /> Agent Swarm Comms Link
            </h2>
            {swarmConfidence !== null && swarmConfidence > 0 && (
              <span className="text-[9px] font-mono px-2 py-0.5 rounded bg-white/[0.04] border border-white/[0.08] text-gray-300">
                Confidence {Math.round(swarmConfidence * 100)}%
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {swarmStatus === "running" && (
              <button
                onClick={onAbortSwarm}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-cyber-red/15 hover:bg-cyber-red/25 border border-cyber-red/40 text-cyber-red font-bold rounded-xl transition-all font-mono text-xs cursor-pointer"
              >
                <Square className="h-3 w-3" /> ABORT
              </button>
            )}
            {activeIncident && swarmStatus !== "running" && (
              <button
                onClick={onTriggerSwarm}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-cyber-green hover:opacity-90 text-black font-bold rounded-xl shadow-xl transition-all font-mono text-xs cursor-pointer active:scale-95 border-none"
              >
                <Network className="h-3.5 w-3.5" /> {swarmStatus === "complete" ? "RE-RUN SWARM" : "DEPLOY SWARM"}
              </button>
            )}
          </div>
        </div>

        {retrievedDocs.length > 0 && (
          <div className="flex flex-wrap gap-1.5 relative z-10">
            {retrievedDocs.map((doc) => (
              <span
                key={doc.id}
                className="text-[9px] font-mono px-2 py-0.5 rounded-lg bg-cyber-amber/10 border border-cyber-amber/30 text-cyber-amber"
              >
                RAG: {doc.title}
                {typeof doc.score === "number" ? ` (${(doc.score * 100).toFixed(0)}%)` : ""}
              </span>
            ))}
          </div>
        )}

        <div ref={scrollRef} className="flex-grow min-h-0 overflow-y-auto pr-1 flex flex-col gap-3 relative z-10">
          {conversations.length === 0 ? (
            <div className="min-h-full flex flex-col items-center justify-center text-center p-4 text-gray-500 font-mono text-xs">
              <Network className="h-10 w-10 text-gray-800 mb-2 animate-pulse" />
              <p className="font-bold text-gray-400">Swarm Telemetry Standby.</p>
              {activeIncident ? (
                <p className="text-cyber-green mt-1.5">
                  Click [DEPLOY SWARM] above to run the LangGraph diagnostic pipeline.
                </p>
              ) : (
                <p className="text-cyber-red mt-1.5">
                  Inject an outage fault to activate swarm node communications.
                </p>
              )}
            </div>
          ) : (
            conversations.map((msg, idx) => {
              let speakerColor = "border-cyber-green/30 bg-cyber-green/5 text-cyber-green";
              let avatarIcon = <Activity className="h-3 w-3" />;

              if (msg.agent.includes("Root Cause")) {
                speakerColor = "border-cyber-red/30 bg-cyber-red/5 text-cyber-red";
                avatarIcon = <Search className="h-3 w-3" />;
              } else if (msg.agent.includes("Retrieval")) {
                speakerColor = "border-cyber-amber/30 bg-cyber-amber/5 text-cyber-amber";
                avatarIcon = <Database className="h-3 w-3" />;
              } else if (msg.agent.includes("Postmortem")) {
                speakerColor = "border-cyber-green/40 bg-cyber-green/10 text-cyber-green";
                avatarIcon = <FileText className="h-3 w-3" />;
              }

              return (
                <div
                  key={idx}
                  className="animate-message-slide border border-white/[0.03] bg-black/50 p-3.5 rounded-xl flex flex-col gap-2 shadow-inner"
                >
                  <div className="flex justify-between items-center gap-2">
                    <div className="flex items-center gap-2">
                      <span className={cn("p-1 rounded border", speakerColor)}>{avatarIcon}</span>
                      <span className="font-bold text-white font-mono text-xs">{msg.agent}</span>
                      {msg.mode && (
                        <span className="text-[8px] font-mono uppercase px-1.5 py-0.5 rounded bg-white/[0.04] text-gray-400">
                          {msg.mode}
                        </span>
                      )}
                    </div>
                    <span className="text-[10px] text-gray-500 font-mono flex items-center gap-1">
                      <Clock className="h-2.5 w-2.5" /> {msg.timestamp}
                    </span>
                  </div>
                  <p className="text-gray-300 font-mono text-[12.5px] whitespace-pre-wrap leading-relaxed">
                    {msg.message}
                  </p>
                </div>
              );
            })
          )}
        </div>
      </div>
    </>
  );
}
