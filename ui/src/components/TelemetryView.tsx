import { useEffect, useState } from "react";
import type { SavingsSummary, TunnelSummary } from "../types";
import { api } from "../lib/api";
import { formatBytes, formatSpeed } from "../lib/format";

interface Props {
  savings: SavingsSummary | null;
  tunnel: TunnelSummary | null;
}

export function TelemetryView({ savings, tunnel }: Props) {
  const [samples, setSamples] = useState<{ ts: number; speed_bps: number; active_count: number; tier: string }[]>([]);
  const totalSaved = savings?.total_saved_bytes ?? 0;

  useEffect(() => {
    let alive = true;
    const pull = () => {
      api.getTelemetry().then((r) => {
        if (alive) setSamples(r.samples || []);
      }).catch(() => {});
    };
    pull();
    const id = window.setInterval(pull, 5000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [totalSaved]);

  const maxSpeed = Math.max(1024, ...samples.map((s) => s.speed_bps));
  const w = 720;
  const h = 150;
  const points = samples
    .map((s, idx) => {
      const x = samples.length > 1 ? (idx / (samples.length - 1)) * w : w;
      const y = h - Math.max(4, (s.speed_bps / maxSpeed) * (h - 14));
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  return (
    <div className="p-6 flex flex-col gap-5 max-w-[1140px]">
      <div>
        <h1 className="text-[18px] font-semibold tracking-tight">Bandwidth Telemetry &amp; Efficiency Ledger</h1>
        <p className="text-[12.5px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
          Real-time throughput instrumentation and verified bandwidth saved via Remote ZIP X-Ray, Zero-Download Video Slicing, and Deduplication.
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="mono text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
            BANDWIDTH SAVED
          </div>
          <div className="mono text-[24px] font-bold mt-1" style={{ color: "var(--ok)" }}>
            {formatBytes(savings?.total_saved_bytes ?? 0)}
          </div>
          <div className="text-[11px] mt-1" style={{ color: "var(--text-secondary)" }}>
            Zero-DL Slicer + ZIP X-Ray + Dedup
          </div>
        </div>

        <div className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="mono text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
            BROWSER VPN RELAYED
          </div>
          <div className="mono text-[24px] font-bold mt-1" style={{ color: "var(--accent)" }}>
            {formatBytes(tunnel?.relay_total_bytes ?? 0)}
          </div>
          <div className="text-[11px] mt-1" style={{ color: "var(--text-secondary)" }}>
            Binary WebSocket frames via MV3 Offscreen
          </div>
        </div>

        <div className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="mono text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
            PEAK RECORDED SPEED
          </div>
          <div className="mono text-[24px] font-bold mt-1" style={{ color: "var(--text-primary)" }}>
            {formatSpeed(Math.max(0, ...samples.map((s) => s.speed_bps)))}
          </div>
          <div className="text-[11px] mt-1" style={{ color: "var(--text-secondary)" }}>
            Active Tier: {tunnel?.active_default_tier || "DIRECT"}
          </div>
        </div>
      </div>

      <div className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <div className="mono text-[10.5px] uppercase tracking-wider mb-3" style={{ color: "var(--text-muted)" }}>
          THROUGHPUT TIMELINE (LIVE SAMPLES)
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-[160px]" style={{ background: "var(--bg-well)", borderRadius: 6 }}>
          <line x1="0" y1={h / 2} x2={w} y2={h / 2} stroke="rgba(255,255,255,0.06)" strokeDasharray="4 4" />
          {samples.length > 1 && (
            <polyline fill="none" stroke="#E85520" strokeWidth="2.2" points={points} />
          )}
        </svg>
      </div>

      <div className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <div className="mono text-[10.5px] uppercase tracking-wider mb-3" style={{ color: "var(--text-muted)" }}>
          RECENT EFFICIENCY EVENTS
        </div>
        <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
          {(savings?.recent || []).map((ev) => (
            <div key={ev.id} className="py-2 flex items-center justify-between text-[12px]" style={{ borderColor: "var(--border-hairline)" }}>
              <div>
                <span className="mono text-[10px] px-1.5 py-0.5 rounded mr-2" style={{ background: "var(--ok-soft)", color: "var(--ok)" }}>
                  {ev.feature.toUpperCase()}
                </span>
                <span>{ev.description}</span>
              </div>
              <span className="mono text-[11px]" style={{ color: "var(--ok)" }}>
                -{formatBytes(ev.saved_bytes)} ({formatBytes(ev.fetched_bytes)} fetched)
              </span>
            </div>
          ))}
          {(!savings?.recent || savings.recent.length === 0) && (
            <div className="py-4 text-[12px]" style={{ color: "var(--text-muted)" }}>
              Use Remote ZIP X-Ray or Zero-Download Video Slicer to see real bandwidth savings here.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
