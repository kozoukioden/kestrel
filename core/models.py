"""Typed domain models for Kestrel API, WebSocket telemetry, and engine state."""

from __future__ import annotations

from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class DownloadStatus(str, Enum):
    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    MERGING = "merging"
    VERIFYING = "verifying"
    EXTRACTING = "extracting"
    QUARANTINED = "quarantined"
    COMPLETED = "completed"
    ERROR = "error"
    CANCELLED = "cancelled"


class TunnelTier(str, Enum):
    DIRECT = "DIRECT"
    SYSTEM_VPN = "SYSTEM_VPN"
    PROXY_PASSTHROUGH = "PROXY_PASSTHROUGH"
    BROWSER_VPN_RELAY = "BROWSER_VPN_RELAY"


class SegmentState(BaseModel):
    index: int
    start: int
    end: int
    downloaded: int = 0
    state: str = "pending"  # pending | active | stealing | done | error
    worker_id: int | None = None
    speed_bps: float = 0.0


class WorkerTelemetry(BaseModel):
    worker_id: int
    segment_index: int
    start: int
    end: int
    cursor: int
    speed_bps: float = 0.0
    state: str = "active"
    steal_count: int = 0
    protocol: str = "HTTP/2"


class SecurityReport(BaseModel):
    magic_verified: bool = False
    detected_type: str = "unknown"
    expected_type: str = "unknown"
    is_suspicious: bool = False
    reason: str = ""
    sha256: str | None = None
    md5: str | None = None
    crc32: str | None = None
    expected_sha256: str | None = None
    checksum_match: bool | None = None
    vt_status: str | None = None
    vt_positives: int | None = None
    vt_total: int | None = None


class DownloadCreateRequest(BaseModel):
    url: str
    filename: str | None = None
    save_dir: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    cookies: str | None = None
    referer: str | None = None
    expected_sha256: str | None = None
    mirrors: list[str] = Field(default_factory=list)
    max_connections: int = Field(default=12, ge=1, le=32)
    speed_limit_bps: int = Field(default=0, ge=0)
    stream_priority: bool = True
    preferred_tier: TunnelTier | None = None
    page_url: str | None = None
    source_kind: str = "direct"  # direct | video_pinpoint | hls | dash | live_dvr | torrent | ytdlp | curl
    thumbnail_url: str | None = None
    media_title: str | None = None
    format_id: str | None = None
    audio_format_ids: list[str] = Field(default_factory=list)
    subtitle_langs: list[str] = Field(default_factory=list)
    sponsorblock: bool = False
    auto_extract: bool = True
    slice_start: float | None = None
    slice_end: float | None = None
    post_convert: str | None = None  # mp4 | mkv | mp3 | flac | opus | gif | podcast
    force_duplicate: bool = False
    bypass_quarantine: bool = False


class DownloadRecord(BaseModel):
    id: str
    url: str
    final_url: str
    filename: str
    save_dir: str
    file_path: str
    status: DownloadStatus
    total_bytes: int = 0
    downloaded_bytes: int = 0
    speed_bps: float = 0.0
    eta_seconds: float | None = None
    progress: float = 0.0
    tunnel_tier: TunnelTier = TunnelTier.DIRECT
    http_protocol: str = "HTTP/2"
    remote_ip: str = ""
    accept_ranges: bool = True
    connections: int = 1
    source_kind: str = "direct"
    category: str = "General"
    mime_type: str = "application/octet-stream"
    thumbnail_url: str | None = None
    page_url: str | None = None
    error_message: str | None = None
    stream_ready: bool = False
    segments: list[SegmentState] = Field(default_factory=list)
    workers: list[WorkerTelemetry] = Field(default_factory=list)
    security: SecurityReport = Field(default_factory=SecurityReport)
    headers: dict[str, str] = Field(default_factory=dict)
    created_at: float
    updated_at: float
    completed_at: float | None = None


class ZipEntryNode(BaseModel):
    path: str
    name: str
    is_dir: bool
    compressed_size: int
    uncompressed_size: int
    compression_method: int
    crc32: str
    local_header_offset: int


class RemoteZipInspectResponse(BaseModel):
    url: str
    archive_size: int
    total_uncompressed: int
    entry_count: int
    bytes_fetched_for_index: int
    entries: list[ZipEntryNode]


class RemoteZipExtractRequest(BaseModel):
    url: str
    selected_paths: list[str]
    save_dir: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    preferred_tier: TunnelTier | None = None


class VideoSliceRequest(BaseModel):
    url: str
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.0)
    filename: str | None = None
    save_dir: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    accurate_reencode: bool = False
    preferred_tier: TunnelTier | None = None


class MediaTrack(BaseModel):
    format_id: str
    ext: str
    resolution: str | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    language: str | None = None
    filesize: int | None = None
    tbr: float | None = None
    url: str | None = None
    is_audio: bool = False
    is_video: bool = False


class MediaProbeResponse(BaseModel):
    url: str
    title: str
    uploader: str | None = None
    duration: float | None = None
    thumbnail: str | None = None
    extractor: str = "generic"
    is_live: bool = False
    chapters: list[dict[str, Any]] = Field(default_factory=list)
    subtitles: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    video_tracks: list[MediaTrack] = Field(default_factory=list)
    audio_tracks: list[MediaTrack] = Field(default_factory=list)
    sponsorblock_segments: list[dict[str, Any]] = Field(default_factory=list)


class ProxySyncPayload(BaseModel):
    mode: str = "direct"  # direct | auto_detect | system | pac_script | fixed_servers | vpn_extension
    pac_data: str | None = None
    pac_url: str | None = None
    single_proxy: str | None = None
    http_proxy: str | None = None
    https_proxy: str | None = None
    ftp_proxy: str | None = None
    fallback_proxy: str | None = None
    bypass_list: list[str] = Field(default_factory=list)
    extension_names: list[str] = Field(default_factory=list)
    vpn_extension_detected: bool = False


class RadarItem(BaseModel):
    id: str
    tab_id: int
    tab_title: str
    page_url: str
    media_url: str
    media_type: str = "video"  # video | audio | hls | dash | image
    attribution_layer: str = "dom_anchor"  # graphql_shadow | poster_status | mse_64b | webrequest
    title: str = ""
    author: str = ""
    duration_sec: float | None = None
    resolution: str | None = None
    size_bytes: int | None = None
    thumbnail_url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    cookies: str | None = None
    variants: list[dict[str, Any]] = Field(default_factory=list)
    captured_at: float


class RoutingRule(BaseModel):
    id: str = ""
    name: str
    domain_pattern: str = "*"
    ext_pattern: str = "*"
    target_subdir: str
    filename_template: str = "{filename}"
    enabled: bool = True
    priority: int = 100


class LinkGrabRequest(BaseModel):
    raw_input: str
    probe_online: bool = True


class CurlParseRequest(BaseModel):
    curl_text: str


class TorrentAddRequest(BaseModel):
    magnet_or_path: str
    save_dir: str | None = None
    selected_files: list[int] | None = None
    sequential: bool = True


class SettingsPayload(BaseModel):
    default_save_dir: str | None = None
    max_concurrent_downloads: int | None = Field(default=None, ge=1, le=16)
    default_connections: int | None = Field(default=None, ge=1, le=32)
    global_speed_limit_bps: int | None = Field(default=None, ge=0)
    focus_throttle_enabled: bool | None = None
    focus_throttle_bps: int | None = Field(default=None, ge=0)
    auto_extract_archives: bool | None = None
    delete_archive_after_extract: bool | None = None
    virustotal_api_key: str | None = None
    lan_deck_enabled: bool | None = None
    theme: str | None = None
