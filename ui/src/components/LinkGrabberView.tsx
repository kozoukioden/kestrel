import { useState } from "react";
import { Check, Link2, Search, Terminal } from "lucide-react";
import { api } from "../lib/api";
import { formatBytes } from "../lib/format";

interface GrabbedItem {
  url: string;
  final_url?: string;
  filename: string;
  size_bytes?: number;
  online?: boolean;
  mime_type?: string;
  tunnel_tier?: string;
  headers?: Record<string, string>;
  source_kind?: string;
}

interface Props {
  onQueued: () => void;
  onNotify: (msg: string) => void;
}

export function LinkGrabberView({ onQueued, onNotify }: Props) {
  const [rawInput, setRawInput] = useState("");
  const [probing, setProbing] = useState(false);
  const [items, setItems] = useState<GrabbedItem[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());

  async function runProbe() {
    if (!rawInput.trim()) return;
    setProbing(true);
    try {
      const res = await api.grabberProbe(rawInput, true);
      const list = (res.items || []) as unknown as GrabbedItem[];
      setItems(list);
      setSelected(new Set(list.map((_, i) => i)));
    } catch (e) {
      onNotify(String(e));
    } finally {
      setProbing(false);
    }
  }

  async function queueSelected() {
    let count = 0;
    let torrents = 0;
    try {
      for (const idx of selected) {
        const it = items[idx];
        if (!it) continue;
        const targetUrl = (it.final_url || it.url || "").trim();
        if (targetUrl.toLowerCase().startsWith("magnet:") || it.source_kind === "torrent") {
          await api.addTorrent(targetUrl, true);
          torrents++;
        } else {
          await api.createDownload({
            url: targetUrl,
            filename: it.filename,
            headers: it.headers || {},
            source_kind: it.source_kind || "direct",
          });
          count++;
        }
      }
      onNotify(`Queued ${count} download(s)${torrents ? ` and ${torrents} torrent(s)` : ""}`);
      onQueued();
    } catch (e) {
      onNotify(String(e));
    }
  }

  return (
    <div className="p-6 flex flex-col gap-5 max-w-[1040px]">
      <div>
        <h1 className="text-[18px] font-semibold tracking-tight">LinkGrabber &amp; cURL / HAR Intake</h1>
        <p className="text-[12.5px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
          Paste dozens of links, raw page text, Chrome &ldquo;Copy as cURL&rdquo; requests, or HAR JSON logs. Kestrel probes online status, sizes, and active VPN tunnel compatibility before queuing.
        </p>
      </div>

      <div className="p-4 rounded-[8px] border flex flex-col gap-3" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <textarea
          value={rawInput}
          onChange={(e) => setRawInput(e.target.value)}
          rows={5}
          placeholder={`https://example.com/archive.zip\ncurl 'https://cdn.example.com/private.mp4' -H 'Authorization: Bearer ...'\nmagnet:?xt=urn:btih:...`}
          className="w-full p-3 rounded-[6px] mono text-[12px] outline-none resize-y"
          style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
        />
        <div className="flex items-center justify-between gap-3">
          <span className="mono text-[11px] flex items-center gap-1.5" style={{ color: "var(--text-muted)" }}>
            <Terminal className="w-3.5 h-3.5" /> Auto-detects URLs, Magnets, cURL headers, and HAR captures
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={probing || !rawInput.trim()}
              onClick={runProbe}
              className="k-btn h-8 px-3.5"
              style={{ background: "var(--bg-panel)", border: "1px solid var(--border-strong)", color: "var(--text-primary)" }}
            >
              <Search className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
              <span>{probing ? "Analyzing..." : "Analyze & Probe"}</span>
            </button>
            {items.length > 0 && (
              <button
                type="button"
                disabled={selected.size === 0}
                onClick={queueSelected}
                className="k-btn h-8 px-4"
                style={{ background: "var(--accent)", color: "#fff" }}
              >
                <Check className="w-3.5 h-3.5" />
                <span>Queue Selected ({selected.size})</span>
              </button>
            )}
          </div>
        </div>
      </div>

      {items.length > 0 && (
        <div className="rounded-[8px] border overflow-hidden" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="px-4 py-2.5 border-b flex items-center justify-between mono text-[10.5px]" style={{ borderColor: "var(--border-hairline)", color: "var(--text-muted)" }}>
            <span>RESOLVED PACKAGE ({items.length} LINKS)</span>
            <span>SIZE / STATUS</span>
          </div>
          <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
            {items.map((it, idx) => {
              const isSel = selected.has(idx);
              return (
                <label
                  key={idx}
                  className="px-4 py-2.5 flex items-center justify-between gap-3 cursor-pointer hover:bg-[var(--bg-hover)]"
                >
                  <span className="flex items-center gap-3 min-w-0">
                    <input
                      type="checkbox"
                      checked={isSel}
                      onChange={() => {
                        const n = new Set(selected);
                        if (isSel) n.delete(idx);
                        else n.add(idx);
                        setSelected(n);
                      }}
                      style={{ accentColor: "var(--accent)" }}
                    />
                    <Link2 className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--accent)" }} />
                    <span className="min-w-0">
                      <div className="font-medium truncate text-[12.5px]">{it.filename}</div>
                      <div className="mono text-[10.5px] truncate" style={{ color: "var(--text-muted)" }}>
                        {it.url}
                      </div>
                    </span>
                  </span>
                  <span className="mono text-[11px] shrink-0 flex items-center gap-2">
                    <span style={{ color: "var(--text-secondary)" }}>{formatBytes(it.size_bytes)}</span>
                    <span
                      className="px-1.5 py-0.5 rounded text-[10px]"
                      style={{
                        background: it.online ? "var(--ok-soft)" : "var(--danger-soft)",
                        color: it.online ? "var(--ok)" : "var(--danger)",
                      }}
                    >
                      {it.online ? it.tunnel_tier || "ONLINE" : "OFFLINE"}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
