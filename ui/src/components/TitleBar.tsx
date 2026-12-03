import { Command, Layers, Plus, QrCode, Sun, Moon, Zap } from "lucide-react";
import type { DashboardSnapshot } from "../types";
import { formatSpeed } from "../lib/format";

interface Props {
  snapshot: DashboardSnapshot | null;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  onOpenCommand: () => void;
  onOpenNew: () => void;
  onOpenQr: () => void;
}

export function TitleBar({ snapshot, theme, onToggleTheme, onOpenCommand, onOpenNew, onOpenQr }: Props) {
  const totalSpeed = snapshot?.total_speed_bps ?? 0;
  const activeCount = snapshot?.active_count ?? 0;
  const focusActive = snapshot?.focus?.active ?? false;
  const focusReason = snapshot?.focus?.reason ?? "";

  return (
    <header
      className="h-12 px-4 flex items-center justify-between gap-4 shrink-0 border-b"
      style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}
    >
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenCommand}
          className="k-btn h-8 px-3 justify-between min-w-[260px] text-left"
          style={{
            background: "var(--bg-well)",
            border: "1px solid var(--border-hairline)",
            color: "var(--text-secondary)",
          }}
        >
          <span className="flex items-center gap-2 text-[12px] font-normal">
            <Command className="w-3.5 h-3.5" />
            Paste URL, Magnet, or Copy as cURL...
          </span>
          <kbd
            className="mono text-[10px] px-1.5 py-0.5 rounded"
            style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-muted)" }}
          >
            Ctrl K
          </kbd>
        </button>

        {focusActive && (
          <span
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-[11px] mono"
            style={{ background: "var(--warn-soft)", color: "var(--warn)", border: "1px solid rgba(229,160,13,0.3)" }}
            title={focusReason}
          >
            <Zap className="w-3 h-3" /> FOCUS ECO CAP
          </span>
        )}
      </div>

      <div className="flex items-center gap-3">
        <div
          className="hidden sm:flex items-center gap-3 px-3 py-1 rounded-[5px] mono text-[12px]"
          style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)" }}
        >
          <span className="text-[10px] uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
            THROUGHPUT
          </span>
          <span className="font-semibold" style={{ color: activeCount > 0 ? "var(--accent)" : "var(--text-primary)" }}>
            {formatSpeed(totalSpeed)}
          </span>
          <span style={{ color: "var(--border-strong)" }}>|</span>
          <span style={{ color: "var(--text-secondary)" }}>{activeCount} ACTIVE</span>
        </div>

        <button
          type="button"
          onClick={() =>
            (window as unknown as { chrome?: { webview?: { postMessage: (m: string) => void } } }).chrome?.webview?.postMessage(
              "TOGGLE_DROP_PILL"
            )
          }
          title="Toggle Floating Drop Pill (Desktop Shell)"
          className="k-btn h-8 px-2.5"
          style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
        >
          <Layers className="w-3.5 h-3.5" />
          <span className="hidden lg:inline">Drop Pill</span>
        </button>

        <button
          type="button"
          onClick={onOpenQr}
          title="LAN QR Mobile Deck"
          className="k-btn h-8 px-2.5"
          style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
        >
          <QrCode className="w-3.5 h-3.5" />
          <span className="hidden md:inline">LAN QR</span>
        </button>

        <button
          type="button"
          onClick={onToggleTheme}
          title={theme === "dark" ? "Switch to Studio Paper (Light)" : "Switch to Obsidian Carbon (Dark)"}
          className="k-btn w-8 h-8"
          style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
        >
          {theme === "dark" ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
        </button>

        <button
          type="button"
          onClick={onOpenNew}
          className="k-btn h-8 px-3"
          style={{ background: "var(--accent)", color: "#FFFFFF" }}
        >
          <Plus className="w-3.5 h-3.5" />
          <span>New Transfer</span>
        </button>
      </div>
    </header>
  );
}
