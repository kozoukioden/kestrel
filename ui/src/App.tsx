import { useCallback, useEffect, useMemo, useState } from "react";
import { Trash2 } from "lucide-react";
import type { DashboardSnapshot, DownloadRecord } from "./types";
import { api } from "./lib/api";
import { TitleBar } from "./components/TitleBar";
import { NavRail, type NavTab } from "./components/NavRail";
import { TransferRow } from "./components/TransferRow";
import { InspectorDrawer } from "./components/InspectorDrawer";
import { CommandPalette } from "./components/CommandPalette";
import { IntakeModal } from "./components/IntakeModal";
import { LinkGrabberView } from "./components/LinkGrabberView";
import { MediaRadarView } from "./components/MediaRadarView";
import { TorrentView } from "./components/TorrentView";
import { XRaySlicerView } from "./components/XRaySlicerView";
import { RulesPluginsView } from "./components/RulesPluginsView";
import { TelemetryView } from "./components/TelemetryView";
import { LanQrModal } from "./components/LanQrModal";

export function App() {
  const [snapshot, setSnapshot] = useState<DashboardSnapshot | null>(null);
  const [activeTab, setActiveTab] = useState<NavTab>("transfers");
  const [filter, setFilter] = useState<"all" | "active" | "completed" | "quarantined">("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showVideoPreview, setShowVideoPreview] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    try {
      return localStorage.getItem("kestrel_theme") === "light" ? "light" : "dark";
    } catch {
      return "dark";
    }
  });

  const [cmdOpen, setCmdOpen] = useState(false);
  const [intakeOpen, setIntakeOpen] = useState(false);
  const [intakeUrl, setIntakeUrl] = useState("");
  const [qrOpen, setQrOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 4200);
  }, []);

  const refreshState = useCallback(async () => {
    try {
      const s = await api.getState();
      setSnapshot(s);
    } catch {
      // ignore initial connect race
    }
  }, []);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("kestrel_theme", theme);
    } catch {
      // ignore storage failure
    }
  }, [theme]);

  useEffect(() => {
    refreshState();
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    let ws: WebSocket | null = null;
    let alive = true;

    function connect() {
      if (!alive) return;
      ws = new WebSocket(`${proto}//${location.host}/ws/ui`);
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "INIT" || msg.type === "HEARTBEAT") {
            setSnapshot(msg.snapshot);
          } else if (msg.type === "DOWNLOAD_UPDATE" || msg.type === "DOWNLOAD_CREATED") {
            const dl: DownloadRecord = msg.download;
            setSnapshot((prev) => {
              if (!prev) return prev;
              const idx = prev.downloads.findIndex((d) => d.id === dl.id);
              const nextList = idx >= 0 ? prev.downloads.map((d) => (d.id === dl.id ? dl : d)) : [dl, ...prev.downloads];
              return { ...prev, downloads: nextList };
            });
          } else if (msg.type === "DOWNLOAD_DELETED") {
            setSnapshot((prev) => (prev ? { ...prev, downloads: prev.downloads.filter((d) => d.id !== msg.id) } : prev));
            setSelectedId((cur) => (cur === msg.id ? null : cur));
          } else if (msg.type === "DOWNLOADS_BULK_DELETED" && Array.isArray(msg.ids)) {
            const idSet = new Set<string>(msg.ids);
            setSnapshot((prev) => (prev ? { ...prev, downloads: prev.downloads.filter((d) => !idSet.has(d.id)) } : prev));
            setSelectedId((cur) => (cur && idSet.has(cur) ? null : cur));
          } else if (msg.type === "DUPLICATE_AVOIDED") {
            notify(`Duplicate avoided: ${msg.download.filename} already on disk`);
            refreshState();
          } else if (msg.type === "TUNNEL_UPDATE" && msg.tunnel) {
            setSnapshot((prev) => (prev ? { ...prev, tunnel: msg.tunnel } : prev));
          } else if (msg.type === "RADAR_UPDATE") {
            setSnapshot((prev) => (prev ? { ...prev, radar_count: prev.radar_count + 1 } : prev));
          }
        } catch {
          // ignore
        }
      };
      ws.onclose = () => {
        if (alive) window.setTimeout(connect, 2000);
      };
    }

    connect();
    return () => {
      alive = false;
      ws?.close();
    };
  }, [notify, refreshState]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const downloads = snapshot?.downloads ?? [];
  const completedCount = useMemo(
    () => downloads.filter((d) => d.status === "completed").length,
    [downloads]
  );
  const filteredDownloads = useMemo(() => {
    if (filter === "active") return downloads.filter((d) => ["downloading", "probing", "queued", "paused", "merging"].includes(d.status));
    if (filter === "completed") return downloads.filter((d) => d.status === "completed");
    if (filter === "quarantined") return downloads.filter((d) => d.status === "quarantined" || d.status === "error");
    return downloads;
  }, [downloads, filter]);

  const handleClearCompleted = useCallback(async () => {
    if (completedCount === 0) {
      notify("No completed transfers to clear");
      return;
    }
    try {
      const res = await api.clearCompletedDownloads(false);
      notify(`Cleared ${res.count} completed transfer${res.count === 1 ? "" : "s"}`);
      await refreshState();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to clear completed transfers");
    }
  }, [completedCount, notify, refreshState]);

  const selectedRecord = useMemo(
    () => downloads.find((d) => d.id === selectedId) ?? null,
    [downloads, selectedId]
  );

  async function handleQuickDownload(rawInput: string) {
    if (rawInput.toLowerCase().startsWith("magnet:")) {
      await api.addTorrent(rawInput, true);
      setActiveTab("torrents");
      notify("Magnet swarm added");
      return;
    }
    const rec = await api.createDownload({ url: rawInput });
    setSelectedId(rec.id);
    setActiveTab("transfers");
    notify(`Started ${rec.filename}`);
  }

  return (
    <div className="h-screen w-screen overflow-hidden flex" style={{ background: "var(--bg-canvas)", color: "var(--text-primary)" }}>
      <NavRail activeTab={activeTab} onSelectTab={setActiveTab} snapshot={snapshot} />

      <div className="flex-1 min-w-0 flex flex-col overflow-hidden">
        <TitleBar
          snapshot={snapshot}
          theme={theme}
          onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
          onOpenCommand={() => setCmdOpen(true)}
          onOpenNew={() => {
            setIntakeUrl("");
            setIntakeOpen(true);
          }}
          onOpenQr={() => setQrOpen(true)}
        />

        <div className="flex-1 min-h-0 flex overflow-hidden">
          <main className="flex-1 min-w-0 overflow-y-auto">
            {activeTab === "transfers" && (
              <div className="flex flex-col">
                <div
                  className="px-4 h-10 flex items-center justify-between border-b sticky top-0 z-10"
                  style={{ background: "var(--bg-canvas)", borderColor: "var(--border-hairline)" }}
                >
                  <div className="flex items-center gap-1">
                    {(["all", "active", "completed", "quarantined"] as const).map((f) => (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setFilter(f)}
                        className="k-btn h-7 px-2.5 text-[11.5px] capitalize"
                        style={{
                          background: filter === f ? "var(--bg-panel)" : "transparent",
                          color: filter === f ? "var(--accent)" : "var(--text-secondary)",
                          border: filter === f ? "1px solid var(--border-hairline)" : "1px solid transparent",
                        }}
                      >
                        {f}
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-2.5">
                    {completedCount > 0 && (
                      <button
                        type="button"
                        onClick={handleClearCompleted}
                        title="Remove completed transfers from list (downloaded files remain on disk)"
                        className="k-btn h-7 px-2.5 text-[11px] flex items-center gap-1.5 hover:border-[var(--accent)] hover:text-[var(--accent)] transition-colors"
                        style={{
                          background: "var(--bg-panel)",
                          color: "var(--text-secondary)",
                          border: "1px solid var(--border-hairline)",
                        }}
                      >
                        <Trash2 className="w-3 h-3" />
                        Clear Completed ({completedCount})
                      </button>
                    )}
                    <span className="mono text-[10.5px]" style={{ color: "var(--text-muted)" }}>
                      ZERO-MERGE WORK-STEALING QUEUE ({filteredDownloads.length})
                    </span>
                  </div>
                </div>

                {filteredDownloads.length === 0 ? (
                  <div className="py-20 px-6 text-center flex flex-col items-center gap-3">
                    <div className="text-[15px] font-semibold">No transfers in this view</div>
                    <p className="text-[12.5px] max-w-[440px]" style={{ color: "var(--text-secondary)" }}>
                      Hover any video on X/Twitter, Instagram, or streaming sites using the Kestrel extension, or press{" "}
                      <kbd className="mono px-1.5 py-0.5 rounded" style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)" }}>
                        Ctrl+K
                      </kbd>{" "}
                      to paste a URL, Magnet, or Copy-as-cURL.
                    </p>
                  </div>
                ) : (
                  <div>
                    {filteredDownloads.map((rec) => (
                      <TransferRow
                        key={rec.id}
                        record={rec}
                        selected={rec.id === selectedId}
                        onSelect={() => {
                          setSelectedId(rec.id);
                          setShowVideoPreview(false);
                        }}
                        onPause={() => api.pauseDownload(rec.id)}
                        onResume={(bypass) => api.resumeDownload(rec.id, Boolean(bypass))}
                        onDelete={() => api.deleteDownload(rec.id, false)}
                        onOpenFolder={() => api.openFolder(rec.id)}
                        onPreview={() => {
                          setSelectedId(rec.id);
                          setShowVideoPreview(true);
                        }}
                      />
                    ))}
                  </div>
                )}
              </div>
            )}

            {activeTab === "grabber" && <LinkGrabberView onQueued={() => setActiveTab("transfers")} onNotify={notify} />}
            {activeTab === "radar" && <MediaRadarView onQueued={() => setActiveTab("transfers")} onNotify={notify} />}
            {activeTab === "torrents" && <TorrentView torrents={snapshot?.torrents ?? []} onRefresh={refreshState} onNotify={notify} />}
            {activeTab === "xray" && <XRaySlicerView initialUrl={intakeUrl} onNotify={notify} onRefresh={refreshState} />}
            {activeTab === "telemetry" && <TelemetryView savings={snapshot?.savings ?? null} tunnel={snapshot?.tunnel ?? null} />}
            {activeTab === "rules" && (
              <RulesPluginsView settings={snapshot?.settings ?? {}} onNotify={notify} onSettingsUpdated={refreshState} />
            )}
          </main>

          {activeTab === "transfers" && selectedRecord && (
            <InspectorDrawer
              record={selectedRecord}
              onClose={() => setSelectedId(null)}
              showVideoPreview={showVideoPreview}
              onToggleVideoPreview={() => setShowVideoPreview((v) => !v)}
              onNotify={notify}
            />
          )}
        </div>
      </div>

      <CommandPalette
        open={cmdOpen}
        onClose={() => setCmdOpen(false)}
        onQuickDownload={handleQuickDownload}
        onOpenSlicerWithUrl={(u) => {
          setIntakeUrl(u);
          setActiveTab("xray");
        }}
        onPauseAll={async () => {
          for (const d of downloads.filter((x) => x.status === "downloading")) await api.pauseDownload(d.id);
          notify("Paused all active transfers");
        }}
        onResumeAll={async () => {
          for (const d of downloads.filter((x) => x.status === "paused")) await api.resumeDownload(d.id);
          notify("Resumed paused transfers");
        }}
        onClearCompleted={handleClearCompleted}
        onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
        onOpenQr={() => setQrOpen(true)}
      />

      <IntakeModal
        open={intakeOpen}
        initialUrl={intakeUrl}
        onClose={() => setIntakeOpen(false)}
        onCreated={refreshState}
        onNotify={notify}
      />

      <LanQrModal open={qrOpen} onClose={() => setQrOpen(false)} />

      {toast && (
        <div
          className="fixed bottom-4 right-4 z-50 px-3.5 py-2 rounded-[6px] text-[12px] font-medium shadow-xl"
          style={{ background: "var(--bg-panel)", border: "1px solid var(--accent)", color: "var(--text-primary)" }}
        >
          {toast}
        </div>
      )}
    </div>
  );
}
export default App;
