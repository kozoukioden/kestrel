import { useEffect, useState } from "react";
import { FileArchive, Layers, Scissors, Sparkles, X } from "lucide-react";
import type { MediaProbeResponse, RemoteZipInspectResponse } from "../types";
import { api } from "../lib/api";
import { formatBytes, formatDuration } from "../lib/format";

interface Props {
  open: boolean;
  initialUrl?: string;
  onClose: () => void;
  onCreated: () => void;
  onNotify: (msg: string) => void;
}

export function IntakeModal({ open, initialUrl = "", onClose, onCreated, onNotify }: Props) {
  const [url, setUrl] = useState(initialUrl);
  const [mode, setMode] = useState<"standard" | "slicer" | "xray">("standard");
  const [connections, setConnections] = useState(8);
  const [sha256, setSha256] = useState("");
  const [postConvert, setPostConvert] = useState("");
  const [sponsorblock, setSponsorblock] = useState(false);
  const [preferredTier, setPreferredTier] = useState("");
  const [liveDvr, setLiveDvr] = useState(false);

  const [probing, setProbing] = useState(false);
  const [mediaProbe, setMediaProbe] = useState<MediaProbeResponse | null>(null);
  const [selectedVideoFmt, setSelectedVideoFmt] = useState<string>("");
  const [selectedAudioFmts, setSelectedAudioFmts] = useState<string[]>([]);
  const [selectedSubLangs, setSelectedSubLangs] = useState<string[]>([]);

  const [sliceStart, setSliceStart] = useState(0);
  const [sliceEnd, setSliceEnd] = useState(30);
  const [sliceDuration, setSliceDuration] = useState<number>(0);

  const [zipData, setZipData] = useState<RemoteZipInspectResponse | null>(null);
  const [selectedZipPaths, setSelectedZipPaths] = useState<Set<string>>(new Set());

  useEffect(() => {
    if (open) {
      setUrl(initialUrl);
      setMediaProbe(null);
      setZipData(null);
      setSelectedVideoFmt("");
      setSelectedAudioFmts([]);
      setSelectedSubLangs([]);
      setLiveDvr(false);
    }
  }, [open, initialUrl]);

  if (!open) return null;

  async function handleProbe() {
    if (!url.trim()) return;
    setProbing(true);
    try {
      if (mode === "xray") {
        const res = await api.inspectRemoteZip(url.trim());
        setZipData(res);
        setSelectedZipPaths(new Set());
      } else if (mode === "slicer") {
        const res = await api.inspectSlicer(url.trim());
        const d = res.duration_sec || 60;
        setSliceDuration(d);
        setSliceStart(0);
        setSliceEnd(Math.min(d, 30));
      } else {
        const res = await api.probeMedia(url.trim());
        setMediaProbe(res);
        setSelectedVideoFmt(res.video_tracks[0]?.format_id || "");
        setSelectedAudioFmts(res.audio_tracks[0] ? [res.audio_tracks[0].format_id] : []);
        setSelectedSubLangs([]);
        setLiveDvr(Boolean(res.is_live));
      }
    } catch (e) {
      onNotify(String(e));
    } finally {
      setProbing(false);
    }
  }

  async function handleSubmit() {
    if (!url.trim()) return;
    setProbing(true);
    try {
      const targetUrl = url.trim();
      if (targetUrl.toLowerCase().startsWith("magnet:") || targetUrl.toLowerCase().endsWith(".torrent")) {
        await api.addTorrent(targetUrl, true);
        onNotify("BitTorrent swarm added");
        onCreated();
        onClose();
        return;
      }
      if (mode === "xray" && zipData) {
        if (selectedZipPaths.size === 0) throw new Error("Select at least one archive entry");
        const res = await api.extractRemoteZip(targetUrl, Array.from(selectedZipPaths));
        onNotify(`Extracted ${res.extracted_files.length} file(s) · Saved ${res.savings_percent}% bandwidth (${formatBytes(res.bytes_saved)})`);
        onCreated();
        onClose();
        return;
      }
      if (mode === "slicer") {
        await api.cutVideoSlice({ url: targetUrl, start_sec: sliceStart, end_sec: sliceEnd });
        onNotify(`Zero-Download Video Slice queued (${sliceStart}s - ${sliceEnd}s)`);
        onCreated();
        onClose();
        return;
      }

      const chosenTrack = mediaProbe?.video_tracks.find((v) => v.format_id === selectedVideoFmt);
      const useStudioMultitrack =
        !liveDvr && Boolean(mediaProbe) && (selectedAudioFmts.length > 0 || selectedSubLangs.length > 0);
      await api.createDownload({
        url: useStudioMultitrack ? targetUrl : chosenTrack?.url || targetUrl,
        filename: mediaProbe?.title ? `${mediaProbe.title}.${chosenTrack?.ext || "mp4"}` : undefined,
        max_connections: connections,
        expected_sha256: sha256.trim() || undefined,
        post_convert: postConvert || undefined,
        sponsorblock,
        preferred_tier: preferredTier || undefined,
        source_kind: liveDvr ? "live_dvr" : mediaProbe ? "video_pinpoint" : "direct",
        format_id: selectedVideoFmt || undefined,
        audio_format_ids: liveDvr ? [] : selectedAudioFmts,
        subtitle_langs: liveDvr ? [] : selectedSubLangs,
        thumbnail_url: mediaProbe?.thumbnail || undefined,
        media_title: mediaProbe?.title || undefined,
      });
      onCreated();
      onClose();
    } catch (e) {
      onNotify(String(e));
    } finally {
      setProbing(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(8, 9, 11, 0.76)" }}
      onClick={onClose}
    >
      <div
        className="w-full max-w-[660px] rounded-[8px] overflow-hidden shadow-2xl"
        style={{ background: "var(--bg-rail)", border: "1px solid var(--border-strong)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 h-12 flex items-center justify-between border-b" style={{ borderColor: "var(--border-hairline)" }}>
          <div className="font-semibold text-[13.5px]">New Transfer &amp; Precision Probe</div>
          <button
            type="button"
            onClick={onClose}
            className="k-btn w-7 h-7"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-secondary)" }}
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>

        <div className="p-4 flex flex-col gap-4 max-h-[80vh] overflow-y-auto">
          <div className="grid grid-cols-3 gap-1.5 p-1 rounded-[6px]" style={{ background: "var(--bg-well)" }}>
            {[
              { id: "standard", label: "Direct / Media Matrix", icon: Layers },
              { id: "slicer", label: "Zero-DL Video Slicer", icon: Scissors },
              { id: "xray", label: "Remote ZIP X-Ray", icon: FileArchive },
            ].map((m) => {
              const Icon = m.icon;
              const active = mode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setMode(m.id as typeof mode)}
                  className="k-btn h-8 text-[11.5px]"
                  style={{
                    background: active ? "var(--bg-panel)" : "transparent",
                    color: active ? "var(--accent)" : "var(--text-secondary)",
                    border: active ? "1px solid var(--border-hairline)" : "1px solid transparent",
                  }}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{m.label}</span>
                </button>
              );
            })}
          </div>

          <div>
            <label className="block mono text-[10px] uppercase tracking-wider mb-1.5" style={{ color: "var(--text-muted)" }}>
              TARGET URL, MAGNET, OR COPY-AS-CURL
            </label>
            <div className="flex gap-2">
              <input
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://... or curl '...' or magnet:?xt=..."
                className="flex-1 h-9 px-3 rounded-[6px] text-[12.5px] outline-none"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              />
              <button
                type="button"
                disabled={probing || !url.trim()}
                onClick={handleProbe}
                className="k-btn h-9 px-3.5"
                style={{ background: "var(--bg-panel)", border: "1px solid var(--border-strong)", color: "var(--text-primary)" }}
              >
                <Sparkles className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
                <span>{probing ? "Probing..." : "Inspect"}</span>
              </button>
            </div>
          </div>

          {mode === "standard" && (
            <>
              {mediaProbe && (
                <div className="p-3 rounded-[6px] border" style={{ background: "var(--bg-well)", borderColor: "var(--border-hairline)" }}>
                  <div className="flex items-center justify-between gap-2 mb-2">
                    <div className="font-semibold text-[12.5px] truncate">{mediaProbe.title}</div>
                    <span className="mono text-[10px]" style={{ color: "var(--accent)" }}>
                      {mediaProbe.extractor} · {formatDuration(mediaProbe.duration)}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5 max-h-[140px] overflow-y-auto">
                    {mediaProbe.video_tracks.slice(0, 8).map((t) => (
                      <button
                        key={t.format_id}
                        type="button"
                        onClick={() => setSelectedVideoFmt(t.format_id)}
                        className="k-btn justify-between px-2.5 py-1.5 text-[11px] mono"
                        style={{
                          background: selectedVideoFmt === t.format_id ? "var(--accent-soft)" : "var(--bg-panel)",
                          border: `1px solid ${selectedVideoFmt === t.format_id ? "var(--accent)" : "var(--border-hairline)"}`,
                          color: "var(--text-primary)",
                        }}
                      >
                        <span>{t.resolution || t.ext}</span>
                        <span style={{ color: "var(--text-secondary)" }}>{formatBytes(t.filesize)}</span>
                      </button>
                    ))}
                  </div>
                  {mediaProbe.audio_tracks.length > 0 && (
                    <div className="mt-2.5 pt-2 border-t" style={{ borderColor: "var(--border-hairline)" }}>
                      <div className="mono text-[10px] uppercase tracking-wider mb-1.5" style={{ color: "var(--text-muted)" }}>
                        MULTI-AUDIO TRACKS (MERGE ALL CHECKED)
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {mediaProbe.audio_tracks.slice(0, 6).map((a) => {
                          const checked = selectedAudioFmts.includes(a.format_id);
                          return (
                            <label
                              key={a.format_id}
                              className="inline-flex items-center gap-1.5 px-2 py-1 rounded text-[11px] mono cursor-pointer"
                              style={{
                                background: checked ? "var(--accent-soft)" : "var(--bg-panel)",
                                border: `1px solid ${checked ? "var(--accent)" : "var(--border-hairline)"}`,
                              }}
                            >
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() =>
                                  setSelectedAudioFmts((prev) =>
                                    prev.includes(a.format_id) ? prev.filter((x) => x !== a.format_id) : [...prev, a.format_id]
                                  )
                                }
                                style={{ accentColor: "var(--accent)" }}
                              />
                              <span>{a.language || a.acodec || a.format_id}</span>
                              {a.tbr ? <span style={{ color: "var(--text-muted)" }}>{Math.round(a.tbr)}k</span> : null}
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {Object.keys(mediaProbe.subtitles || {}).length > 0 && (
                    <div className="mt-2.5 pt-2 border-t" style={{ borderColor: "var(--border-hairline)" }}>
                      <div className="mono text-[10px] uppercase tracking-wider mb-1.5" style={{ color: "var(--text-muted)" }}>
                        SUBTITLE STREAMS
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {Object.keys(mediaProbe.subtitles).slice(0, 10).map((lang) => {
                          const checked = selectedSubLangs.includes(lang);
                          return (
                            <label
                              key={lang}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] mono cursor-pointer"
                              style={{
                                background: checked ? "var(--accent-soft)" : "var(--bg-panel)",
                                border: `1px solid ${checked ? "var(--accent)" : "var(--border-hairline)"}`,
                              }}
                            >
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() =>
                                  setSelectedSubLangs((prev) =>
                                    prev.includes(lang) ? prev.filter((x) => x !== lang) : [...prev, lang]
                                  )
                                }
                                style={{ accentColor: "var(--accent)" }}
                              />
                              <span>{lang}</span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {mediaProbe.sponsorblock_segments.length > 0 && (
                    <label className="mt-2.5 flex items-center gap-2 text-[11.5px] cursor-pointer">
                      <input
                        type="checkbox"
                        checked={sponsorblock}
                        onChange={(e) => setSponsorblock(e.target.checked)}
                        style={{ accentColor: "var(--accent)" }}
                      />
                      <span>Auto-trim {mediaProbe.sponsorblock_segments.length} SponsorBlock segments via FFmpeg</span>
                    </label>
                  )}
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mono text-[10px] uppercase tracking-wider mb-1" style={{ color: "var(--text-muted)" }}>
                    WORKERS ({connections})
                  </label>
                  <input
                    type="range"
                    min={1}
                    max={32}
                    value={connections}
                    onChange={(e) => setConnections(Number(e.target.value))}
                    className="w-full"
                    style={{ accentColor: "var(--accent)" }}
                  />
                </div>
                <div>
                  <label className="block mono text-[10px] uppercase tracking-wider mb-1" style={{ color: "var(--text-muted)" }}>
                    TUNNEL OVERRIDE
                  </label>
                  <select
                    value={preferredTier}
                    onChange={(e) => setPreferredTier(e.target.value)}
                    className="w-full h-8 px-2 rounded text-[12px]"
                    style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                  >
                    <option value="">Auto Adaptive (Recommended)</option>
                    <option value="DIRECT">DIRECT (HTTP/2+3 BoringSSL)</option>
                    <option value="SYSTEM_VPN">SYSTEM_VPN (Tun/WireGuard)</option>
                    <option value="PROXY_PASSTHROUGH">PROXY_PASSTHROUGH</option>
                    <option value="BROWSER_VPN_RELAY">BROWSER_VPN_RELAY (Zero-407)</option>
                  </select>
                </div>
                <div>
                  <label className="block mono text-[10px] uppercase tracking-wider mb-1" style={{ color: "var(--text-muted)" }}>
                    STUDIO CONVERT
                  </label>
                  <select
                    value={postConvert}
                    onChange={(e) => setPostConvert(e.target.value)}
                    className="w-full h-8 px-2 rounded text-[12px]"
                    style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                  >
                    <option value="">Original Container</option>
                    <option value="mp4">MP4 Faststart</option>
                    <option value="mkv">MKV Lossless</option>
                    <option value="mp3">Audio MP3 320k</option>
                    <option value="flac">Lossless FLAC</option>
                    <option value="podcast">Podcast Mode (EBU R128)</option>
                  </select>
                </div>
                <div>
                  <label className="block mono text-[10px] uppercase tracking-wider mb-1" style={{ color: "var(--text-muted)" }}>
                    EXPECTED SHA-256
                  </label>
                  <input
                    value={sha256}
                    onChange={(e) => setSha256(e.target.value)}
                    placeholder="Optional checksum..."
                    className="w-full h-8 px-2.5 rounded mono text-[11px]"
                    style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                  />
                </div>
              </div>

              <label className="flex items-center gap-2 text-[11.5px] cursor-pointer" style={{ color: "var(--text-secondary)" }}>
                <input
                  type="checkbox"
                  checked={liveDvr}
                  onChange={(e) => setLiveDvr(e.target.checked)}
                  style={{ accentColor: "var(--accent)" }}
                />
                <span>Live HLS DVR Mode (continuous segment capture until manually stopped)</span>
              </label>
            </>
          )}

          {mode === "slicer" && (
            <div className="p-3 rounded-[6px] border flex flex-col gap-3" style={{ background: "var(--bg-well)", borderColor: "var(--border-hairline)" }}>
              <div className="flex justify-between mono text-[11px]" style={{ color: "var(--text-secondary)" }}>
                <span>TIMELINE DURATION: {sliceDuration > 0 ? formatDuration(sliceDuration) : "Click Inspect or enter seconds"}</span>
                <span style={{ color: "var(--accent)" }}>CLIP: {(sliceEnd - sliceStart).toFixed(1)}s</span>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
                    START (SECONDS)
                  </label>
                  <input
                    type="number"
                    min={0}
                    step={0.5}
                    value={sliceStart}
                    onChange={(e) => setSliceStart(Number(e.target.value))}
                    className="w-full h-8 px-2.5 rounded mono text-[12px]"
                    style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                  />
                </div>
                <div>
                  <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
                    END (SECONDS)
                  </label>
                  <input
                    type="number"
                    min={0.5}
                    step={0.5}
                    value={sliceEnd}
                    onChange={(e) => setSliceEnd(Number(e.target.value))}
                    className="w-full h-8 px-2.5 rounded mono text-[12px]"
                    style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
                  />
                </div>
              </div>
            </div>
          )}

          {mode === "xray" && zipData && (
            <div className="p-3 rounded-[6px] border" style={{ background: "var(--bg-well)", borderColor: "var(--border-hairline)" }}>
              <div className="flex items-center justify-between mono text-[11px] mb-2">
                <span>ARCHIVE: {formatBytes(zipData.archive_size)} ({zipData.entry_count} entries)</span>
                <span style={{ color: "var(--ok)" }}>INDEX FETCHED: {formatBytes(zipData.bytes_fetched_for_index)}</span>
              </div>
              <div className="max-h-[200px] overflow-y-auto divide-y" style={{ borderColor: "var(--border-hairline)" }}>
                {zipData.entries.filter((e) => !e.is_dir).map((ent) => {
                  const checked = selectedZipPaths.has(ent.path);
                  return (
                    <label
                      key={ent.path}
                      className="py-1.5 flex items-center justify-between gap-2 text-[11.5px] cursor-pointer"
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => {
                            const next = new Set(selectedZipPaths);
                            if (checked) next.delete(ent.path);
                            else next.add(ent.path);
                            setSelectedZipPaths(next);
                          }}
                          style={{ accentColor: "var(--accent)" }}
                        />
                        <span className="truncate mono text-[11px]">{ent.path}</span>
                      </span>
                      <span className="mono text-[10px] shrink-0" style={{ color: "var(--text-secondary)" }}>
                        {formatBytes(ent.uncompressed_size)}
                      </span>
                    </label>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        <div className="px-4 py-3 border-t flex justify-end gap-2" style={{ borderColor: "var(--border-hairline)" }}>
          <button
            type="button"
            onClick={onClose}
            className="k-btn h-8 px-3"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-secondary)" }}
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={probing || !url.trim()}
            onClick={handleSubmit}
            className="k-btn h-8 px-4"
            style={{ background: "var(--accent)", color: "#FFFFFF" }}
          >
            {mode === "xray" ? "Extract Selected Only" : mode === "slicer" ? "Slice Time Range" : "Start Transfer"}
          </button>
        </div>
      </div>
    </div>
  );
}
