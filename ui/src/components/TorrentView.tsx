import { useState } from "react";
import { ChevronDown, ChevronRight, File, Magnet, Pause, Play } from "lucide-react";
import type { TorrentInfo } from "../types";
import { api } from "../lib/api";
import { formatBytes } from "../lib/format";

interface Props {
  torrents: TorrentInfo[];
  onRefresh: () => void;
  onNotify: (msg: string) => void;
}

export function TorrentView({ torrents, onRefresh, onNotify }: Props) {
  const [input, setInput] = useState("");
  const [sequential, setSequential] = useState(true);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  function toggleExpand(hash: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(hash)) next.delete(hash);
      else next.add(hash);
      return next;
    });
  }

  async function addTorrent() {
    if (!input.trim()) return;
    setBusy(true);
    try {
      await api.addTorrent(input.trim(), sequential);
      setInput("");
      onNotify("Torrent session started");
      onRefresh();
    } catch (e) {
      onNotify(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="p-6 flex flex-col gap-5 max-w-[1040px]">
      <div>
        <h1 className="text-[18px] font-semibold tracking-tight">BitTorrent &amp; Sequential Stream Engine</h1>
        <p className="text-[12.5px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
          Pure-Python asyncio BEP-3/10/15 client supporting magnet links, .torrent paths, selective file picking, and Head+Tail sequential piece ordering for watch-while-downloading.
        </p>
      </div>

      <div className="p-4 rounded-[8px] border flex flex-col gap-3" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <div className="flex gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="magnet:?xt=urn:btih:... or local C:\path\file.torrent"
            className="flex-1 h-9 px-3 rounded-[6px] mono text-[12px] outline-none"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
          />
          <button
            type="button"
            disabled={busy || !input.trim()}
            onClick={addTorrent}
            className="k-btn h-9 px-4"
            style={{ background: "var(--accent)", color: "#fff" }}
          >
            <Magnet className="w-3.5 h-3.5" />
            <span>{busy ? "Adding..." : "Add Swarm"}</span>
          </button>
        </div>
        <label className="flex items-center gap-2 text-[12px] cursor-pointer" style={{ color: "var(--text-secondary)" }}>
          <input
            type="checkbox"
            checked={sequential}
            onChange={(e) => setSequential(e.target.checked)}
            style={{ accentColor: "var(--accent)" }}
          />
          <span>Sequential Head+Tail Piece Ordering (Instant Playback Ready)</span>
        </label>
      </div>

      <div className="rounded-[8px] border divide-y" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        {torrents.length === 0 ? (
          <div className="p-8 text-center text-[12px]" style={{ color: "var(--text-muted)" }}>
            No active BitTorrent swarms.
          </div>
        ) : (
          torrents.map((t) => {
            const pct = t.total_pieces > 0 ? ((t.completed_pieces / t.total_pieces) * 100).toFixed(1) : "0.0";
            const isPaused = t.status === "paused" || t.status === "stopped" || t.status === "error";
            const isOpen = expanded.has(t.info_hash);
            return (
              <div key={t.info_hash} className="p-4 flex flex-col gap-3" style={{ borderColor: "var(--border-hairline)" }}>
                <div className="flex items-center justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-[13px] truncate">{t.name}</div>
                    <div className="mono text-[11px] mt-1 flex flex-wrap gap-3" style={{ color: "var(--text-secondary)" }}>
                      <span>{t.status.toUpperCase()}</span>
                      <span>{t.peers_count} PEERS</span>
                      <span>{t.completed_pieces}/{t.total_pieces} PIECES ({pct}%)</span>
                      <span>{formatBytes(t.total_bytes)}</span>
                      {t.error && <span style={{ color: "var(--danger)" }}>{t.error}</span>}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {t.files && t.files.length > 0 && (
                      <button
                        type="button"
                        onClick={() => toggleExpand(t.info_hash)}
                        className="k-btn h-8 px-2.5 text-[11px] mono"
                        style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-secondary)" }}
                      >
                        {isOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                        <span>{t.files.length} Files</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          if (isPaused) {
                            await api.resumeTorrent(t.info_hash);
                            onNotify(`Resumed ${t.name}`);
                          } else {
                            await api.stopTorrent(t.info_hash);
                            onNotify(`Paused ${t.name}`);
                          }
                          onRefresh();
                        } catch (e) {
                          onNotify(String(e));
                        }
                      }}
                      title={isPaused ? "Resume Torrent" : "Pause Torrent"}
                      className="k-btn h-8 px-3"
                      style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                    >
                      {isPaused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
                    </button>
                  </div>
                </div>
                {isOpen && t.files.length > 0 && (
                  <div className="rounded border divide-y max-h-[180px] overflow-y-auto" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
                    {t.files.map((f) => (
                      <div key={f.index} className="px-3 py-1.5 flex items-center justify-between gap-3 text-[11px] mono" style={{ borderColor: "var(--border-hairline)" }}>
                        <span className="flex items-center gap-2 min-w-0">
                          <File className="w-3 h-3 shrink-0" style={{ color: "var(--text-muted)" }} />
                          <span className="truncate">{f.path}</span>
                        </span>
                        <span className="flex items-center gap-3 shrink-0">
                          <span style={{ color: "var(--text-secondary)" }}>{formatBytes(f.length)}</span>
                          <span style={{ color: f.selected ? "var(--ok)" : "var(--text-muted)" }}>
                            {f.selected ? "INCLUDED" : "SKIPPED"}
                          </span>
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
