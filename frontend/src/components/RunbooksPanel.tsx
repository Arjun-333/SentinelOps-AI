import { useState } from "react";
import { Database, FileText, Search } from "lucide-react";
import { cn } from "@/lib/utils";
import { api } from "@/lib/api";
import { Spotlight } from "@/components/ui/spotlight";
import type { RagSearchResult, Runbook } from "@/types/sentinel";

interface RunbooksPanelProps {
  runbooks: Runbook[];
  onRunbooksChange: (next: Runbook[]) => void;
}

export function RunbooksPanel({ runbooks, onRunbooksChange }: RunbooksPanelProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<RagSearchResult[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [selectedRunbook, setSelectedRunbook] = useState<Runbook | null>(runbooks[0] || null);
  const [actionStatus, setActionStatus] = useState("");
  const [newRunbook, setNewRunbook] = useState({
    id: "",
    title: "",
    category: "Runbook",
    tags: "",
    content: "",
  });

  const activeRunbook = selectedRunbook && runbooks.some((r) => r.id === selectedRunbook.id)
    ? selectedRunbook
    : runbooks[0] || null;

  const handleSearch = async () => {
    if (!searchQuery.trim()) return;
    setIsSearching(true);
    try {
      const results = await api.searchRunbooks(searchQuery.trim(), 3);
      setSearchResults(results);
    } catch (err) {
      setActionStatus(err instanceof Error ? err.message : "RAG search failed");
    } finally {
      setIsSearching(false);
    }
  };

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newRunbook.id || !newRunbook.title || !newRunbook.content) {
      setActionStatus("Please fill all required fields");
      return;
    }
    setActionStatus("Saving runbook...");
    try {
      const updated = await api.upsertRunbook(newRunbook);
      onRunbooksChange(updated);
      const created = updated.find((r) => r.id === newRunbook.id.trim()) || null;
      if (created) setSelectedRunbook(created);
      setNewRunbook({ id: "", title: "", category: "Runbook", tags: "", content: "" });
      setActionStatus("Runbook saved to SQLite RAG index.");
      window.setTimeout(() => setActionStatus(""), 3000);
    } catch (err) {
      setActionStatus(err instanceof Error ? err.message : "Failed to save runbook");
    }
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm(`Delete runbook '${id}' from the SQLite RAG index?`)) return;
    setActionStatus("Deleting runbook...");
    try {
      const res = await api.deleteRunbook(id);
      onRunbooksChange(res.runbooks);
      setSelectedRunbook(res.runbooks[0] || null);
      setActionStatus("Runbook deleted.");
      window.setTimeout(() => setActionStatus(""), 3000);
    } catch (err) {
      setActionStatus(err instanceof Error ? err.message : "Failed to delete runbook");
    }
  };

  return (
    <>
      <div className="lg:col-span-5 flex flex-col gap-4 h-full min-h-0">
        {/* RAG Playground */}
        <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative overflow-hidden flex-shrink-0">
          <Spotlight size={250} />
          <h2 className="text-xs font-semibold tracking-widest text-white border-b border-white/[0.04] pb-2 flex items-center gap-2 uppercase font-mono relative z-10">
            <Database className="h-4 w-4 text-cyber-green animate-pulse" /> Semantic Search Playground
          </h2>

          <div className="flex gap-2 relative z-10">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Enter telemetry symptoms or tags..."
              className="flex-1 bg-black/70 border border-white/[0.08] rounded-xl px-3 py-2 text-white font-mono text-xs focus:outline-none focus:border-cyber-green transition-colors"
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleSearch();
              }}
            />
            <button
              onClick={() => void handleSearch()}
              disabled={isSearching}
              className="bg-cyber-green hover:opacity-90 text-black font-bold py-2 px-4 rounded-xl transition-all font-mono text-xs cursor-pointer border-none flex items-center gap-1.5"
            >
              <Search className="h-3.5 w-3.5" /> {isSearching ? "..." : "QUERY"}
            </button>
          </div>

          <div className="flex flex-col gap-2 relative z-10 max-h-[180px] overflow-y-auto pr-1">
            {searchResults.length === 0 ? (
              <p className="text-[11px] text-gray-500 font-mono text-center py-2">
                {searchQuery ? "No matching documents found." : "Run a query to test TF-IDF cosine similarity."}
              </p>
            ) : (
              searchResults.map((res, idx) => (
                <div
                  key={idx}
                  onClick={() => setSelectedRunbook(res.doc)}
                  className="p-2.5 rounded-xl bg-black/40 border border-white/[0.03] hover:border-cyber-green/40 hover:bg-black/60 transition-all cursor-pointer flex flex-col gap-1"
                >
                  <div className="flex justify-between items-center text-[11px] font-mono gap-2">
                    <span className="font-bold text-white truncate">{res.doc.title}</span>
                    <span className="text-cyber-green font-bold bg-cyber-green/10 border border-cyber-green/25 px-1.5 py-0.5 rounded text-[9px] flex-shrink-0">
                      {(res.score * 100).toFixed(1)}%
                    </span>
                  </div>
                  <p className="text-[10px] text-gray-400 line-clamp-2 leading-relaxed">{res.doc.content}</p>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Create Runbook Form */}
        <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative overflow-hidden flex-grow min-h-0">
          <Spotlight size={300} />
          <h2 className="text-xs font-semibold tracking-widest text-white border-b border-white/[0.04] pb-2 flex items-center gap-2 uppercase font-mono relative z-10">
            <FileText className="h-4 w-4 text-cyber-green" /> Register Knowledge Item
          </h2>

          <form onSubmit={(e) => void handleAdd(e)} className="flex flex-col gap-2.5 relative z-10 flex-grow overflow-y-auto pr-1">
            <div className="grid grid-cols-2 gap-2">
              <div className="flex flex-col gap-1">
                <label className="text-[9px] text-gray-400 font-mono uppercase">Document ID *</label>
                <input
                  type="text"
                  required
                  placeholder="RUNBOOK_REDIS_LEAK"
                  value={newRunbook.id}
                  onChange={(e) => setNewRunbook({ ...newRunbook, id: e.target.value })}
                  className="w-full bg-black/60 border border-white/[0.08] rounded-lg px-2.5 py-1.5 text-white font-mono text-[11px] focus:outline-none focus:border-cyber-green"
                />
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[9px] text-gray-400 font-mono uppercase">Category</label>
                <select
                  value={newRunbook.category}
                  onChange={(e) => setNewRunbook({ ...newRunbook, category: e.target.value })}
                  className="w-full bg-black/60 border border-white/[0.08] rounded-lg px-2 py-1.5 text-white font-mono text-[11px] focus:outline-none focus:border-cyber-green"
                >
                  <option value="Runbook">Runbook</option>
                  <option value="Historical Incident">Historical Incident</option>
                  <option value="Cheat Sheet">Cheat Sheet</option>
                </select>
              </div>
            </div>

            <div className="flex flex-col gap-1">
              <label className="text-[9px] text-gray-400 font-mono uppercase">Document Title *</label>
              <input
                type="text"
                required
                placeholder="Troubleshooting Redis Timeout Spikes"
                value={newRunbook.title}
                onChange={(e) => setNewRunbook({ ...newRunbook, title: e.target.value })}
                className="w-full bg-black/60 border border-white/[0.08] rounded-lg px-2.5 py-1.5 text-white font-mono text-[11px] focus:outline-none focus:border-cyber-green"
              />
            </div>

            <div className="flex flex-col gap-1">
              <label className="text-[9px] text-gray-400 font-mono uppercase">Tags (comma-separated)</label>
              <input
                type="text"
                placeholder="redis, cache, timeout"
                value={newRunbook.tags}
                onChange={(e) => setNewRunbook({ ...newRunbook, tags: e.target.value })}
                className="w-full bg-black/60 border border-white/[0.08] rounded-lg px-2.5 py-1.5 text-white font-mono text-[11px] focus:outline-none focus:border-cyber-green"
              />
            </div>

            <div className="flex flex-col gap-1 flex-grow">
              <label className="text-[9px] text-gray-400 font-mono uppercase">Content *</label>
              <textarea
                required
                placeholder="Detailed troubleshooting steps..."
                value={newRunbook.content}
                onChange={(e) => setNewRunbook({ ...newRunbook, content: e.target.value })}
                rows={4}
                className="w-full bg-black/60 border border-white/[0.08] rounded-lg p-2.5 text-white font-mono text-[11px] focus:outline-none focus:border-cyber-green resize-none flex-grow min-h-[60px]"
              />
            </div>

            <div className="flex justify-between items-center mt-1 flex-shrink-0">
              <span className="text-[10px] text-cyber-amber font-mono">{actionStatus}</span>
              <button
                type="submit"
                className="bg-cyber-green hover:opacity-90 text-black font-bold py-1.5 px-4 rounded-xl transition-all font-mono text-xs cursor-pointer border-none"
              >
                SAVE TO RAG
              </button>
            </div>
          </form>
        </div>
      </div>

      {/* Runbook Directory & Reader */}
      <div className="lg:col-span-7 flex flex-col gap-4 h-full min-h-0">
        <div className="glass-panel threat-glow rounded-2xl p-4 flex flex-col gap-3 relative overflow-hidden h-full min-h-0">
          <Spotlight size={350} />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 h-full min-h-0 relative z-10">
            <div className="flex flex-col gap-2.5 border-r border-white/[0.04] pr-2 h-full overflow-y-auto">
              <h3 className="text-[10px] font-bold text-gray-500 font-mono uppercase tracking-wider">
                SRE Runbooks Index ({runbooks.length})
              </h3>
              {runbooks.map((rb) => (
                <div
                  key={rb.id}
                  onClick={() => setSelectedRunbook(rb)}
                  className={cn(
                    "p-2.5 rounded-xl border transition-all cursor-pointer flex flex-col gap-1.5",
                    activeRunbook?.id === rb.id
                      ? "bg-cyber-green/5 border-cyber-green/50 text-white"
                      : "bg-black/40 border-white/[0.03] text-gray-400 hover:border-white/[0.08]"
                  )}
                >
                  <div className="flex justify-between items-start gap-2">
                    <span className="font-bold text-[11px] font-mono truncate">{rb.title}</span>
                    <span className="text-[8px] font-mono uppercase px-1.5 py-0.5 rounded bg-black/60 border border-white/[0.04] text-gray-500 flex-shrink-0">
                      {rb.category}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {rb.tags?.map((t) => (
                      <span
                        key={t}
                        className="text-[8px] font-mono px-1 rounded bg-white/[0.02] border border-white/[0.04] text-gray-500"
                      >
                        #{t}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>

            <div className="flex flex-col h-full min-h-0 overflow-hidden pl-1">
              {activeRunbook ? (
                <div className="flex flex-col h-full min-h-0">
                  <div className="flex justify-between items-start border-b border-white/[0.04] pb-2 mb-2 flex-shrink-0 gap-2">
                    <div>
                      <span className="text-[8px] font-mono text-cyber-green font-bold uppercase tracking-wider block">
                        {activeRunbook.category} • {activeRunbook.id}
                      </span>
                      <h4 className="text-xs font-bold text-white font-mono leading-tight mt-0.5">
                        {activeRunbook.title}
                      </h4>
                    </div>
                    <button
                      onClick={() => void handleDelete(activeRunbook.id)}
                      className="text-[9px] font-mono font-semibold px-2 py-1 rounded bg-cyber-red/10 hover:bg-cyber-red/20 border border-cyber-red/35 text-cyber-red transition-all cursor-pointer"
                    >
                      DELETE
                    </button>
                  </div>
                  <div className="flex-grow overflow-y-auto pr-1 text-[11.5px] font-mono leading-relaxed text-gray-300 whitespace-pre-wrap select-text">
                    {activeRunbook.content}
                  </div>
                </div>
              ) : (
                <div className="h-full flex items-center justify-center text-center text-gray-600 font-mono text-[10px]">
                  Select a runbook to review semantic details.
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
