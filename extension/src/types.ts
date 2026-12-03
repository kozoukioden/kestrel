export interface MediaVariant {
  url: string;
  label: string;
  formatId?: string;
  resolution?: string;
  bitrate?: number;
  mimeType?: string;
  isHls?: boolean;
  sizeBytes?: number;
}

export interface BoundMediaInfo {
  id: string;
  postId?: string;
  posterId?: string;
  author?: string;
  title?: string;
  thumbnailUrl?: string;
  durationSec?: number;
  mediaType: "video" | "hls" | "dash" | "audio" | "image" | "ytdlp";
  attributionLayer: "graphql_shadow" | "poster_status" | "mse_64b" | "direct_src" | "stream_sniff" | "webrequest" | "platform_dom" | "page_fallback";
  pageUrl: string;
  variants: MediaVariant[];
  bestUrl: string;
  mseSig?: string;
  headers?: Record<string, string>;
}

export interface KestrelPageMessage {
  __kestrel: true;
  type: "MEDIA_REGISTRY_UPSERT" | "MSE_VIDEO_BOUND" | "PLAYLIST_DISCOVERED" | "STREAM_DISCOVERED";
  entries?: BoundMediaInfo[];
  mseBinding?: {
    vidTag: string;
    blobUrl: string;
    streamUrl: string;
    parentPlaylistUrl?: string;
    sig: string;
    mime?: string;
  };
  playlistUrl?: string;
  stream?: BoundMediaInfo;
}
