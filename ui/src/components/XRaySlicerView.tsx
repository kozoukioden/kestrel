import { useEffect, useState } from "react";
import { FileArchive, Scissors, Sparkles } from "lucide-react";
import type { RemoteZipInspectResponse } from "../types";
import { api } from "../lib/api";
import { formatBytes, formatDuration } from "../lib/format";

interface Props {
  initialUrl?: string;
  onNotify: (msg: string) => void;
  onRefresh: () => void;
}

export function XRaySlicerView({ initialUrl = "", onNotify, onRefresh }: Props) {
  const [zipUrl, setZipUrl] = useState(initialUrl);
  const [zipMeta, setZipMeta] = useState<RemoteZipInspectResponse | null>(null);
  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(new Set());
  const [zipBusy, setZipBusy] = useState(false);

  const [sliceUrl, setSliceUrl] = useState(initialUrl);
  const [duration, setDuration] = useState(0);
  const [startSec, setStartSec] = useState(0);
  const [endSec, setEndSec] = useState(15);
  const [sliceBusy, setSliceBusy] = useState(false);

  useEffect(() => {
    if (initialUrl) {
      setZipUrl(initialUrl);
      setSliceUrl(initialUrl);
    }
  }, [initialUrl]);

  async function inspectZip() {
    if (!zipUrl.trim()) return;
    setZipBusy(true);
    try {
      const res = await api.inspectRemoteZip(zipUrl.trim());
      setZipMeta(res);
      setSelectedPaths(new Set());
    } catch (e) {
      onNotify(String(e));
    } finally {
      setZipBusy(false);
    }
  }

  async function extractZip() {
    if (!zipMeta || selectedPaths.size === 0) return;
    setZipBusy(true);
    try {
      const res = await api.extractRemoteZip(zipUrl.trim(), Array.from(selectedPaths));
      onNotify(`Extracted ${res.extracted_files.length} file(s) · Saved ${res.savings_percent}% (${formatBytes(res.bytes_saved)})`);
      onRefresh();
    } catch (e) {
      onNotify(String(e));
    } finally {
      setZipBusy(false);
    }
  }

  async function inspectVideo() {
    if (!sliceUrl.trim()) return;
    setSliceBusy(true);
    try {
      const res = await api.inspectSlicer(sliceUrl.trim());
      const d = res.duration_sec || 60;
      setDuration(d);
      setStartSec(0);
      setEndSec(Math.min(d, 20));
    } catch (e) {
      onNotify(String(e));
    } finally {
      setSliceBusy(false);
    }
  }

  async function runSlice() {
    if (!sliceUrl.trim()) return;
    setSliceBusy(true);
    try {
      await api.cutVideoSlice({ url: sliceUrl.trim(), start_sec: startSec, end_sec: endSec });
      onNotify(`Zero-Download Video Slice started (${startSec}s -> ${endSec}s)`);
      onRefresh();
    } catch (e) {
      onNotify(String(e));
    } finally {
      setSliceBusy(false);
    }
  }

  return (
    <div className="p-6 grid grid-cols-1 xl:grid-cols-2 gap-6 max-w-[1260px]">
      {/* Remote ZIP X-Ray */}
      <section className="p-5 rounded-[8px] border flex flex-col gap-4" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <div className="flex items-center gap-2.5">
          <FileArchive className="w-5 h-5" style={{ color: "var(--accent)" }} />
          <div>
            <h2 className="font-semibold text-[15px]">Remote ZIP X-Ray</h2>
            <p className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
              Read trailing Central Directory of multi-GB remote archives and pull single files via HTTP Range.
            </p>
          </div>
        </div>

        <div className="flex gap-2">
          <input
            value={zipUrl}
            onChange={(e) => setZipUrl(e.target.value)}
            placeholder="https://.../large-release.zip"
            className="flex-1 h-9 px-3 rounded-[6px] mono text-[12px] outline-none"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
          />
          <button
            type="button"
            disabled={zipBusy || !zipUrl.trim()}
            onClick={inspectZip}
            className="k-btn h-9 px-3.5"
            style={{ background: "var(--bg-panel)", border: "1px solid var(--border-strong)", color: "var(--text-primary)" }}
          >
            <Sparkles className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
            <span>{zipBusy ? "Scanning..." : "X-Ray"}</span>
          </button>
        </div>

        {zipMeta && (
          <>
            <div className="flex justify-between mono text-[11px] px-3 py-2 rounded" style={{ background: "var(--bg-well)" }}>
              <span>FULL ARCHIVE: {formatBytes(zipMeta.archive_size)}</span>
              <span style={{ color: "var(--ok)" }}>INDEX COST: {formatBytes(zipMeta.bytes_fetched_for_index)}</span>
            </div>
            <div className="max-h-[260px] overflow-y-auto rounded border divide-y" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
              {zipMeta.entries.filter((e) => !e.is_dir).map((ent) => {
                const checked = selectedPaths.has(ent.path);
                return (
                  <label key={ent.path} className="px-3 py-2 flex items-center justify-between gap-2 text-[11.5px] cursor-pointer">
                    <span className="flex items-center gap-2 min-w-0">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => {
                          const next = new Set(selectedPaths);
                          if (checked) next.delete(ent.path);
                          else next.add(ent.path);
                          setSelectedPaths(next);
                        }}
                        style={{ accentColor: "var(--accent)" }}
                      />
                      <span className="mono truncate text-[11px]">{ent.path}</span>
                    </span>
                    <span className="mono text-[10.5px]" style={{ color: "var(--text-secondary)" }}>
                      {formatBytes(ent.uncompressed_size)}
                    </span>
                  </label>
                );
              })}
            </div>
            <button
              type="button"
              disabled={zipBusy || selectedPaths.size === 0}
              onClick={extractZip}
              className="k-btn h-9 px-4 self-end"
              style={{ background: "var(--accent)", color: "#fff" }}
            >
              Extract {selectedPaths.size} Selected File(s) Only
            </button>
          </>
        )}
      </section>

      {/* Zero-Download Video Slicer */}
      <section className="p-5 rounded-[8px] border flex flex-col gap-4" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <div className="flex items-center gap-2.5">
          <Scissors className="w-5 h-5" style={{ color: "var(--accent)" }} />
          <div>
            <h2 className="font-semibold text-[15px]">Zero-Download Video Slicer</h2>
            <p className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
              Fetch only overlapping HLS/DASH segments or HTTP MP4 ranges for your exact clip window.
            </p>
          </div>
        </div>

        <div className="flex gap-2">
          <input
            value={sliceUrl}
            onChange={(e) => setSliceUrl(e.target.value)}
            placeholder="https://.../stream.m3u8 or video.mp4"
            className="flex-1 h-9 px-3 rounded-[6px] mono text-[12px] outline-none"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
          />
          <button
            type="button"
            disabled={sliceBusy || !sliceUrl.trim()}
            onClick={inspectVideo}
            className="k-btn h-9 px-3.5"
            style={{ background: "var(--bg-panel)", border: "1px solid var(--border-strong)", color: "var(--text-primary)" }}
          >
            Inspect
          </button>
        </div>

        <div className="p-3 rounded-[6px] flex flex-col gap-3" style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)" }}>
          <div className="flex justify-between mono text-[11px]" style={{ color: "var(--text-secondary)" }}>
            <span>SOURCE DURATION: {duration > 0 ? formatDuration(duration) : "Ready"}</span>
            <span style={{ color: "var(--accent)" }}>WINDOW: {(endSec - startSec).toFixed(1)}s</span>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
                START (SEC)
              </label>
              <input
                type="number"
                min={0}
                step={0.5}
                value={startSec}
                onChange={(e) => setStartSec(Number(e.target.value))}
                className="w-full h-8 px-2.5 rounded mono text-[12px]"
                style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              />
            </div>
            <div>
              <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
                END (SEC)
              </label>
              <input
                type="number"
                min={0.5}
                step={0.5}
                value={endSec}
                onChange={(e) => setEndSec(Number(e.target.value))}
                className="w-full h-8 px-2.5 rounded mono text-[12px]"
                style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              />
            </div>
          </div>
        </div>

        <button
          type="button"
          disabled={sliceBusy || !sliceUrl.trim() || endSec <= startSec}
          onClick={runSlice}
          className="k-btn h-9 px-4 self-end"
          style={{ background: "var(--accent)", color: "#fff" }}
        >
          <Scissors className="w-3.5 h-3.5" /> Slice Remote Clip Now
        </button>
      </section>
    </div>
  );
}
