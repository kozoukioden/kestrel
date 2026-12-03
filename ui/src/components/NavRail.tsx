import {
  Activity,
  ArrowDownToLine,
  FileArchive,
  Link2,
  Magnet,
  Radar,
  ShieldCheck,
  Sliders,
  Wifi,
} from "lucide-react";
import type { DashboardSnapshot } from "../types";
import { formatBytes } from "../lib/format";
import { KestrelLogo } from "./KestrelLogo";

export type NavTab = "transfers" | "grabber" | "radar" | "torrents" | "xray" | "telemetry" | "rules";

interface Props {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  snapshot: DashboardSnapshot | null;
}

export function NavRail({ activeTab, onSelectTab, snapshot }: Props) {
  const dlCount = snapshot?.downloads?.length ?? 0;
  const radarCount = snapshot?.radar_count ?? 0;
  const torrentCount = snapshot?.torrents?.length ?? 0;
  const tunnel = snapshot?.tunnel;
  const relayOn = tunnel?.relay_connected ?? false;
  const tier = tunnel?.active_default_tier ?? "DIRECT";
  const savedTotal = snapshot?.savings?.total_saved_bytes ?? 0;

  const navItems: { id: NavTab; label: string; icon: typeof ArrowDownToLine; badge?: number }[] = [
    { id: "transfers", label: "Transfers", icon: ArrowDownToLine, badge: dlCount || undefined },
    { id: "grabber", label: "LinkGrabber", icon: Link2 },
    { id: "radar", label: "Media Radar", icon: Radar, badge: radarCount || undefined },
    { id: "torrents", label: "Torrents", icon: Magnet, badge: torrentCount || undefined },
    { id: "xray", label: "X-Ray & Slicer", icon: FileArchive },
    { id: "telemetry", label: "Telemetry", icon: Activity },
    { id: "rules", label: "Rules & SDK", icon: Sliders },
  ];

  return (
    <aside
      className="w-[224px] shrink-0 flex flex-col justify-between border-r select-none"
      style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}
    >
      <div>
        <div className="h-12 px-4 flex items-center gap-2.5 border-b" style={{ borderColor: "var(--border-hairline)" }}>
          <KestrelLogo size={22} />
          <div>
            <div className="font-bold tracking-tight text-[14px]" style={{ color: "var(--text-primary)" }}>
              KESTREL
            </div>
            <div className="mono text-[9px] tracking-widest uppercase" style={{ color: "var(--text-muted)" }}>
              ENGINE v1.0
            </div>
          </div>
        </div>

        <nav className="p-2 flex flex-col gap-0.5">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectTab(item.id)}
                className="k-btn w-full justify-between px-3 py-2 text-left"
                style={{
                  background: active ? "var(--bg-hover)" : "transparent",
                  color: active ? "var(--text-primary)" : "var(--text-secondary)",
                  boxShadow: active ? "inset 2px 0 0 var(--accent)" : "none",
                }}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="w-4 h-4" style={{ color: active ? "var(--accent)" : "var(--text-secondary)" }} />
                  <span className="font-medium text-[12.5px]">{item.label}</span>
                </span>
                {item.badge !== undefined && (
                  <span
                    className="mono text-[10px] px-1.5 py-0.5 rounded"
                    style={{
                      background: active ? "var(--accent-soft)" : "var(--bg-well)",
                      color: active ? "var(--accent)" : "var(--text-muted)",
                    }}
                  >
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      <div className="p-3 border-t flex flex-col gap-2.5 text-[11px]" style={{ borderColor: "var(--border-hairline)" }}>
        <div className="p-2.5 rounded-[6px]" style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)" }}>
          <div className="flex items-center justify-between mb-1.5">
            <span className="mono text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              ADAPTIVE TUNNEL
            </span>
            <span
              className="w-2 h-2 rounded-full"
              style={{ background: relayOn || tunnel?.system_vpn_iface ? "var(--ok)" : "var(--text-muted)" }}
            />
          </div>
          <div className="mono text-[11px] font-semibold flex items-center gap-1.5" style={{ color: "var(--text-primary)" }}>
            <ShieldCheck className="w-3.5 h-3.5" style={{ color: relayOn ? "var(--ok)" : "var(--accent)" }} />
            {tier}
          </div>
          <div className="mt-1 text-[10px] truncate" style={{ color: "var(--text-secondary)" }}>
            {tunnel?.system_vpn_iface
              ? `OS VPN: ${tunnel.system_vpn_iface}`
              : relayOn
              ? "MV3 Binary VPN Relay Online"
              : "Relay waiting for Chrome MV3"}
          </div>
        </div>

        <div className="flex items-center justify-between px-1 mono text-[10px]" style={{ color: "var(--text-secondary)" }}>
          <span className="flex items-center gap-1">
            <Wifi className="w-3 h-3" style={{ color: "var(--ok)" }} /> SAVED
          </span>
          <span style={{ color: "var(--ok)" }}>{formatBytes(savedTotal)}</span>
        </div>

        <div className="flex items-center justify-between px-1 mono text-[10px]" style={{ color: "var(--text-muted)" }}>
          <span>DISK FREE</span>
          <span>{formatBytes(snapshot?.disk_free_bytes)}</span>
        </div>
      </div>
    </aside>
  );
}
