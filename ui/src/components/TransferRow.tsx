import {
  AlertTriangle,
  CheckCircle2,
  FolderOpen,
  Pause,
  Play,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Tv,
} from "lucide-react";
import type { DownloadRecord } from "../types";
import { domainFromUrl, formatBytes, formatEta, formatSpeed } from "../lib/format";
import { SegmentRibbon } from "./SegmentRibbon";

interface Props {
  record: DownloadRecord;
  selected: boolean;
  onSelect: () => void;
  onPause: () => void;
  onResume: (bypass?: boolean) => void;
  onDelete: () => void;
  onOpenFolder: () => void;
  onPreview: () => void;
}

export function TransferRow({
  record,
  selected,
  onSelect,
  onPause,
  onResume,
  onDelete,
  onOpenFolder,
  onPreview,
}: Props) {
  const isQuarantined = record.status === "quarantined";
  const isDownloading = record.status === "downloading" || record.status === "probing";
  const isCompleted = record.status === "completed";

  const tierColors: Record<string, { fg: string; bg: string }> = {
    BROWSER_VPN_RELAY: { fg: "var(--ok)", bg: "var(--ok-soft)" },
    SYSTEM_VPN: { fg: "var(--ok)", bg: "var(--ok-soft)" },
    PROXY_PASSTHROUGH: { fg: "var(--warn)", bg: "var(--warn-soft)" },
    DIRECT: { fg: "var(--text-secondary)", bg: "var(--bg-well)" },
  };
  const tc = tierColors[record.tunnel_tier] || tierColors.DIRECT;

  return (
    <div
      onClick={onSelect}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect();
        }
      }}
      className="px-4 py-3 cursor-pointer select-none border-b transition-colors duration-100"
      style={{
        borderColor: "var(--border-hairline)",
        background: selected ? "var(--bg-hover)" : "transparent",
        boxShadow: selected ? "inset 2px 0 0 var(--accent)" : "none",
      }}
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0 flex-1">
          {record.thumbnail_url ? (
            <img
              src={record.thumbnail_url}
              alt=""
              className="w-11 h-7 rounded-[4px] object-cover shrink-0"
              style={{ border: "1px solid var(--border-hairline)", background: "var(--bg-well)" }}
            />
          ) : (
            <div
              className="w-8 h-8 rounded-[5px] flex items-center justify-center shrink-0 mono text-[10px] font-semibold uppercase"
              style={{
                background: isQuarantined ? "var(--danger-soft)" : "var(--bg-well)",
                border: `1px solid ${isQuarantined ? "var(--danger)" : "var(--border-hairline)"}`,
                color: isQuarantined ? "var(--danger)" : "var(--text-secondary)",
              }}
            >
              {isQuarantined ? "!" : record.filename.split(".").pop()?.slice(0, 4) || "BIN"}
            </div>
          )}

          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="font-semibold truncate text-[13px]" style={{ color: "var(--text-primary)" }}>
                {record.filename}
              </span>
              {record.security.magic_verified && !isQuarantined && (
                <span title={`Magic-Byte Verified (${record.security.detected_type})`}>
                  <ShieldCheck className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--ok)" }} />
                </span>
              )}
              {isQuarantined && (
                <span
                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] mono font-medium"
                  style={{ background: "var(--danger-soft)", color: "var(--danger)" }}
                >
                  <ShieldAlert className="w-3 h-3" /> SPOOF QUARANTINED
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2 mt-0.5 text-[11px]" style={{ color: "var(--text-secondary)" }}>
              <span className="truncate max-w-[180px]">{domainFromUrl(record.url)}</span>
              <span>·</span>
              <span>{record.category}</span>
              <span className="mono px-1.5 py-[1px] rounded text-[10px]" style={{ color: tc.fg, background: tc.bg }}>
                {record.tunnel_tier}
              </span>
              <span className="mono text-[10px]" style={{ color: "var(--text-muted)" }}>
                {record.http_protocol} · {record.connections}T
              </span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-4 shrink-0">
          <div className="text-right mono">
            <div className="text-[12px] font-medium" style={{ color: isDownloading ? "var(--accent)" : "var(--text-primary)" }}>
              {isDownloading
                ? formatSpeed(record.speed_bps)
                : isCompleted
                ? "DONE"
                : record.status.toUpperCase()}
            </div>
            <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
              {formatBytes(record.downloaded_bytes)}
              {record.total_bytes > 0 ? ` / ${formatBytes(record.total_bytes)}` : ""}
              {isDownloading && record.eta_seconds ? ` · ${formatEta(record.eta_seconds)}` : ""}
            </div>
          </div>

          <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
            {record.stream_ready && (
              <button
                type="button"
                onClick={onPreview}
                title="Instant Stream-While-Downloading Preview"
                className="k-btn w-7 h-7"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--accent)" }}
              >
                <Tv className="w-3.5 h-3.5" />
              </button>
            )}
            {isDownloading ? (
              <button
                type="button"
                onClick={onPause}
                title="Pause transfer"
                className="k-btn w-7 h-7"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              >
                <Pause className="w-3.5 h-3.5" />
              </button>
            ) : (record.status === "paused" || record.status === "error" || record.status === "cancelled") ? (
              <button
                type="button"
                onClick={() => onResume(false)}
                title="Resume transfer"
                className="k-btn w-7 h-7"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--accent)" }}
              >
                <Play className="w-3.5 h-3.5" />
              </button>
            ) : null}

            {isCompleted && (
              <button
                type="button"
                onClick={onOpenFolder}
                title="Show in Explorer"
                className="k-btn w-7 h-7"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--ok)" }}
              >
                <FolderOpen className="w-3.5 h-3.5" />
              </button>
            )}

            <button
              type="button"
              onClick={onDelete}
              title="Remove transfer"
              className="k-btn w-7 h-7"
              style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-secondary)" }}
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      <div className="mt-2.5 flex items-center gap-3">
        <div className="flex-1">
          <SegmentRibbon
            segments={record.segments}
            totalBytes={record.total_bytes}
            progress={record.progress}
            status={record.status}
          />
        </div>
        <span className="mono text-[11px] w-12 text-right" style={{ color: "var(--text-secondary)" }}>
          {record.progress.toFixed(1)}%
        </span>
      </div>

      {(isQuarantined || (record.status === "error" && record.error_message)) && (
        <div
          className="mt-2 px-2.5 py-1.5 rounded flex items-center justify-between gap-2 text-[11px]"
          style={{ background: "var(--danger-soft)", color: "var(--danger)", border: "1px solid rgba(239,68,68,0.3)" }}
          onClick={(e) => e.stopPropagation()}
        >
          <span className="flex items-center gap-1.5 truncate">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            {record.error_message || record.security.reason}
          </span>
          {isQuarantined && (
            <button
              type="button"
              onClick={() => onResume(true)}
              className="k-btn px-2 py-0.5 text-[10px] mono"
              style={{ background: "var(--danger)", color: "#fff" }}
            >
              Override &amp; Trust
            </button>
          )}
        </div>
      )}

      {isCompleted && record.security.checksum_match === true && (
        <div className="mt-1.5 flex items-center gap-1 text-[10px] mono" style={{ color: "var(--ok)" }}>
          <CheckCircle2 className="w-3 h-3" /> SHA-256 MATCH VERIFIED
        </div>
      )}
      {record.security.checksum_match === false && (
        <div className="mt-1.5 flex items-center gap-1 text-[10px] mono" style={{ color: "var(--danger)" }}>
          <AlertTriangle className="w-3 h-3" /> SHA-256 CHECKSUM MISMATCH — INTEGRITY FAILED
        </div>
      )}
    </div>
  );
}
