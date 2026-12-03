import { useEffect, useState } from "react";
import { Download, Radar, Trash2 } from "lucide-react";
import type { RadarItem } from "../types";
import { api } from "../lib/api";
import { formatDuration } from "../lib/format";

interface Props {
  onQueued: () => void;
  onNotify: (msg: string) => void;
}

export function MediaRadarView({ onQueued, onNotify }: Props) {
  const [items, setItems] = useState<RadarItem[]>([]);

  async function load() {
    try {
      const res = await api.listRadar();
      setItems(res.items || []);
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function downloadOne(item: RadarItem) {
    await api.createDownload({
      url: item.media_url,
      filename: `${(item.author || "media").replace(/^@/, "")}_${item.id}.mp4`,
      thumbnail_url: item.thumbnail_url || undefined,
      media_title: item.title,
      page_url: item.page_url,
      source_kind: item.media_type === "hls" ? "hls" : "video_pinpoint",
    });
    onNotify(`Queued ${item.title || item.id}`);
    onQueued();
  }

  return (
    <div className="p-6 flex flex-col gap-5 max-w-[1160px]">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-[18px] font-semibold tracking-tight">Cross-Tab Media Radar</h1>
          <p className="text-[12.5px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
            DOM-bound videos and MSE streams harvested live from every open browser tab—identified by poster, tweet status, and 64-byte micro-hash so streams never mix.
          </p>
        </div>
        {items.length > 0 && (
          <button
            type="button"
            onClick={async () => {
              await api.clearRadar();
              setItems([]);
            }}
            className="k-btn h-8 px-3"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-secondary)" }}
          >
            <Trash2 className="w-3.5 h-3.5" /> Clear Radar
          </button>
        )}
      </div>

      {items.length === 0 ? (
        <div
          className="p-10 rounded-[8px] border text-center flex flex-col items-center gap-2"
          style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}
        >
          <Radar className="w-7 h-7" style={{ color: "var(--accent)" }} />
          <div className="font-semibold text-[13.5px]">Waiting for browser extension telemetry</div>
          <div className="text-[12px] max-w-[440px]" style={{ color: "var(--text-secondary)" }}>
            Browse X/Twitter, Instagram, Reddit, or any streaming page with the Kestrel MV3 extension loaded. Every video element appears here with its exact bound stream and thumbnail.
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {items.map((item) => (
            <div
              key={item.id}
              className="rounded-[8px] border overflow-hidden flex flex-col justify-between"
              style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}
            >
              <div>
                <div className="relative aspect-video bg-[#090A0B] border-b" style={{ borderColor: "var(--border-hairline)" }}>
                  {item.thumbnail_url ? (
                    <img src={item.thumbnail_url} alt="" className="w-full h-full object-cover" />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center mono text-[11px]" style={{ color: "var(--text-muted)" }}>
                      {item.media_type.toUpperCase()} STREAM
                    </div>
                  )}
                  <span
                    className="absolute top-2 left-2 mono text-[10px] px-1.5 py-0.5 rounded"
                    style={{ background: "rgba(14,15,17,0.88)", color: "var(--accent)", border: "1px solid rgba(255,255,255,0.12)" }}
                  >
                    {item.attribution_layer.toUpperCase()}
                  </span>
                  {item.duration_sec ? (
                    <span className="absolute bottom-2 right-2 mono text-[10px] px-1.5 py-0.5 rounded bg-black/75 text-white">
                      {formatDuration(item.duration_sec)}
                    </span>
                  ) : null}
                </div>
                <div className="p-3">
                  <div className="font-semibold text-[12.5px] line-clamp-2">{item.title || "Captured Video"}</div>
                  <div className="mono text-[10.5px] mt-1 truncate" style={{ color: "var(--text-secondary)" }}>
                    {item.author ? `${item.author} · ` : ""}
                    {item.tab_title}
                  </div>
                </div>
              </div>
              <div className="px-3 pb-3 flex items-center justify-between gap-2">
                <span className="mono text-[10px]" style={{ color: "var(--text-muted)" }}>
                  {item.resolution || item.media_type.toUpperCase()}
                </span>
                <button
                  type="button"
                  onClick={() => downloadOne(item)}
                  className="k-btn h-7 px-3"
                  style={{ background: "var(--accent)", color: "#fff" }}
                >
                  <Download className="w-3 h-3" /> Pull Video
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
