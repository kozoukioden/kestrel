import type {
  DashboardSnapshot,
  DownloadRecord,
  MediaProbeResponse,
  RadarItem,
  RemoteZipInspectResponse,
} from "../types";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    let msg = text;
    try {
      const parsed = JSON.parse(text);
      msg = parsed.detail || text;
    } catch {
      // keep raw
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getState: () => req<DashboardSnapshot>("/api/state"),
  createDownload: (payload: Record<string, unknown>) =>
    req<DownloadRecord>("/api/downloads", { method: "POST", body: JSON.stringify(payload) }),
  pauseDownload: (id: string) => req<DownloadRecord>(`/api/downloads/${id}/pause`, { method: "POST" }),
  resumeDownload: (id: string, bypassQuarantine = false) =>
    req<DownloadRecord>(`/api/downloads/${id}/resume?bypass_quarantine=${bypassQuarantine}`, { method: "POST" }),
  refreshUrl: (id: string, new_url?: string) =>
    req<DownloadRecord>(`/api/downloads/${id}/refresh-url`, {
      method: "POST",
      body: JSON.stringify(new_url ? { new_url } : {}),
    }),
  stopDvr: (id: string) => req<DownloadRecord>(`/api/downloads/${id}/stop-dvr`, { method: "POST" }),
  deleteDownload: (id: string, deleteFile = false) =>
    req<{ status: string }>(`/api/downloads/${id}?delete_file=${deleteFile}`, { method: "DELETE" }),
  clearCompletedDownloads: (deleteFiles = false) =>
    req<{ status: string; count: number; ids: string[] }>(`/api/downloads/completed?delete_files=${deleteFiles}`, {
      method: "DELETE",
    }),
  checkVirusTotal: (id: string) => req<DownloadRecord>(`/api/downloads/${id}/virustotal`, { method: "POST" }),
  convertMedia: (id: string, mode: string) =>
    req<DownloadRecord>(`/api/downloads/${id}/convert?mode=${encodeURIComponent(mode)}`, { method: "POST" }),
  openFolder: (id: string) => req<{ status: string }>(`/api/downloads/${id}/open-folder`, { method: "POST" }),

  probeMedia: (url: string) => req<MediaProbeResponse>("/api/media/probe", { method: "POST", body: JSON.stringify({ url }) }),
  inspectRemoteZip: (url: string) => req<RemoteZipInspectResponse>("/api/xray/zip/inspect", { method: "POST", body: JSON.stringify({ url }) }),
  extractRemoteZip: (url: string, selected_paths: string[]) =>
    req<{ extracted_files: string[]; bytes_fetched: number; bytes_saved: number; savings_percent: number }>("/api/xray/zip/extract", {
      method: "POST",
      body: JSON.stringify({ url, selected_paths }),
    }),

  inspectSlicer: (url: string) =>
    req<{ kind: string; duration_sec: number; segment_count?: number; total_bytes?: number }>("/api/slicer/inspect", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  cutVideoSlice: (payload: { url: string; start_sec: number; end_sec: number; filename?: string; accurate_reencode?: boolean }) =>
    req<DownloadRecord>("/api/slicer/cut", { method: "POST", body: JSON.stringify(payload) }),

  grabberProbe: (raw_input: string, probe_online = true) =>
    req<{ items: Record<string, unknown>[] }>("/api/grabber/probe", { method: "POST", body: JSON.stringify({ raw_input, probe_online }) }),

  addTorrent: (magnet_or_path: string, sequential = true, selected_files?: number[]) =>
    req<Record<string, unknown>>("/api/torrents", { method: "POST", body: JSON.stringify({ magnet_or_path, sequential, selected_files }) }),
  stopTorrent: (info_hash: string) => req(`/api/torrents/${info_hash}/stop`, { method: "POST" }),
  resumeTorrent: (info_hash: string) => req<{ status: string }>(`/api/torrents/${info_hash}/resume`, { method: "POST" }),

  listRadar: () => req<{ items: RadarItem[] }>("/api/radar/items"),
  clearRadar: () => req("/api/radar/items", { method: "DELETE" }),

  getRules: () =>
    req<{
      rules: { id: string; name: string; domain_pattern: string; ext_pattern: string; target_subdir: string; filename_template: string; enabled: number; priority: number }[];
      passwords: { id: string; password: string; label: string }[];
      domain_profiles: { domain: string; preferred_tier: string; max_connections: number; updated_at: number }[];
      plugins: { name: string; priority: number; domains: string[]; file: string; error: string | null }[];
    }>("/api/rules"),
  saveRule: (rule: Record<string, unknown>) => req("/api/rules", { method: "POST", body: JSON.stringify(rule) }),
  deleteRule: (id: string) => req(`/api/rules/${id}`, { method: "DELETE" }),
  addPassword: (password: string, label: string) => req("/api/passwords", { method: "POST", body: JSON.stringify({ password, label }) }),
  deletePassword: (id: string) => req(`/api/passwords/${id}`, { method: "DELETE" }),
  reloadPlugins: () => req("/api/plugins/reload", { method: "POST" }),

  getTelemetry: () =>
    req<{
      samples: { ts: number; speed_bps: number; active_count: number; tier: string }[];
      savings: DashboardSnapshot["savings"];
      tunnel: DashboardSnapshot["tunnel"];
    }>("/api/telemetry"),

  updateSettings: (payload: Record<string, unknown>) =>
    req<Record<string, string>>("/api/settings", { method: "POST", body: JSON.stringify(payload) }),

  getMobileQr: (rotate = false) =>
    req<{ url: string; token: string; lan_ip: string; svg: string }>(`/api/mobile/qr?rotate=${rotate}`),
};
