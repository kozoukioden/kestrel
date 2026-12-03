import type { SegmentState } from "../types";

interface Props {
  segments: SegmentState[];
  totalBytes: number;
  progress: number;
  status: string;
}

export function SegmentRibbon({ segments, totalBytes, progress, status }: Props) {
  if (!segments.length || totalBytes <= 0) {
    const fillColor =
      status === "quarantined"
        ? "var(--danger)"
        : status === "completed"
        ? "var(--ok)"
        : status === "paused"
        ? "var(--warn)"
        : "var(--accent)";
    return (
      <div
        className="w-full h-[7px] rounded-[2px] overflow-hidden"
        style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)" }}
      >
        <div
          className="h-full transition-[width] duration-150"
          style={{ width: `${Math.min(100, Math.max(0, progress))}%`, background: fillColor }}
        />
      </div>
    );
  }

  return (
    <div
      className="w-full h-[7px] rounded-[2px] overflow-hidden flex gap-[1px]"
      style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)" }}
      title={`${segments.length} work-stealing segments`}
    >
      {segments.map((seg) => {
        const span = Math.max(1, seg.end >= seg.start ? seg.end - seg.start + 1 : 1);
        const pctWidth = Math.max(0.5, (span / totalBytes) * 100);
        const segFill = Math.min(100, (seg.downloaded / span) * 100);
        const isStealing = seg.state === "stealing";
        const barColor =
          status === "quarantined"
            ? "var(--danger)"
            : status === "completed" || seg.state === "done"
            ? "var(--ok)"
            : isStealing
            ? "var(--warn)"
            : "var(--accent)";
        return (
          <div
            key={`${seg.index}-${seg.start}`}
            className="h-full relative overflow-hidden"
            style={{ width: `${pctWidth}%`, background: "rgba(255,255,255,0.04)" }}
          >
            <div
              className={`h-full ${isStealing ? "steal-flash" : ""}`}
              style={{ width: `${segFill}%`, background: barColor }}
            />
          </div>
        );
      })}
    </div>
  );
}
