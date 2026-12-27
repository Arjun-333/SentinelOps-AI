import { useEffect, useRef, useState } from "react";
import { Mic, MicOff, Volume2, VolumeX } from "lucide-react";
import { cn } from "@/lib/utils";
import { api } from "@/lib/api";
import { Spotlight } from "@/components/ui/spotlight";
import { SreRobot3d } from "@/components/ui/sre-robot-3d";
import type { IncidentScenario, Metric } from "@/types/sentinel";

interface VoiceAssistantCardProps {
  activeIncident: IncidentScenario | null;
  activeMetrics: Metric;
  availableIncidentIds: string[];
  voiceBriefingActive: boolean;
  onToggleBriefing: () => void;
  speakText: (text: string) => void;
  onTriggerIncident: (incidentId?: string) => void;
  onTriggerSwarm: () => void;
  onResolveIncident: () => void;
}

export function VoiceAssistantCard({
  activeIncident,
  activeMetrics,
  availableIncidentIds,
  voiceBriefingActive,
  onToggleBriefing,
  speakText,
  onTriggerIncident,
  onTriggerSwarm,
  onResolveIncident,
}: VoiceAssistantCardProps) {
  const [isListening, setIsListening] = useState(false);
  const [voiceTextLog, setVoiceTextLog] = useState("Professional vocal uplink ready.");
  const [manualInput, setManualInput] = useState("");

  const isListeningRef = useRef(isListening);
  const processRef = useRef<(cmd: string) => void>(() => {});
  const audioContextRef = useRef<AudioContext | null>(null);

  useEffect(() => {
    isListeningRef.current = isListening;
  }, [isListening]);

  const handleCommand = async (command: string) => {
    const clean = command.trim();
    if (!clean) return;

    try {
      const parsed = await api.interpretVoice(clean, activeIncident?.id, availableIncidentIds);
      const intent = parsed.intent;

      if (intent === "inject_crash") {
        if (activeIncident) {
          const msg = "Fault profile already active. Remediate active outage first.";
          setVoiceTextLog(msg);
          speakText(msg);
          return;
        }
        const targetId = parsed.params?.incident_id;
        setVoiceTextLog(`Executing inject_crash${targetId ? ` (${targetId})` : ""} [${parsed.mode || "api"}]`);
        speakText("Initiating outage simulation profile.");
        onTriggerIncident(targetId);
        return;
      }

      if (intent === "deploy_swarm") {
        if (!activeIncident) {
          const msg = "Telemetry nominal. Diagnostic swarm deployment bypassed.";
          setVoiceTextLog(msg);
          speakText(msg);
          return;
        }
        setVoiceTextLog(`Deploying SRE swarm [${parsed.mode || "api"}]`);
        speakText("Deploying SRE swarm correlator nodes.");
        onTriggerSwarm();
        return;
      }

      if (intent === "resolve_incident") {
        if (!activeIncident) {
          const msg = "All endpoints operating nominal parameters.";
          setVoiceTextLog(msg);
          speakText(msg);
          return;
        }
        setVoiceTextLog(`Remediating active outage [${parsed.mode || "api"}]`);
        speakText("Remediating cluster configuration and rebooting nodes.");
        onResolveIncident();
        return;
      }

      if (intent === "status_report") {
        const msg = activeIncident
          ? `Warning. ${activeIncident.name} (${activeIncident.severity}) is active on ${activeIncident.service}. Latency is ${Math.round(activeMetrics.latency)}ms.`
          : "Current status: all systems nominal. Swarm is standing by.";
        setVoiceTextLog(msg);
        speakText(msg);
        return;
      }

      // Free-form Q&A via /assistant/query
      setVoiceTextLog("Querying operations intelligence...");
      const reply = await api.askAssistant(clean, activeIncident, activeMetrics);
      const answer = reply.answer || "Uplink online. Standing by.";
      setVoiceTextLog(`${answer}${reply.mode ? ` [${reply.mode}]` : ""}`);
      speakText(answer);
    } catch {
      setVoiceTextLog(`Backend unreachable for command: "${clean}"`);
      speakText("Operations connection timed out.");
    }
  };

  useEffect(() => {
    processRef.current = (cmd: string) => {
      void handleCommand(cmd);
    };
  });

  // Resume suspended AudioContext on user interaction
  useEffect(() => {
    const resume = () => {
      if (audioContextRef.current?.state === "suspended") {
        void audioContextRef.current.resume();
      }
    };
    window.addEventListener("click", resume);
    window.addEventListener("keydown", resume);
    return () => {
      window.removeEventListener("click", resume);
      window.removeEventListener("keydown", resume);
    };
  }, []);

  // SpeechRecognition lifecycle with proper unmount cleanup
  useEffect(() => {
    const w = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const SpeechRecognitionCtor = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!SpeechRecognitionCtor) {
      setVoiceTextLog("Speech recognition unsupported. Use manual command input.");
      return;
    }

    let disposed = false;
    let errorCount = 0;
    let restartTimer: number | null = null;

    const rec = new SpeechRecognitionCtor();
    rec.continuous = true;
    rec.interimResults = false;
    rec.lang = navigator.language || "en-US";

    rec.onresult = (event) => {
      const transcript = event.results[event.resultIndex][0].transcript.trim().toLowerCase();
      if (isListeningRef.current) {
        setVoiceTextLog(`Heard: "${transcript}"`);
        processRef.current(transcript);
      } else if (["sentinel", "sentinal", "central", "activate"].some((k) => transcript.includes(k))) {
        setIsListening(true);
        setVoiceTextLog("Sentinel wake word detected. Uplink established.");
        speakText("Vocal uplink established. Sentinel stands ready.");
      }
    };

    rec.onerror = (e) => {
      errorCount++;
      if (e.error === "not-allowed") {
        setVoiceTextLog("Mic permission denied. Use manual command input below.");
      } else if (e.error === "network") {
        setVoiceTextLog("Speech network fault. Use manual command input below.");
      }
    };

    rec.onend = () => {
      if (!disposed && errorCount < 3) {
        restartTimer = window.setTimeout(() => {
          try {
            rec.start();
          } catch {
            // already running
          }
        }, 1200);
      }
    };

    try {
      rec.start();
    } catch {
      // browser requires gesture
    }

    return () => {
      disposed = true;
      if (restartTimer !== null) window.clearTimeout(restartTimer);
      try {
        rec.stop();
      } catch {
        // ignore stop failure
      }
    };
  }, [speakText]);

  const toggleListening = () => {
    if (isListening) {
      setIsListening(false);
      setVoiceTextLog("Voice uplink suspended. Silent wake-word mode active.");
      speakText("Voice uplink suspended.");
    } else {
      setIsListening(true);
      setVoiceTextLog("Uplink active. Awaiting voice instructions...");
      speakText("Vocal uplink established. Sentinel stands ready.");
    }
  };

  return (
    <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-2.5 relative overflow-hidden group flex-shrink-0">
      <Spotlight size={250} />
      <h2 className="text-xs font-semibold tracking-widest text-white border-b border-white/[0.04] pb-2 flex items-center justify-between uppercase font-mono relative z-10">
        <span className="flex items-center gap-2">
          <Mic className="h-4 w-4 text-cyber-green animate-pulse" /> SRE Voice Uplink
        </span>
        <button
          onClick={onToggleBriefing}
          className="text-[10px] text-gray-500 hover:text-white transition-colors cursor-pointer"
          title="Toggle vocal briefings"
        >
          {voiceBriefingActive ? (
            <Volume2 className="h-3.5 w-3.5 text-cyber-green" />
          ) : (
            <VolumeX className="h-3.5 w-3.5 text-gray-600" />
          )}
        </button>
      </h2>

      <div className="flex flex-col gap-2.5 relative z-10">
        <div className="h-24 relative w-full flex-shrink-0">
          <SreRobot3d isThreat={!!activeIncident} isListening={isListening} />
        </div>

        <div className="p-2.5 bg-black/60 rounded-xl border border-white/[0.04] font-mono text-[10.5px] text-gray-300 leading-snug min-h-[48px] flex flex-col justify-center">
          <span className="text-cyber-green font-bold text-[8.5px] uppercase tracking-wider block mb-0.5">
            Assistant Uplink Log
          </span>
          <span className="line-clamp-2">{voiceTextLog}</span>
        </div>

        <input
          type="text"
          value={manualInput}
          onChange={(e) => setManualInput(e.target.value)}
          placeholder="Type SRE command or question... (Enter)"
          className="w-full bg-black/50 hover:bg-black/60 focus:bg-black/80 border border-white/[0.08] focus:border-cyber-green/40 text-gray-200 font-mono text-[11px] px-3 py-2 rounded-xl outline-none transition-all placeholder-zinc-600"
          onKeyDown={(e) => {
            if (e.key === "Enter" && manualInput.trim()) {
              const cmd = manualInput.trim();
              setManualInput("");
              setVoiceTextLog(`Command: "${cmd}"`);
              void handleCommand(cmd);
            }
          }}
        />

        <button
          onClick={toggleListening}
          className={cn(
            "w-full flex justify-center items-center gap-2 font-mono font-bold text-xs py-2 px-3 rounded-xl transition-all cursor-pointer border",
            isListening
              ? "bg-cyber-green/20 border-cyber-green/60 text-cyber-green animate-pulse"
              : "bg-black/40 hover:bg-black/60 border-white/[0.06] text-gray-400 hover:text-white"
          )}
        >
          {isListening ? (
            <>
              <MicOff className="h-3.5 w-3.5" /> DISCONNECT VOICE
            </>
          ) : (
            <>
              <Mic className="h-3.5 w-3.5" /> CONNECT VOICE
            </>
          )}
        </button>
      </div>
    </div>
  );
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}
