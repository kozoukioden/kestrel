export type DownloadStatus =
  | "queued"
  | "probing"
  | "downloading"
  | "paused"
  | "merging"
  | "verifying"
  | "extracting"
  | "quarantined"
  | "completed"
  | "error"
  | "cancelled";

export type TunnelTier = "DIRECT" | "SYSTEM_VPN" | "PROXY_PASSTHROUGH" | "BROWSER_VPN_RELAY";

export interface SegmentState {
  index: number;
  start: number;
  end: number;
  downloaded: number;
  state: "pending" | "active" | "stealing" | "done" | "error";
  worker_id: number | null;
  speed_bps: number;
}

export interface WorkerTelemetry {
  worker_id: number;
  segment_index: number;
  start: number;
  end: number;
  cursor: number;
  speed_bps: number;
  state: string;
  steal_count: number;
  protocol: string;
}

export interface SecurityReport {
  magic_verified: boolean;
  detected_type: string;
  expected_type: string;
  is_suspicious: boolean;
  reason: string;
  sha256: string | null;
  md5: string | null;
  crc32: string | null;
  expected_sha256: string | null;
  checksum_match: boolean | null;
  vt_status: string | null;
  vt_positives: number | null;
  vt_total: number | null;
}

export interface DownloadRecord {
  id: string;
  url: string;
  final_url: string;
  filename: string;
  save_dir: string;
  file_path: string;
  status: DownloadStatus;
  total_bytes: number;
  downloaded_bytes: number;
  speed_bps: number;
  eta_seconds: number | null;
  progress: number;
  tunnel_tier: TunnelTier;
  http_protocol: string;
  remote_ip: string;
  accept_ranges: boolean;
  connections: number;
  source_kind: string;
  category: string;
  mime_type: string;
  thumbnail_url: string | null;
  page_url: string | null;
  error_message: string | null;
  stream_ready: boolean;
  segments: SegmentState[];
  workers: WorkerTelemetry[];
  security: SecurityReport;
  headers: Record<string, string>;
  created_at: number;
  updated_at: number;
  completed_at: number | null;
}

export interface TunnelSummary {
  active_default_tier: TunnelTier;
  system_vpn_iface: string | null;
  browser_proxy_mode: string;
  vpn_extension_detected: boolean;
  extension_names: string[];
  relay_connected: boolean;
  relay_total_bytes: number;
}

export interface TorrentInfo {
  info_hash: string;
  name: string;
  status: string;
  error: string | null;
  total_bytes: number;
  downloaded_bytes: number;
  peers_count: number;
  sequential: boolean;
  files: { index: number; path: string; length: number; selected: boolean }[];
  completed_pieces: number;
  total_pieces: number;
}

export interface SavingsSummary {
  total_saved_bytes: number;
  by_feature: Record<string, { saved_bytes: number; fetched_bytes: number; count: number }>;
  recent: { id: string; feature: string; description: string; full_bytes: number; fetched_bytes: number; saved_bytes: number; created_at: number }[];
}

export interface DashboardSnapshot {
  downloads: DownloadRecord[];
  total_speed_bps: number;
  active_count: number;
  tunnel: TunnelSummary;
  focus: { active: boolean; reason: string };
  global_speed_limit_bps: number;
  disk_free_bytes: number;
  torrents: TorrentInfo[];
  radar_count: number;
  savings: SavingsSummary;
  settings: Record<string, string>;
}

export interface RadarItem {
  id: string;
  tab_id: number;
  tab_title: string;
  page_url: string;
  media_url: string;
  media_type: string;
  attribution_layer: string;
  title: string;
  author: string;
  duration_sec: number | null;
  resolution: string | null;
  thumbnail_url: string | null;
  variants: { url: string; label: string; resolution?: string; isHls?: boolean }[];
  captured_at: number;
}

export interface ZipEntryNode {
  path: string;
  name: string;
  is_dir: boolean;
  compressed_size: number;
  uncompressed_size: number;
  compression_method: number;
  crc32: string;
  local_header_offset: number;
}

export interface RemoteZipInspectResponse {
  url: string;
  archive_size: number;
  total_uncompressed: number;
  entry_count: number;
  bytes_fetched_for_index: number;
  entries: ZipEntryNode[];
}

export interface MediaTrack {
  format_id: string;
  ext: string;
  resolution: string | null;
  fps: number | null;
  vcodec: string | null;
  acodec: string | null;
  language: string | null;
  filesize: number | null;
  tbr: number | null;
  url: string | null;
  is_audio: boolean;
  is_video: boolean;
}

export interface MediaProbeResponse {
  url: string;
  title: string;
  uploader: string | null;
  duration: number | null;
  thumbnail: string | null;
  extractor: string;
  is_live: boolean;
  chapters: { title: string; start_time: number; end_time: number }[];
  subtitles: Record<string, unknown[]>;
  video_tracks: MediaTrack[];
  audio_tracks: MediaTrack[];
  sponsorblock_segments: { category: string; start: number; end: number }[];
}
