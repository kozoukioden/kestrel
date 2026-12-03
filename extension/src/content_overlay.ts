import type { BoundMediaInfo, KestrelPageMessage } from "./types";

/**
 * ISOLATED WORLD CONTENT OVERLAY
 * 4-Layer Deterministic Pinpoint Attribution + Closed Shadow-DOM Video Hover Pill + Alt+Drag Gallery Picker.
 * Clicking a video's pill ALWAYS resolves and downloads ONLY that exact <video> element — never other timeline videos!
 */
(() => {
  if ((window as unknown as Record<string, unknown>).__KESTREL_OVERLAY_LOADED__) return;
  (window as unknown as Record<string, unknown>).__KESTREL_OVERLAY_LOADED__ = true;

  const byPostId = new Map<string, BoundMediaInfo>();
  const byPosterId = new Map<string, BoundMediaInfo>();
  const byMseTag = new Map<string, { streamUrl: string; parentPlaylistUrl?: string; sig: string; mime?: string }>();
  const videoToBound = new WeakMap<HTMLVideoElement, BoundMediaInfo>();
  const discoveredVideos = new Set<HTMLVideoElement>();
  const frameStreams: BoundMediaInfo[] = [];
  const probeCache = new Map<string, BoundMediaInfo["variants"]>();
  const probeMetaCache = new Map<string, { title?: string; author?: string; probing?: boolean }>();
  const radarSentIds = new Set<string>();

  function upsertFrameStream(s: BoundMediaInfo) {
    if (!s || !s.bestUrl) return;
    const idx = frameStreams.findIndex((x) => x.bestUrl === s.bestUrl);
    if (idx >= 0) {
      const prev = frameStreams[idx];
      if ((s.variants?.length || 0) >= (prev.variants?.length || 0)) {
        frameStreams[idx] = { ...prev, ...s, headers: { ...(prev.headers || {}), ...(s.headers || {}) } };
      }
    } else {
      frameStreams.unshift(s);
      if (frameStreams.length > 20) frameStreams.pop();
    }
    emitRadarSync(frameStreams[idx >= 0 ? idx : 0]);
  }

  function pullFrameStreamsFromBackground() {
    if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
      try {
        chrome.runtime.sendMessage({ type: "KESTREL_GET_FRAME_MEDIA" }, (resp?: { items?: BoundMediaInfo[] }) => {
          if (resp?.items?.length) {
            for (const s of resp.items) upsertFrameStream(s);
            if (currentHoveredVideo) positionPill(currentHoveredVideo);
          }
        });
      } catch {
        // ignore
      }
    }
  }

  function pickBestFrameStream(video: HTMLVideoElement): BoundMediaInfo | null {
    if (!frameStreams.length) return null;
    const score = (s: BoundMediaInfo): number => {
      if (s.mediaType === "hls" && s.variants.length > 1) return 400 + s.variants.length;
      if (s.mediaType === "hls") return 300;
      if (s.mediaType === "dash") return 200;
      return 100;
    };
    const sorted = [...frameStreams].sort((a, b) => score(b) - score(a));
    const chosen = sorted[0];
    const meta = findNearbyAuthorAndTitle(video);
    const cleanTitle = (meta.title || document.title || chosen.title || "Captured Stream").trim().slice(0, 120);
    return {
      ...chosen,
      author: chosen.author || meta.author || location.hostname,
      title: cleanTitle,
      thumbnailUrl: chosen.thumbnailUrl || video.poster || undefined,
      durationSec: chosen.durationSec ?? (Number.isFinite(video.duration) && video.duration > 0 ? Math.round(video.duration) : undefined),
      pageUrl: location.href,
    };
  }

  function emitRadarSync(info: BoundMediaInfo) {
    if (radarSentIds.has(info.id)) return;
    radarSentIds.add(info.id);
    if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
      chrome.runtime.sendMessage({ type: "KESTREL_RADAR_SYNC", media: info, tabTitle: document.title });
    }
  }

  let currentHoveredVideo: HTMLVideoElement | null = null;
  let dropdownOpen = false;
  let hideTimer: number | null = null;

  function extractThumbStem(url: string): string | undefined {
    if (!url) return undefined;
    const mTw = url.match(/(?:amplify_video_thumb|ext_tw_video_thumb|tweet_video_thumb|tw_video_thumb)\/(\d+)/i);
    if (mTw) return mTw[1];
    const clean = url.split("?")[0].split("/").pop() || "";
    const stem = clean.replace(/\.[a-z0-9]{2,5}$/i, "");
    return stem.length >= 6 ? stem : undefined;
  }

  function findEnclosingPostId(video: HTMLVideoElement): string | undefined {
    // 1) Nearest tweet/post card canonical link (/status/<id> or /p/<code)
    const article = video.closest("article, [data-testid='tweet'], [data-tweet-id], shreddit-post");
    const root: Element = article || video.parentElement?.parentElement?.parentElement || document.body;
    const attrTid = root.getAttribute("data-tweet-id") || root.getAttribute("data-post-id");
    if (attrTid) return attrTid;

    const links = Array.from(root.querySelectorAll("a[href*='/status/'], a[href*='/reel/'], a[href*='/video/']"));
    for (const a of links) {
      const href = (a as HTMLAnchorElement).getAttribute("href") || "";
      const m = href.match(/\/status\/(\d{8,22})/) || href.match(/\/(?:reel|video)\/([A-Za-z0-9_-]+)/);
      if (m) return m[1];
    }
    // 2) Fallback: check current page URL if single-post view
    const mUrl = location.pathname.match(/\/status\/(\d{8,22})/);
    if (mUrl && document.querySelectorAll("video").length <= 2) return mUrl[1];
    return undefined;
  }

  function findNearbyAuthorAndTitle(video: HTMLVideoElement): { author?: string; title?: string } {
    const article = video.closest("article, [data-testid='tweet']");
    if (!article) return { title: document.title.slice(0, 80) };
    const textEl = article.querySelector("[data-testid='tweetText']");
    const userEl = article.querySelector("[data-testid='User-Name'] a[href^='/']");
    const handle = userEl?.getAttribute("href")?.replace(/^\//, "").split("/")[0];
    return {
      author: handle ? `@${handle}` : undefined,
      title: textEl?.textContent?.trim().slice(0, 90) || document.title.slice(0, 80),
    };
  }

  function resolveMediaForVideo(video: HTMLVideoElement): BoundMediaInfo | null {
    // Layer 1 & 2A: Poster thumb ID -> GraphQL Shadow Registry
    const posterStem = extractThumbStem(video.poster || "");
    if (posterStem && byPosterId.has(posterStem)) {
      const hit = byPosterId.get(posterStem)!;
      return { ...hit, attributionLayer: "poster_status" };
    }

    // Layer 2B: Enclosing <article> / status ID -> GraphQL Shadow Registry
    const postId = findEnclosingPostId(video);
    if (postId && byPostId.has(postId)) {
      const hit = byPostId.get(postId)!;
      return { ...hit, attributionLayer: "graphql_shadow" };
    }

    // Layer 6 (Priority before raw MSE chunks on dedicated streaming platforms like YouTube)
    const platformHit = resolvePlatformVideo(video);
    if (platformHit) return platformHit;

    // Layer 3: Universal MSE 64-Byte Micro-Hash Binding
    const vidTag = video.getAttribute("data-kestrel-vid");
    if (vidTag && byMseTag.has(vidTag)) {
      const mse = byMseTag.get(vidTag)!;
      const bestUrl = mse.parentPlaylistUrl || mse.streamUrl;
      const meta = findNearbyAuthorAndTitle(video);
      return {
        id: `mse_${vidTag}_${mse.sig.slice(0, 6)}`,
        postId,
        author: meta.author,
        title: meta.title || "Stream Video",
        thumbnailUrl: video.poster || undefined,
        durationSec: Number.isFinite(video.duration) && video.duration > 0 ? Math.round(video.duration) : undefined,
        mediaType: bestUrl.includes(".m3u8") ? "hls" : bestUrl.includes(".mpd") ? "dash" : "video",
        attributionLayer: "mse_64b",
        pageUrl: location.href,
        variants: [{ url: bestUrl, label: bestUrl.includes(".m3u8") ? "HLS Stream" : "MSE Segment" }],
        bestUrl,
        mseSig: mse.sig,
      };
    }

    // Layer 4: Direct non-blob src / <source>
    const directSrc =
      (video.src && !video.src.startsWith("blob:") ? video.src : "") ||
      video.querySelector("source[src]")?.getAttribute("src") ||
      "";
    if (directSrc && !directSrc.startsWith("blob:")) {
      const meta = findNearbyAuthorAndTitle(video);
      const absUrl = new URL(directSrc, location.href).href;
      return {
        id: `src_${absUrl.slice(-16)}`,
        postId,
        author: meta.author,
        title: meta.title || "Direct Video",
        thumbnailUrl: video.poster || undefined,
        durationSec: Number.isFinite(video.duration) && video.duration > 0 ? Math.round(video.duration) : undefined,
        mediaType: absUrl.includes(".m3u8") ? "hls" : "video",
        attributionLayer: "direct_src",
        pageUrl: location.href,
        variants: [{ url: absUrl, label: video.videoHeight ? `${video.videoHeight}p MP4` : "Direct Media" }],
        bestUrl: absUrl,
      };
    }

    // Fallback for X/Twitter post URL even before GraphQL cached if postId is known
    if (postId && (location.hostname.includes("x.com") || location.hostname.includes("twitter.com"))) {
      const meta = findNearbyAuthorAndTitle(video);
      const statusUrl = `https://x.com/i/status/${postId}`;
      return {
        id: `tw_status_${postId}`,
        postId,
        author: meta.author,
        title: meta.title || `X Status ${postId}`,
        thumbnailUrl: video.poster || undefined,
        mediaType: "video",
        attributionLayer: "poster_status",
        pageUrl: statusUrl,
        variants: [{ url: statusUrl, label: "Best (X Resolver)" }],
        bestUrl: statusUrl,
      };
    }

    // Layer 5.5: Captured HLS/DASH/MP4 network manifest inside this exact iframe/page (VOE, embeds, non-.com streaming)
    const sniffHit = pickBestFrameStream(video);
    if (sniffHit) return sniffHit;

    // Layer 7: Universal visible active <video> fallback (blob:/MSE sites supported via in-process yt-dlp)
    if (video.currentSrc || video.readyState >= 1) {
      const meta = findNearbyAuthorAndTitle(video);
      return {
        id: `page_${location.hostname}_${video.getAttribute("data-kestrel-vid") || "0"}`,
        author: meta.author || location.hostname,
        title: meta.title || document.title || "Stream Video",
        thumbnailUrl: video.poster || undefined,
        durationSec: Number.isFinite(video.duration) && video.duration > 0 ? Math.round(video.duration) : undefined,
        mediaType: "ytdlp",
        attributionLayer: "page_fallback",
        pageUrl: location.href,
        variants: [
          {
            url: location.href,
            label: "Best Quality (Auto)",
            resolution: video.videoHeight ? `${video.videoHeight}p` : "Best",
            formatId: "bestvideo+bestaudio/best",
          },
        ],
        bestUrl: location.href,
      };
    }

    return null;
  }

  function extractYouTubeIdFromHref(href: string): string | undefined {
    if (!href) return undefined;
    try {
      const u = new URL(href, location.origin);
      const v = u.searchParams.get("v");
      if (v && /^[A-Za-z0-9_-]{11}$/.test(v)) return v;
      const m = u.pathname.match(/\/(?:shorts|live|embed)\/([A-Za-z0-9_-]{11})/);
      if (m) return m[1];
    } catch {
      const m = href.match(/(?:[?&]v=|\/shorts\/|\/live\/|\/embed\/)([A-Za-z0-9_-]{11})/);
      if (m) return m[1];
    }
    return undefined;
  }

  function buildYtdlpPresets(canonicalUrl: string, currentHeight?: number): BoundMediaInfo["variants"] {
    const cached = probeCache.get(canonicalUrl);
    if (cached && cached.length) return cached;
    return [
      {
        url: canonicalUrl,
        label: "Best Quality (Video+Audio)",
        resolution: currentHeight && currentHeight >= 360 ? `${currentHeight}p+` : "Best",
        formatId: "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best",
      },
      {
        url: canonicalUrl,
        label: "1080p Full HD (MP4)",
        resolution: "1080p",
        formatId: "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]",
      },
      {
        url: canonicalUrl,
        label: "720p HD (MP4)",
        resolution: "720p",
        formatId: "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]",
      },
      {
        url: canonicalUrl,
        label: "480p SD",
        resolution: "480p",
        formatId: "bestvideo[height<=480]+bestaudio/best[height<=480]",
      },
    ];
  }

  function resolvePlatformVideo(video: HTMLVideoElement): BoundMediaInfo | null {
    const host = location.hostname.toLowerCase();
    const isYt = host === "youtu.be" || host.endsWith("youtube.com");

    if (isYt) {
      let ytId: string | undefined;
      let cardTitle: string | undefined;
      let cardAuthor: string | undefined;

      // 1) Enclosing YouTube feed/preview/shorts card takes priority over page URL
      const card = video.closest(
        "ytd-reel-video-renderer, ytd-video-preview, ytd-rich-item-renderer, ytd-video-renderer, ytd-grid-video-renderer, ytd-compact-video-renderer, ytd-playlist-video-renderer"
      );
      if (card) {
        const links = Array.from(card.querySelectorAll<HTMLAnchorElement>("a[href*='/watch?v='], a[href*='/shorts/']"));
        for (const a of links) {
          const found = extractYouTubeIdFromHref(a.getAttribute("href") || a.href);
          if (found) {
            ytId = found;
            break;
          }
        }
        const tEl = card.querySelector("#video-title, h2, [id='video-title-link']");
        if (tEl?.textContent) cardTitle = tEl.textContent.trim();
        const chEl = card.querySelector("ytd-channel-name a, #channel-name a");
        if (chEl?.textContent) cardAuthor = chEl.textContent.trim();
      }

      // 2) Active watch/shorts/live URL fallback
      if (!ytId) {
        ytId = extractYouTubeIdFromHref(location.href);
      }
      if (!ytId) return null;

      const canonicalUrl = location.pathname.startsWith("/shorts/")
        ? `https://www.youtube.com/shorts/${ytId}`
        : `https://www.youtube.com/watch?v=${ytId}`;

      if (!cardTitle) {
        const h1 = document.querySelector("h1.ytd-watch-metadata yt-formatted-string, #title h1 yt-formatted-string");
        const docTitle = document.title.replace(/^\(\d+\)\s*/, "").replace(/\s*-\s*YouTube$/i, "").trim();
        cardTitle = h1?.textContent?.trim() || docTitle || `YouTube_${ytId}`;
      }
      if (!cardAuthor) {
        const ch = document.querySelector("ytd-watch-metadata ytd-channel-name a, #owner #channel-name a");
        if (ch?.textContent) cardAuthor = ch.textContent.trim();
      }

      const hPx = video.videoHeight > 0 ? video.videoHeight : undefined;
      return {
        id: `yt_${ytId}`,
        postId: ytId,
        author: cardAuthor || "YouTube",
        title: cardTitle.slice(0, 120),
        thumbnailUrl: `https://i.ytimg.com/vi/${ytId}/hqdefault.jpg`,
        durationSec: Number.isFinite(video.duration) && video.duration > 0 ? Math.round(video.duration) : undefined,
        mediaType: "ytdlp",
        attributionLayer: "platform_dom",
        pageUrl: canonicalUrl,
        variants: buildYtdlpPresets(canonicalUrl, hPx),
        bestUrl: canonicalUrl,
      };
    }

    const platformDomains = [
      "tiktok.com",
      "instagram.com",
      "reddit.com",
      "twitch.tv",
      "vimeo.com",
      "dailymotion.com",
      "bilibili.com",
      "kick.com",
      "facebook.com",
      "fb.watch",
      "rumble.com",
    ];
    if (!platformDomains.some((d) => host === d || host.endsWith(`.${d}`))) {
      return null;
    }

    // Attempt per-card URL extraction on feeds before falling back to location.href
    let itemUrl = location.href;
    const card = video.closest("article, shreddit-post, [data-e2e='recommend-list-item-container'], [role='article']");
    if (card) {
      const link = card.querySelector<HTMLAnchorElement>(
        "a[href*='/video/'], a[href*='/reel/'], a[href*='/p/'], a[href*='/comments/'], a[href*='/clip/']"
      );
      if (link?.href) itemUrl = link.href;
    }
    const meta = findNearbyAuthorAndTitle(video);
    const hPx = video.videoHeight > 0 ? video.videoHeight : undefined;
    return {
      id: `plat_${host}_${itemUrl.slice(-24)}`,
      author: meta.author || host,
      title: meta.title || document.title.slice(0, 100) || "Stream Video",
      thumbnailUrl: video.poster || undefined,
      durationSec: Number.isFinite(video.duration) && video.duration > 0 ? Math.round(video.duration) : undefined,
      mediaType: "ytdlp",
      attributionLayer: "platform_dom",
      pageUrl: itemUrl,
      variants: buildYtdlpPresets(itemUrl, hPx),
      bestUrl: itemUrl,
    };
  }

  // --- Closed Shadow-DOM Floating Pill ---
  const hostEl = document.createElement("kestrel-overlay-host");
  hostEl.style.cssText =
    "position:fixed; top:0; left:0; width:0; height:0; z-index:2147483647; pointer-events:none;";
  const shadow = hostEl.attachShadow({ mode: "closed" });

  const pillContainer = document.createElement("div");
  pillContainer.innerHTML = `
    <style>
      .k-pill-wrap {
        position: fixed;
        display: none;
        flex-direction: column;
        align-items: flex-end;
        font-family: 'Plus Jakarta Sans', 'Segoe UI', system-ui, sans-serif;
        pointer-events: auto;
        user-select: none;
        z-index: 2147483647;
      }
      .k-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        height: 30px;
        padding: 0 10px;
        background: rgba(14, 15, 17, 0.94);
        border: 1px solid rgba(255, 255, 255, 0.16);
        border-radius: 6px;
        color: #ECEEF0;
        font-size: 12px;
        font-weight: 600;
        letter-spacing: -0.01em;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.45);
        cursor: pointer;
        transition: transform 90ms ease-out, border-color 120ms ease-out;
      }
      .k-pill:hover { border-color: #E85520; }
      .k-pill:active { transform: scale(0.97); }
      .k-btn-main {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: none;
        border: none;
        color: inherit;
        font: inherit;
        padding: 0;
        cursor: pointer;
      }
      .k-badge {
        font-family: 'JetBrains Mono', monospace;
        font-size: 10px;
        padding: 1px 5px;
        border-radius: 3px;
        background: rgba(232, 85, 32, 0.18);
        color: #FF7847;
      }
      .k-caret {
        background: none;
        border: none;
        border-left: 1px solid rgba(255,255,255,0.14);
        color: #8B929E;
        padding: 0 2px 0 6px;
        cursor: pointer;
        font-size: 11px;
      }
      .k-caret:hover { color: #ECEEF0; }
      .k-menu {
        margin-top: 4px;
        min-width: 210px;
        background: #15171A;
        border: 1px solid rgba(255,255,255,0.14);
        border-radius: 6px;
        padding: 4px;
        box-shadow: 0 10px 28px rgba(0,0,0,0.55);
        display: none;
      }
      .k-menu.open { display: block; }
      .k-menu-hdr {
        font-family: 'JetBrains Mono', monospace;
        font-size: 10px;
        color: #8B929E;
        padding: 4px 8px;
        border-bottom: 1px solid rgba(255,255,255,0.08);
        margin-bottom: 3px;
      }
      .k-item {
        width: 100%;
        text-align: left;
        background: none;
        border: none;
        color: #ECEEF0;
        font-size: 12px;
        padding: 6px 8px;
        border-radius: 4px;
        cursor: pointer;
        display: flex;
        justify-content: space-between;
        gap: 8px;
      }
      .k-item:hover { background: #1C1F24; color: #FF7847; }
    </style>
    <div class="k-pill-wrap" id="kWrap">
      <div class="k-pill">
        <button class="k-btn-main" id="kMainBtn" type="button" title="Download ONLY this video with Kestrel">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none">
            <path d="M4 5H20L13 12H19L10 21V12H4V5Z" fill="#E85520"/>
          </svg>
          <span id="kLabel">Download</span>
          <span class="k-badge" id="kLayer">PINPOINT</span>
        </button>
        <button class="k-caret" id="kCaret" type="button" title="Select quality / audio / slice">▾</button>
      </div>
      <div class="k-menu" id="kMenu"></div>
    </div>
  `;
  shadow.appendChild(pillContainer);

  const wrap = shadow.getElementById("kWrap") as HTMLElement;
  const mainBtn = shadow.getElementById("kMainBtn") as HTMLButtonElement;
  const labelEl = shadow.getElementById("kLabel") as HTMLElement;
  const layerEl = shadow.getElementById("kLayer") as HTMLElement;
  const caretBtn = shadow.getElementById("kCaret") as HTMLButtonElement;
  const menuEl = shadow.getElementById("kMenu") as HTMLElement;

  function mountHost() {
    if (!hostEl.isConnected && document.documentElement) {
      document.documentElement.appendChild(hostEl);
    }
  }

  function requestProbeForMedia(info: BoundMediaInfo, video: HTMLVideoElement) {
    if (info.mediaType !== "ytdlp") return;
    if (probeCache.has(info.bestUrl)) return;
    const prevMeta = probeMetaCache.get(info.bestUrl);
    if (prevMeta?.probing) return;
    if (typeof chrome === "undefined" || !chrome.runtime?.sendMessage) return;

    probeMetaCache.set(info.bestUrl, { ...prevMeta, probing: true });
    chrome.runtime.sendMessage(
      { type: "KESTREL_PROBE_MEDIA", url: info.bestUrl },
      (resp?: {
        ok?: boolean;
        probe?: {
          title?: string;
          uploader?: string;
          video_tracks?: Array<{
            format_id: string;
            ext: string;
            resolution?: string;
            filesize?: number | null;
            tbr?: number | null;
          }>;
        };
      }) => {
        if (!resp?.ok || !resp.probe) {
          probeMetaCache.set(info.bestUrl, { ...prevMeta, probing: false });
          return;
        }
        const byHeight = new Map<
          number,
          { format_id: string; ext: string; filesize?: number | null; tbr?: number | null }
        >();
        for (const t of resp.probe.video_tracks || []) {
          const hStr = (t.resolution || "").split("x").pop() || "";
          const h = parseInt(hStr, 10);
          if (!Number.isFinite(h) || h < 144) continue;
          const prev = byHeight.get(h);
          const betterExt = t.ext === "mp4" && prev?.ext !== "mp4";
          const sameExtBetterBr = (t.ext === prev?.ext) && (t.tbr || 0) > (prev?.tbr || 0);
          if (!prev || betterExt || sameExtBetterBr) {
            byHeight.set(h, t);
          }
        }
        const heights = Array.from(byHeight.keys()).sort((a, b) => b - a).slice(0, 6);
        if (heights.length) {
          const probedVariants: BoundMediaInfo["variants"] = heights.map((h, idx) => {
            const t = byHeight.get(h)!;
            const mb = t.filesize && t.filesize > 0 ? ` · ${Math.round(t.filesize / 1048576)} MB` : "";
            const prefix = idx === 0 ? `Best (${h}p)` : `${h}p ${t.ext.toUpperCase()}`;
            return {
              url: info.bestUrl,
              label: `${prefix}${mb}`,
              resolution: `${h}p`,
              formatId: t.format_id,
              sizeBytes: t.filesize ?? undefined,
            };
          });
          probeCache.set(info.bestUrl, probedVariants);
        }
        probeMetaCache.set(info.bestUrl, {
          title: resp.probe.title,
          author: resp.probe.uploader,
          probing: false,
        });
        if (currentHoveredVideo === video) {
          positionPill(video);
          if (dropdownOpen) renderDropdownMenu(video);
        }
      }
    );
  }

  function applyCachedMeta(info: BoundMediaInfo): BoundMediaInfo {
    const meta = probeMetaCache.get(info.bestUrl);
    if (!meta || (!meta.title && !meta.author)) return info;
    return {
      ...info,
      title: meta.title || info.title,
      author: meta.author || info.author,
    };
  }

  function triggerDownloadForVideo(
    video: HTMLVideoElement,
    chosenUrl?: string,
    postConvert?: string,
    formatId?: string
  ) {
    const rawInfo = resolveMediaForVideo(video) || videoToBound.get(video);
    if (!rawInfo) return;
    const info = applyCachedMeta(rawInfo);
    const finalUrl = chosenUrl || info.bestUrl;
    const matchedVar = chosenUrl ? info.variants.find((v) => v.url === chosenUrl) : info.variants[0];
    const finalFormatId = formatId ?? matchedVar?.formatId ?? null;
    const payload = {
      type: "KESTREL_DOWNLOAD_PINPOINT",
      media: { ...info, bestUrl: finalUrl },
      formatId: finalFormatId,
      postConvert: postConvert || null,
      pageUrl: location.href,
      tabTitle: document.title,
    };
    if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
      labelEl.textContent = "Queueing...";
      chrome.runtime.sendMessage(payload, (resp?: { ok?: boolean; error?: string }) => {
        if (resp?.ok) {
          labelEl.textContent = "Queued ✓";
        } else {
          labelEl.textContent = resp ? "Core Offline" : "Queued";
        }
        window.setTimeout(() => {
          if (currentHoveredVideo === video) positionPill(video);
        }, 1200);
      });
    } else {
      labelEl.textContent = "Queued";
      window.setTimeout(() => {
        if (currentHoveredVideo === video) positionPill(video);
      }, 1100);
    }
    // Exposed for automated verification & DOM tests
    window.dispatchEvent(new CustomEvent("kestrel:pinpoint-dispatched", { detail: payload }));
  }

  function positionPill(video: HTMLVideoElement) {
    mountHost();
    const rect = video.getBoundingClientRect();
    if (rect.width < 90 || rect.height < 60 || rect.bottom < 0 || rect.top > window.innerHeight) {
      wrap.style.display = "none";
      return;
    }
    const rawInfo = resolveMediaForVideo(video);
    const info = rawInfo ? applyCachedMeta(rawInfo) : null;
    if (info) {
      videoToBound.set(video, info);
      emitRadarSync(info);
      requestProbeForMedia(info, video);
    }
    if (!frameStreams.length) {
      pullFrameStreamsFromBackground();
    }

    const bestLabel = info?.variants[0]?.resolution || info?.variants[0]?.label || "Video";
    labelEl.textContent = `↓ ${bestLabel}`;
    layerEl.textContent =
      info?.attributionLayer === "mse_64b"
        ? "MSE-64B"
        : info?.attributionLayer === "graphql_shadow"
        ? "GRAPHQL"
        : info?.attributionLayer === "poster_status"
        ? "DOM-LOCK"
        : info?.attributionLayer === "stream_sniff"
        ? info.mediaType === "hls"
          ? "HLS-SNIFF"
          : info.mediaType === "dash"
          ? "DASH-SNIFF"
          : "NET-SNIFF"
        : info?.attributionLayer === "webrequest"
        ? "NET-SNIFF"
        : info?.attributionLayer === "platform_dom"
        ? "YT-DLP"
        : info?.attributionLayer === "page_fallback"
        ? "STUDIO"
        : "DIRECT";

    wrap.style.display = "flex";
    wrap.style.top = `${Math.max(8, rect.top + 10)}px`;
    wrap.style.right = `${Math.max(8, window.innerWidth - rect.right + 10)}px`;
    wrap.dataset.targetVid = video.getAttribute("data-kestrel-vid") || "";
  }

  function renderDropdownMenu(video: HTMLVideoElement) {
    const rawInfo = resolveMediaForVideo(video) || videoToBound.get(video);
    const info = rawInfo ? applyCachedMeta(rawInfo) : null;
    menuEl.innerHTML = "";
    const hdr = document.createElement("div");
    hdr.className = "k-menu-hdr";
    const layerTag = info?.attributionLayer === "platform_dom" ? "YT-DLP" : info?.attributionLayer.toUpperCase();
    const titleOrAuthor = (info?.title || info?.author || "Video").slice(0, 32);
    hdr.textContent = info ? `${titleOrAuthor} · ${layerTag}` : "Waiting for active video...";
    menuEl.appendChild(hdr);

    if (info) {
      requestProbeForMedia(info, video);
      for (const v of info.variants.slice(0, 6)) {
        const btn = document.createElement("button");
        btn.className = "k-item";
        const spanLbl = document.createElement("span");
        spanLbl.textContent = v.label;
        const spanTag = document.createElement("span");
        spanTag.style.cssText = "opacity:.6;font-family:monospace";
        spanTag.textContent = v.isHls ? "HLS" : info.mediaType === "ytdlp" ? "MP4+" : "MP4";
        btn.appendChild(spanLbl);
        btn.appendChild(spanTag);
        btn.onclick = (ev) => {
          ev.stopPropagation();
          dropdownOpen = false;
          menuEl.classList.remove("open");
          triggerDownloadForVideo(video, v.url, undefined, v.formatId);
        };
        menuEl.appendChild(btn);
      }
      const mp3Btn = document.createElement("button");
      mp3Btn.className = "k-item";
      mp3Btn.innerHTML = `<span>Audio Only (MP3 320k)</span><span style="color:#E85520;font-family:monospace">STUDIO</span>`;
      mp3Btn.onclick = (ev) => {
        ev.stopPropagation();
        dropdownOpen = false;
        menuEl.classList.remove("open");
        triggerDownloadForVideo(video, info.bestUrl, "mp3");
      };
      menuEl.appendChild(mp3Btn);
    }
  }

  mainBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    e.preventDefault();
    if (!currentHoveredVideo) return;
    const info = resolveMediaForVideo(currentHoveredVideo) || videoToBound.get(currentHoveredVideo);
    triggerDownloadForVideo(currentHoveredVideo, undefined, undefined, info?.variants[0]?.formatId);
  });

  caretBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    e.preventDefault();
    if (!currentHoveredVideo) return;
    dropdownOpen = !dropdownOpen;
    if (dropdownOpen) {
      renderDropdownMenu(currentHoveredVideo);
      menuEl.classList.add("open");
    } else {
      menuEl.classList.remove("open");
    }
  });

  wrap.addEventListener("mouseenter", () => {
    if (hideTimer) {
      window.clearTimeout(hideTimer);
      hideTimer = null;
    }
  });
  wrap.addEventListener("mouseleave", () => {
    if (!dropdownOpen) {
      hideTimer = window.setTimeout(() => {
        wrap.style.display = "none";
      }, 220);
    }
  });

  const observedRoots = new WeakSet<Node>();
  let mo: MutationObserver | null = null;

  function querySelectorAllDeep<T extends Element>(root: Document | ShadowRoot | Element, selector: string): T[] {
    const out: T[] = Array.from(root.querySelectorAll<T>(selector));
    const all = root.querySelectorAll("*");
    for (let i = 0; i < all.length; i++) {
      const el = all[i];
      if (el === hostEl) continue;
      if (el.shadowRoot) {
        if (mo && !observedRoots.has(el.shadowRoot)) {
          observedRoots.add(el.shadowRoot);
          mo.observe(el.shadowRoot, { childList: true, subtree: true });
        }
        out.push(...querySelectorAllDeep<T>(el.shadowRoot, selector));
      }
    }
    return out;
  }

  function syncVideoScan() {
    for (const v of querySelectorAllDeep<HTMLVideoElement>(document, "video")) {
      if (!discoveredVideos.has(v)) {
        discoveredVideos.add(v);
        v.addEventListener("mouseenter", () => {
          if (hideTimer) window.clearTimeout(hideTimer);
          currentHoveredVideo = v;
          positionPill(v);
        });
        v.addEventListener("mouseleave", () => {
          if (dropdownOpen) return;
          hideTimer = window.setTimeout(() => {
            if (!wrap.matches(":hover")) wrap.style.display = "none";
          }, 260);
        });
        // Re-bind when virtualized DOM recycles a <video> element
        v.addEventListener("loadedmetadata", () => {
          const info = resolveMediaForVideo(v);
          if (info) {
            videoToBound.set(v, info);
            emitRadarSync(info);
            if (currentHoveredVideo === v) positionPill(v);
          }
        });
      }
      const resolved = resolveMediaForVideo(v);
      if (resolved) {
        videoToBound.set(v, resolved);
        emitRadarSync(resolved);
      }
    }
  }

  // Handle YouTube / SPA soft navigations cleanly
  const onSpaNavigate = () => {
    currentHoveredVideo = null;
    dropdownOpen = false;
    frameStreams.length = 0;
    menuEl.classList.remove("open");
    wrap.style.display = "none";
    window.setTimeout(() => {
      pullFrameStreamsFromBackground();
      syncVideoScan();
    }, 250);
  };
  window.addEventListener("yt-navigate-finish", onSpaNavigate);
  window.addEventListener("popstate", onSpaNavigate);

  // Listen to MAIN-world messages
  window.addEventListener("message", (ev) => {
    if (ev.source !== window || !ev.data || (ev.data as KestrelPageMessage).__kestrel !== true) return;
    const msg = ev.data as KestrelPageMessage;
    if (msg.type === "MEDIA_REGISTRY_UPSERT" && msg.entries) {
      for (const e of msg.entries) {
        if (e.postId) byPostId.set(e.postId, e);
        if (e.posterId) byPosterId.set(e.posterId, e);
        if (typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
          chrome.runtime.sendMessage({ type: "KESTREL_RADAR_SYNC", media: e, tabTitle: document.title });
        }
      }
      if (currentHoveredVideo) positionPill(currentHoveredVideo);
    } else if (msg.type === "MSE_VIDEO_BOUND" && msg.mseBinding) {
      byMseTag.set(msg.mseBinding.vidTag, msg.mseBinding);
      if (currentHoveredVideo) positionPill(currentHoveredVideo);
    } else if (msg.type === "STREAM_DISCOVERED" && msg.stream) {
      upsertFrameStream(msg.stream);
      if (currentHoveredVideo) positionPill(currentHoveredVideo);
    }
  });
  if (typeof chrome !== "undefined" && chrome.runtime?.onMessage) {
    chrome.runtime.onMessage.addListener((msg) => {
      if (msg?.type === "KESTREL_FRAME_STREAM_CAPTURED" && msg.stream) {
        upsertFrameStream(msg.stream as BoundMediaInfo);
        if (currentHoveredVideo) positionPill(currentHoveredVideo);
      }
    });
    pullFrameStreamsFromBackground();
  }
  window.postMessage({ __kestrel: true, type: "OVERLAY_READY" }, "*");

  // Also check pointer position on mousemove over video containers (Twitter/IG often place transparent div click-shields over <video>)
  document.addEventListener(
    "mousemove",
    (ev) => {
      const target = (typeof ev.composedPath === "function" ? ev.composedPath()[0] : ev.target) as Element | null;
      if (!target) return;
      let v: HTMLVideoElement | null = target.tagName === "VIDEO" ? (target as HTMLVideoElement) : null;
      if (!v) {
        // Check if cursor coordinates fall inside any visible <video> rect (supports transparent overlays & shadow DOMs)
        for (const vid of discoveredVideos) {
          const r = vid.getBoundingClientRect();
          if (r.width >= 90 && r.height >= 60 && ev.clientX >= r.left && ev.clientX <= r.right && ev.clientY >= r.top && ev.clientY <= r.bottom) {
            v = vid;
            break;
          }
        }
      }
      if (v) {
        if (hideTimer) {
          window.clearTimeout(hideTimer);
          hideTimer = null;
        }
        if (currentHoveredVideo !== v) {
          dropdownOpen = false;
          menuEl.classList.remove("open");
        }
        currentHoveredVideo = v;
        positionPill(v);
      }
    },
    { passive: true }
  );

  // Alt + Drag Visual Gallery Selector
  let dragBox: HTMLDivElement | null = null;
  let dragOrigin: { x: number; y: number } | null = null;
  window.addEventListener("mousedown", (ev) => {
    if (!ev.altKey || ev.button !== 0) return;
    ev.preventDefault();
    dragOrigin = { x: ev.clientX, y: ev.clientY };
    dragBox = document.createElement("div");
    dragBox.style.cssText =
      "position:fixed; border:2px solid #E85520; background:rgba(232,85,32,0.12); z-index:2147483646; pointer-events:none;";
    document.documentElement.appendChild(dragBox);
  });
  window.addEventListener("mousemove", (ev) => {
    if (!dragBox || !dragOrigin) return;
    const x = Math.min(dragOrigin.x, ev.clientX);
    const y = Math.min(dragOrigin.y, ev.clientY);
    const w = Math.abs(ev.clientX - dragOrigin.x);
    const h = Math.abs(ev.clientY - dragOrigin.y);
    dragBox.style.left = `${x}px`;
    dragBox.style.top = `${y}px`;
    dragBox.style.width = `${w}px`;
    dragBox.style.height = `${h}px`;
  });
  window.addEventListener("mouseup", (ev) => {
    if (!dragBox || !dragOrigin) return;
    const selRect = dragBox.getBoundingClientRect();
    dragBox.remove();
    dragBox = null;
    dragOrigin = null;
    if (selRect.width < 20 || selRect.height < 20) return;
    const urls: string[] = [];
    for (const img of querySelectorAllDeep<HTMLImageElement>(document, "img")) {
      const r = img.getBoundingClientRect();
      const overlaps = !(r.right < selRect.left || r.left > selRect.right || r.bottom < selRect.top || r.top > selRect.bottom);
      if (overlaps && img.src && !img.src.startsWith("data:")) {
        // Pick largest srcset URL if present
        let best = img.src;
        if (img.srcset) {
          const candidates = img.srcset
            .split(",")
            .map((p) => p.trim().split(/\s+/))
            .filter((p) => p[0]);
          if (candidates.length) best = new URL(candidates[candidates.length - 1][0], location.href).href;
        }
        urls.push(best);
      }
    }
    if (urls.length && typeof chrome !== "undefined" && chrome.runtime?.sendMessage) {
      chrome.runtime.sendMessage({ type: "KESTREL_BATCH_GALLERY", urls: Array.from(new Set(urls)), pageUrl: location.href });
    }
  });

  window.addEventListener(
    "scroll",
    () => {
      if (currentHoveredVideo && wrap.style.display === "flex") positionPill(currentHoveredVideo);
    },
    { passive: true }
  );

  // Observe DOM mutations (including newly attached open ShadowRoots) for SPA infinite scroll
  mo = new MutationObserver(() => syncVideoScan());
  if (document.documentElement) {
    mo.observe(document.documentElement, { childList: true, subtree: true });
  } else {
    window.addEventListener("DOMContentLoaded", () => {
      mo?.observe(document.documentElement, { childList: true, subtree: true });
      syncVideoScan();
    });
  }
  syncVideoScan();

  // Expose deterministic query hook for automated verification
  (window as unknown as Record<string, unknown>).__KESTREL_OVERLAY_API__ = {
    resolveMediaForVideo,
    getHoveredPillState: () => ({
      visible: wrap.style.display === "flex",
      label: labelEl.textContent,
      layer: layerEl.textContent,
      targetVid: wrap.dataset.targetVid,
    }),
    clickPillForVideo: (video: HTMLVideoElement) => {
      currentHoveredVideo = video;
      positionPill(video);
      triggerDownloadForVideo(video);
    },
    scanVideosNow: () => syncVideoScan(),
  };
})();
