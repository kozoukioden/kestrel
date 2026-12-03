import { useEffect, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Film,
  Music,
  RefreshCw,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Square,
  Tv,
  X,
} from "lucide-react";
import type { DownloadRecord } from "../types";
import { api } from "../lib/api";
import { formatBytes, formatSpeed } from "../lib/format";

interface Props {
  record: DownloadRecord | null;
  onClose: () => void;
  showVideoPreview: boolean;
  onToggleVideoPreview: () => void;
  onNotify: (msg: string) => void;
}

export function InspectorDrawer({ record, onClose, showVideoPreview, onToggleVideoPreview, onNotify }: Props) {
  const [busy, setBusy] = useState<string | null>(null);
  const [showRefreshInput, setShowRefreshInput] = useState(false);
  const [newUrlInput, setNewUrlInput] = useState("");
  const [showHeaders, setShowHeaders] = useState(false);

  useEffect(() => {
    setShowRefreshInput(false);
    setNewUrlInput("");
  }, [record?.id]);

  if (!record) return null;

  const isVideo = /\.(mp4|mkv|webm|mov|m4v)$/i.test(record.filename) || record.source_kind.includes("video") || record.source_kind === "hls";
  const canStopDvr = record.status === "downloading" && record.source_kind === "live_dvr";
  const canRefreshLink = record.status === "error" || record.status === "paused";
  const headerEntries = Object.entries(record.headers || {});

  async function runRefreshUrl() {
    if (!record) return;
    setBusy("refresh");
    try {
      await api.refreshUrl(record.id, newUrlInput.trim() || undefined);
      setShowRefreshInput(false);
      setNewUrlInput("");
      onNotify("URL refreshed & download resumed.");
    } catch (e) {
      onNotify(String(e));
    } finally {
      setBusy(null);
    }
  }

  async function runStopDvr() {
    if (!record) return;
    setBusy("dvr");
    try {
      await api.stopDvr(record.id);
      onNotify("Live DVR recording finalizing to MP4.");
    } catch (e) {
      onNotify(String(e));
    } finally {
      setBusy(null);
    }
  }

  async function runVt() {
    if (!record) return;
    setBusy("vt");
    try {
      await api.checkVirusTotal(record.id);
      onNotify("VirusTotal hash check updated.");
    } catch (e) {
      onNotify(String(e));
    } finally {
      setBusy(null);
    }
  }

  async function runConvert(mode: string) {
    if (!record) return;
    setBusy(mode);
    try {
      const out = await api.convertMedia(record.id, mode);
      onNotify(`Created ${out.filename}`);
    } catch (e) {
      onNotify(String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <aside
      className="w-[380px] shrink-0 border-l flex flex-col h-full overflow-hidden"
      style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}
    >
      <div
        className="h-12 px-4 flex items-center justify-between border-b shrink-0"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        <div className="mono text-[11px] font-semibold uppercase tracking-wider" style={{ color: "var(--text-secondary)" }}>
          TELEMETRY INSPECTOR
        </div>
        <button
          type="button"
          onClick={onClose}
          className="k-btn w-7 h-7"
          style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-secondary)" }}
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-4">
        {/* Identity & Stream-While-Downloading Player */}
        <div>
          <div className="font-semibold text-[13.5px] break-all" style={{ color: "var(--text-primary)" }}>
            {record.filename}
          </div>
          <div className="mono text-[11px] mt-1 break-all" style={{ color: "var(--text-muted)" }}>
            {record.file_path}
          </div>

          {isVideo && record.stream_ready && (
            <div className="mt-3">
              {showVideoPreview ? (
                <div className="rounded-[6px] overflow-hidden border" style={{ borderColor: "var(--border-strong)", background: "#090A0B" }}>
                  <video
                    controls
                    autoPlay
                    src={`/api/stream/${record.id}`}
                    className="w-full max-h-[200px] bg-black"
                  />
                  <div className="px-2.5 py-1.5 flex items-center justify-between text-[10px] mono" style={{ color: "var(--text-secondary)" }}>
                    <span>HTTP 206 STREAM PROXY</span>
                    <button type="button" onClick={onToggleVideoPreview} className="underline">
                      Close Preview
                    </button>
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={onToggleVideoPreview}
                  className="k-btn w-full h-8"
                  style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--accent)" }}
                >
                  <Tv className="w-3.5 h-3.5" />
                  <span>Instant Stream-While-Downloading Preview</span>
                </button>
              )}
            </div>
          )}

          {(canStopDvr || canRefreshLink) && (
            <div className="mt-3 flex flex-col gap-2">
              {canStopDvr && (
                <button
                  type="button"
                  disabled={busy === "dvr"}
                  onClick={runStopDvr}
                  className="k-btn w-full h-8"
                  style={{ background: "var(--accent-soft)", border: "1px solid var(--accent)", color: "var(--accent)" }}
                >
                  <Square className="w-3 h-3" />
                  <span>{busy === "dvr" ? "Finalizing DVR..." : "Stop & Finalize Live DVR"}</span>
                </button>
              )}
              {canRefreshLink && (
                <div className="flex flex-col gap-1.5">
                  <button
                    type="button"
                    onClick={() => setShowRefreshInput((v) => !v)}
                    className="k-btn w-full h-8"
                    style={{ background: "var(--bg-well)", border: "1px solid var(--border-strong)", color: "var(--text-primary)" }}
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Refresh Expired Link</span>
                  </button>
                  {showRefreshInput && (
                    <div className="p-2 rounded border flex flex-col gap-1.5" style={{ background: "var(--bg-well)", borderColor: "var(--border-hairline)" }}>
                      <input
                        value={newUrlInput}
                        onChange={(e) => setNewUrlInput(e.target.value)}
                        placeholder="New signed CDN URL (leave blank to re-probe)..."
                        className="w-full h-7 px-2 rounded mono text-[11px]"
                        style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                      />
                      <button
                        type="button"
                        disabled={busy === "refresh"}
                        onClick={runRefreshUrl}
                        className="k-btn h-7 px-2.5 self-end"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {busy === "refresh" ? "Resuming..." : "Apply & Resume"}
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Transport & TLS Forensics */}
        <section className="pt-3 border-t" style={{ borderColor: "var(--border-hairline)" }}>
          <div className="mono text-[10px] uppercase tracking-wider mb-2" style={{ color: "var(--text-muted)" }}>
            TRANSPORT &amp; TUNNEL FORENSICS
          </div>
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            <div className="p-2 rounded" style={{ background: "var(--bg-well)" }}>
              <div style={{ color: "var(--text-muted)" }}>TUNNEL TIER</div>
              <div className="mono font-semibold mt-0.5" style={{ color: "var(--ok)" }}>
                {record.tunnel_tier}
              </div>
            </div>
            <div className="p-2 rounded" style={{ background: "var(--bg-well)" }}>
              <div style={{ color: "var(--text-muted)" }}>PROTOCOL</div>
              <div className="mono font-semibold mt-0.5" style={{ color: "var(--text-primary)" }}>
                {record.http_protocol} · {record.accept_ranges ? "RANGE OK" : "SINGLE"}
              </div>
            </div>
            <div className="p-2 rounded" style={{ background: "var(--bg-well)" }}>
              <div style={{ color: "var(--text-muted)" }}>REMOTE ENDPOINT</div>
              <div className="mono mt-0.5 truncate" style={{ color: "var(--text-primary)" }}>
                {record.remote_ip || "Resolved via CDN"}
              </div>
            </div>
            <div className="p-2 rounded" style={{ background: "var(--bg-well)" }}>
              <div style={{ color: "var(--text-muted)" }}>TLS PROFILE</div>
              <div className="mono mt-0.5 truncate" style={{ color: "var(--text-primary)" }}>
                Chrome 131 BoringSSL
              </div>
            </div>
          </div>
        </section>

        {/* Live Work-Stealing Workers */}
        <section className="pt-3 border-t" style={{ borderColor: "var(--border-hairline)" }}>
          <div className="flex items-center justify-between mb-2">
            <span className="mono text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              WORK-STEALING SEGMENTS ({record.segments.length})
            </span>
            <span className="mono text-[10px]" style={{ color: "var(--text-secondary)" }}>
              {record.workers.length} ACTIVE WORKERS
            </span>
          </div>
          <div className="max-h-[150px] overflow-y-auto rounded border divide-y" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
            {record.segments.slice(0, 16).map((s) => {
              const span = Math.max(1, s.end >= s.start ? s.end - s.start + 1 : 1);
              const pct = Math.min(100, (s.downloaded / span) * 100);
              return (
                <div
                  key={`${s.index}-${s.start}`}
                  className="px-2.5 py-1.5 flex items-center justify-between text-[10px] mono"
                  style={{ borderColor: "var(--border-hairline)" }}
                >
                  <span style={{ color: s.state === "stealing" ? "var(--warn)" : "var(--text-secondary)" }}>
                    #{s.index} {s.worker_id !== null ? `W${s.worker_id}` : "--"} · {s.state.toUpperCase()}
                  </span>
                  <span style={{ color: "var(--text-primary)" }}>
                    {pct.toFixed(0)}% {s.speed_bps > 0 ? `· ${formatSpeed(s.speed_bps)}` : ""}
                  </span>
                </div>
              );
            })}
            {record.segments.length === 0 && (
              <div className="px-2.5 py-3 text-[11px] text-center" style={{ color: "var(--text-muted)" }}>
                Segment telemetry initializes on probe
              </div>
            )}
          </div>
        </section>

        {/* Security Guard & Hashes */}
        <section className="pt-3 border-t" style={{ borderColor: "var(--border-hairline)" }}>
          <div className="flex items-center justify-between mb-2">
            <span className="mono text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              PRE-FLIGHT SECURITY &amp; INTEGRITY
            </span>
            {record.security.is_suspicious ? (
              <ShieldAlert className="w-4 h-4" style={{ color: "var(--danger)" }} />
            ) : record.security.magic_verified ? (
              <ShieldCheck className="w-4 h-4" style={{ color: "var(--ok)" }} />
            ) : (
              <Shield className="w-4 h-4" style={{ color: "var(--text-muted)" }} />
            )}
          </div>
          <div className="p-2.5 rounded flex flex-col gap-1.5 text-[11px]" style={{ background: "var(--bg-well)" }}>
            <div className="flex justify-between">
              <span style={{ color: "var(--text-muted)" }}>Magic Bytes</span>
              <span className="mono" style={{ color: record.security.is_suspicious ? "var(--danger)" : "var(--text-primary)" }}>
                {record.security.detected_type} (exp: {record.security.expected_type})
              </span>
            </div>
            {record.security.sha256 && (
              <div>
                <div style={{ color: "var(--text-muted)" }}>SHA-256</div>
                <div className="mono text-[10px] break-all select-all mt-0.5" style={{ color: "var(--text-primary)" }}>
                  {record.security.sha256}
                </div>
              </div>
            )}
            {record.security.md5 && (
              <div className="flex justify-between">
                <span style={{ color: "var(--text-muted)" }}>MD5 / CRC32</span>
                <span className="mono text-[10px]" style={{ color: "var(--text-secondary)" }}>
                  {record.security.md5.slice(0, 12)}… · {record.security.crc32}
                </span>
              </div>
            )}
            {record.security.vt_status && (
              <div className="flex justify-between items-center pt-1 border-t" style={{ borderColor: "var(--border-hairline)" }}>
                <span style={{ color: "var(--text-muted)" }}>VirusTotal Hash</span>
                <span className="mono flex items-center gap-1" style={{ color: record.security.vt_positives ? "var(--danger)" : "var(--ok)" }}>
                  <CheckCircle2 className="w-3 h-3" /> {record.security.vt_status} ({record.security.vt_positives}/{record.security.vt_total})
                </span>
              </div>
            )}
          </div>

          {record.status === "completed" && (
            <button
              type="button"
              disabled={busy === "vt"}
              onClick={runVt}
              className="k-btn w-full h-8 mt-2"
              style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
            >
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>{busy === "vt" ? "Querying Hash..." : "Verify Hash via VirusTotal"}</span>
            </button>
          )}
        </section>

        {/* FFmpeg Media Studio Post-Actions */}
        {record.status === "completed" && (
          <section className="pt-3 border-t" style={{ borderColor: "var(--border-hairline)" }}>
            <div className="mono text-[10px] uppercase tracking-wider mb-2" style={{ color: "var(--text-muted)" }}>
              FFMPEG MEDIA STUDIO
            </div>
            <div className="grid grid-cols-3 gap-1.5">
              {[
                { mode: "mp3", label: "MP3 320k", icon: Music },
                { mode: "flac", label: "FLAC", icon: Music },
                { mode: "podcast", label: "Podcast", icon: Music },
                { mode: "mp4", label: "Remux MP4", icon: Film },
                { mode: "mkv", label: "Mux MKV", icon: Film },
                { mode: "gif", label: "GIF Clip", icon: Film },
              ].map((m) => (
                <button
                  key={m.mode}
                  type="button"
                  disabled={busy !== null}
                  onClick={() => runConvert(m.mode)}
                  className="k-btn h-8 text-[11px] mono"
                  style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                >
                  {busy === m.mode ? "..." : m.label}
                </button>
              ))}
            </div>
          </section>
        )}

        {/* Captured Request Headers (Collapsible) */}
        {headerEntries.length > 0 && (
          <section className="pt-3 border-t" style={{ borderColor: "var(--border-hairline)" }}>
            <button
              type="button"
              onClick={() => setShowHeaders((v) => !v)}
              className="w-full flex items-center justify-between text-left mono text-[10px] uppercase tracking-wider"
              style={{ color: "var(--text-muted)" }}
            >
              <span>CAPTURED REQUEST HEADERS ({headerEntries.length})</span>
              {showHeaders ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            </button>
            {showHeaders && (
              <div className="mt-2 p-2.5 rounded flex flex-col gap-1.5 text-[10.5px] mono" style={{ background: "var(--bg-well)" }}>
                {headerEntries.map(([k, v]) => {
                  const sensitive = /cookie|authorization|token|auth/i.test(k);
                  const shown = sensitive && v.length > 14 ? `${v.slice(0, 10)}… (${v.length} chars)` : v;
                  return (
                    <div key={k} className="break-all">
                      <span style={{ color: "var(--accent)" }}>{k}: </span>
                      <span style={{ color: "var(--text-secondary)" }}>{shown}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        )}
      </div>
    </aside>
  );
}
