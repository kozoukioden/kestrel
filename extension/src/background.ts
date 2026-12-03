import type { BoundMediaInfo } from "./types";

const API_BASE = "http://127.0.0.1:17920";
const VPN_EXT_HINTS = ["vpn", "proxy", "urban", "browsec", "proton", "nord", "windscribe", "veepn", "hola", "zenmate", "tunnelbear", "adguard vpn"];

const tabMediaMap = new Map<number, BoundMediaInfo[]>();
const frameMediaMap = new Map<string, BoundMediaInfo[]>();
const recentRequestHeaders = new Map<string, { headers: Record<string, string>; ts: number }>();
const CAPTURE_HEADER_ALLOWLIST = new Set([
  "cookie",
  "referer",
  "origin",
  "user-agent",
  "authorization",
  "accept",
  "accept-language",
]);

function pruneRequestHeaders() {
  const now = Date.now();
  if (recentRequestHeaders.size <= 350) return;
  for (const [k, v] of recentRequestHeaders.entries()) {
    if (now - v.ts > 180_000) recentRequestHeaders.delete(k);
  }
  while (recentRequestHeaders.size > 400) {
    const firstKey = recentRequestHeaders.keys().next().value;
    if (!firstKey) break;
    recentRequestHeaders.delete(firstKey);
  }
}

function getCapturedHeaders(url?: string): Record<string, string> {
  if (!url) return {};
  const rec = recentRequestHeaders.get(url);
  if (!rec) return {};
  if (Date.now() - rec.ts > 180_000) {
    recentRequestHeaders.delete(url);
    return {};
  }
  return { ...rec.headers };
}

function clearTabMedia(tabId: number) {
  tabMediaMap.delete(tabId);
  const prefix = `${tabId}:`;
  for (const key of Array.from(frameMediaMap.keys())) {
    if (key.startsWith(prefix)) frameMediaMap.delete(key);
  }
}

let prefsCache = {
  interceptDownloads: true,
  forceBrowserRelay: false,
};

async function loadPrefs() {
  try {
    const res = await chrome.storage.local.get(["interceptDownloads", "forceBrowserRelay"]);
    if (typeof res.interceptDownloads === "boolean") prefsCache.interceptDownloads = res.interceptDownloads;
    if (typeof res.forceBrowserRelay === "boolean") prefsCache.forceBrowserRelay = res.forceBrowserRelay;
  } catch {
    // ignore
  }
}
const prefsReady = loadPrefs();

chrome.tabs.onRemoved.addListener((tabId) => {
  clearTabMedia(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.url) {
    clearTabMedia(tabId);
  }
});

const onBeforeSendHandler = (details: {
  tabId: number;
  url: string;
  requestHeaders?: chrome.webRequest.HttpHeader[];
}) => {
  if (details.tabId < 0 || !details.requestHeaders) return;
  const captured: Record<string, string> = {};
  for (const h of details.requestHeaders) {
    if (!h.name || !h.value) continue;
    const low = h.name.toLowerCase();
    if (CAPTURE_HEADER_ALLOWLIST.has(low)) {
      captured[h.name] = h.value;
    }
  }
  if (Object.keys(captured).length > 0) {
    recentRequestHeaders.set(details.url, { headers: captured, ts: Date.now() });
    pruneRequestHeaders();
  }
};
try {
  chrome.webRequest.onBeforeSendHeaders.addListener(
    onBeforeSendHandler,
    { urls: ["<all_urls>"] },
    ["requestHeaders", "extraHeaders"]
  );
} catch {
  chrome.webRequest.onBeforeSendHeaders.addListener(
    onBeforeSendHandler,
    { urls: ["<all_urls>"] },
    ["requestHeaders"]
  );
}

chrome.downloads.onCreated.addListener((item) => {
  const dlUrl = item.finalUrl || item.url;
  if (!dlUrl || !/^https?:\/\//i.test(dlUrl)) return;
  if (dlUrl.startsWith("http://127.0.0.1:17920") || dlUrl.startsWith("http://localhost:17920")) return;
  if (item.byExtensionId === chrome.runtime.id) return;

  (async () => {
    try {
      await prefsReady;
      if (!prefsCache.interceptDownloads) return;
      const h = await fetch(`${API_BASE}/api/health`, { signal: AbortSignal.timeout(1200) });
      if (!h.ok) return; // Core offline -> let Chrome handle download normally
      chrome.downloads.cancel(item.id, () => {
        chrome.downloads.erase({ id: item.id });
      });
      await ensureOffscreenRelay();
      const capturedHdrs = { ...getCapturedHeaders(item.url), ...getCapturedHeaders(dlUrl) };
      let referer =
        item.referrer ||
        Object.entries(capturedHdrs).find(([k]) => k.toLowerCase() === "referer")?.[1] ||
        "";
      if (!referer) {
        try {
          const [activeTab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
          if (activeTab?.url && /^https?:\/\//i.test(activeTab.url)) referer = activeTab.url;
        } catch {
          // ignore
        }
      }
      if (referer && !Object.keys(capturedHdrs).some((k) => k.toLowerCase() === "referer")) {
        capturedHdrs["Referer"] = referer;
      }
      if (typeof navigator !== "undefined" && navigator.userAgent && !Object.keys(capturedHdrs).some((k) => k.toLowerCase() === "user-agent")) {
        capturedHdrs["User-Agent"] = navigator.userAgent;
      }
      const cookieHeader = await getScopedCookieHeader(dlUrl, undefined, item.url);
      await sendDownloadToCore({
        url: dlUrl,
        filename: item.filename ? item.filename.split(/[\\/]/).pop() : undefined,
        cookies: cookieHeader,
        referer: referer || undefined,
        page_url: referer || undefined,
        headers: capturedHdrs,
        preferred_tier: prefsCache.forceBrowserRelay ? "BROWSER_VPN_RELAY" : null,
        source_kind: "direct",
      });
    } catch {
      // Core unreachable -> leave browser download intact
    }
  })();
});

async function ensureOffscreenRelay() {
  if (!chrome.offscreen) return;
  try {
    const existing = await chrome.offscreen.hasDocument();
    if (!existing) {
      await chrome.offscreen.createDocument({
        url: "offscreen.html",
        reasons: ["BLOBS" as chrome.offscreen.Reason],
        justification: "Maintain low-latency binary WebSocket tunnel to Kestrel desktop engine through browser VPN",
      });
    }
  } catch {
    // ignore if unsupported
  }
}

async function syncProxyAndVpnState() {
  try {
    const proxyConf = await new Promise<chrome.types.ChromeSettingGetResultDetails>((resolve) => {
      chrome.proxy.settings.get({}, (details) => resolve(details));
    });
    const exts = await chrome.management.getAll();
    const enabledNames = exts.filter((e) => e.enabled && e.id !== chrome.runtime.id).map((e) => e.name);
    const vpnDetected =
      enabledNames.some((name) => VPN_EXT_HINTS.some((h) => name.toLowerCase().includes(h))) ||
      proxyConf.levelOfControl === "controlled_by_other_extensions";

    const val = (proxyConf.value || {}) as chrome.proxy.ProxyConfig;
    let mode = val.mode || "direct";
    if (vpnDetected && mode === "direct" && proxyConf.levelOfControl === "controlled_by_other_extensions") {
      mode = "vpn_extension";
    }

    const fmtProxy = (s?: chrome.proxy.ProxyServer) => (s ? `${s.scheme || "http"}://${s.host}:${s.port || 80}` : undefined);
    const rules = val.rules;

    await fetch(`${API_BASE}/api/extension/proxy-sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        pac_data: val.pacScript?.data || null,
        pac_url: val.pacScript?.url || null,
        single_proxy: fmtProxy(rules?.singleProxy),
        http_proxy: fmtProxy(rules?.proxyForHttp),
        https_proxy: fmtProxy(rules?.proxyForHttps),
        ftp_proxy: fmtProxy(rules?.proxyForFtp),
        fallback_proxy: fmtProxy(rules?.fallbackProxy),
        bypass_list: rules?.bypassList || [],
        extension_names: enabledNames,
        vpn_extension_detected: vpnDetected,
      }),
    });
  } catch {
    // Core may not be running yet
  }
}

async function getScopedCookieHeader(url: string, storeId?: string, altUrl?: string): Promise<string> {
  const cookiePairs = new Map<string, string>();
  const addCookieList = (list: chrome.cookies.Cookie[]) => {
    for (const c of list) {
      if (c.name && c.value !== undefined) cookiePairs.set(c.name, c.value);
    }
  };
  for (const target of [altUrl, url].filter((u): u is string => Boolean(u && /^https?:\/\//i.test(u)))) {
    try {
      const q: chrome.cookies.GetAllDetails = { url: target };
      if (storeId) q.storeId = storeId;
      addCookieList(await chrome.cookies.getAll(q));
    } catch {
      // ignore
    }
    try {
      const pq = { url: target, partitionKey: {} } as unknown as chrome.cookies.GetAllDetails;
      addCookieList(await chrome.cookies.getAll(pq));
    } catch {
      // partitioned cookies optional
    }
    const cap = getCapturedHeaders(target);
    for (const [k, v] of Object.entries(cap)) {
      if (k.toLowerCase() === "cookie") {
        for (const part of v.split(";")) {
          const idx = part.indexOf("=");
          if (idx > 0) {
            const cname = part.slice(0, idx).trim();
            const cval = part.slice(idx + 1).trim();
            if (cname && !cookiePairs.has(cname)) cookiePairs.set(cname, cval);
          }
        }
      }
    }
  }
  return Array.from(cookiePairs.entries())
    .map(([k, v]) => `${k}=${v}`)
    .join("; ");
}

async function sendDownloadToCore(payload: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  try {
    const r = await fetch(`${API_BASE}/api/downloads`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (r.ok) return { ok: true };
    const txt = await r.text().catch(() => "");
    return { ok: false, error: txt || `HTTP ${r.status}` };
  } catch {
    // Fallback to Native Messaging host to wake/launch Kestrel desktop engine
  }
  try {
    const res = await chrome.runtime.sendNativeMessage("com.kestrel.downloader", { type: "CREATE_DOWNLOAD", payload });
    if (res && typeof res === "object" && "ok" in res) {
      return { ok: Boolean((res as { ok?: boolean }).ok), error: String((res as { error?: string }).error || "") };
    }
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String(e || "Kestrel Core offline") };
  }
}

chrome.runtime.onInstalled.addListener(() => {
  ensureOffscreenRelay();
  syncProxyAndVpnState();
  chrome.contextMenus.create({
    id: "kestrel-download-link",
    title: "Download with Kestrel",
    contexts: ["link", "video", "audio", "image"],
  });
});

chrome.runtime.onStartup.addListener(() => {
  ensureOffscreenRelay();
  syncProxyAndVpnState();
});

chrome.proxy.settings.onChange.addListener(() => {
  syncProxyAndVpnState();
});

chrome.contextMenus.onClicked.addListener(async (info) => {
  const url = info.linkUrl || info.srcUrl;
  if (!url) return;
  const cookieHeader = await getScopedCookieHeader(url);
  await sendDownloadToCore({
    url,
    cookies: cookieHeader,
    referer: info.pageUrl,
    page_url: info.pageUrl,
    source_kind: "direct",
  });
});

// Fallback webRequest sniffer scoped strictly per tabId and frameId
chrome.webRequest.onResponseStarted.addListener(
  (details) => {
    if (details.tabId < 0) return;
    const lowUrl = details.url.toLowerCase();
    const noQuery = lowUrl.split("?")[0];
    if (lowUrl.includes("googlevideo.com") || lowUrl.includes("/videoplayback")) return;
    if (/\.(ts|m4s|key|vtt|srt)(\b|$)/i.test(noQuery)) return;

    const ctype = (details.responseHeaders?.find((h) => h.name.toLowerCase() === "content-type")?.value || "").toLowerCase();
    const clenRaw = details.responseHeaders?.find((h) => h.name.toLowerCase() === "content-length")?.value || "";
    const clen = parseInt(clenRaw, 10) || 0;
    const isPlaylist =
      ctype.includes("mpegurl") ||
      ctype.includes("dash+xml") ||
      /\.(m3u8|mpd)(\?|$)/i.test(details.url);
    const isVideoAudio =
      ctype.includes("video/mp4") ||
      ctype.includes("video/webm") ||
      ctype.includes("video/quicktime") ||
      ctype.includes("audio/mpeg") ||
      ctype.startsWith("video/") ||
      /\.(mp4|mkv|webm)(\?|$)/i.test(details.url);
    if (!isPlaylist && !isVideoAudio) return;
    if (!isPlaylist && clen > 0 && clen < 65536) return;

    const mediaType: BoundMediaInfo["mediaType"] =
      ctype.includes("mpegurl") || noQuery.endsWith(".m3u8")
        ? "hls"
        : ctype.includes("dash+xml") || noQuery.endsWith(".mpd")
        ? "dash"
        : "video";
    const capturedHdrs = getCapturedHeaders(details.url);
    const entry: BoundMediaInfo = {
      id: `wr_${details.requestId}`,
      mediaType,
      attributionLayer: "webrequest",
      pageUrl: details.initiator || (details as unknown as { documentUrl?: string }).documentUrl || details.url,
      title: details.url.split("?")[0].split("/").pop() || "Captured Stream",
      variants: [
        {
          url: details.url,
          label: mediaType === "hls" ? "HLS Master (Net)" : mediaType === "dash" ? "DASH (Net)" : "Direct Stream (Net)",
          isHls: mediaType === "hls",
        },
      ],
      bestUrl: details.url,
      headers: capturedHdrs,
    };

    const list = tabMediaMap.get(details.tabId) || [];
    if (!list.some((x) => x.bestUrl === details.url)) {
      list.push(entry);
      tabMediaMap.set(details.tabId, list.slice(-30));
    }

    const frameKey = `${details.tabId}:${details.frameId ?? 0}`;
    const frameList = frameMediaMap.get(frameKey) || [];
    if (!frameList.some((x) => x.bestUrl === details.url)) {
      frameList.unshift(entry);
      frameMediaMap.set(frameKey, frameList.slice(0, 20));
    }

    try {
      chrome.tabs
        .sendMessage(details.tabId, { type: "KESTREL_FRAME_STREAM_CAPTURED", stream: entry }, { frameId: details.frameId ?? 0 })
        .catch(() => {});
    } catch {
      // ignore if tab frame closed
    }
  },
  { urls: ["<all_urls>"] },
  ["responseHeaders"]
);

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const tabId = sender.tab?.id ?? -1;
  const frameId = sender.frameId ?? 0;

  if (msg.type === "KESTREL_GET_FRAME_MEDIA") {
    const items = tabId >= 0 ? frameMediaMap.get(`${tabId}:${frameId}`) || [] : [];
    sendResponse({ items });
    return false;
  }

  if (msg.type === "KESTREL_DOWNLOAD_PINPOINT") {
    (async () => {
      await prefsReady;
      const media = msg.media as BoundMediaInfo;
      const cookieHeader = await getScopedCookieHeader(media.bestUrl, undefined, msg.pageUrl || media.pageUrl);
      const ext = media.mediaType === "audio" ? "m4a" : media.mediaType === "image" ? "jpg" : "mp4";
      const safeTitle = (media.title || "").replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").trim().slice(0, 80);
      const cleanName =
        media.mediaType === "ytdlp" && safeTitle
          ? `${safeTitle}.${ext}`
          : `${(media.author || "media").replace(/^@/, "")}_${media.postId || media.id}.${ext}`;
      const pageRef = msg.pageUrl || media.pageUrl;
      const mergedHeaders: Record<string, string> = {
        ...getCapturedHeaders(media.bestUrl),
        ...(media.headers || {}),
      };
      if (pageRef && !Object.keys(mergedHeaders).some((k) => k.toLowerCase() === "referer")) {
        mergedHeaders["Referer"] = pageRef;
      }
      if (pageRef && /^https?:\/\//i.test(pageRef) && !Object.keys(mergedHeaders).some((k) => k.toLowerCase() === "origin")) {
        try {
          mergedHeaders["Origin"] = new URL(pageRef).origin;
        } catch {
          // ignore
        }
      }
      if (typeof navigator !== "undefined" && navigator.userAgent && !Object.keys(mergedHeaders).some((k) => k.toLowerCase() === "user-agent")) {
        mergedHeaders["User-Agent"] = navigator.userAgent;
      }
      const res = await sendDownloadToCore({
        url: media.bestUrl,
        filename: cleanName,
        cookies: cookieHeader,
        referer: pageRef,
        page_url: pageRef,
        headers: mergedHeaders,
        thumbnail_url: media.thumbnailUrl,
        media_title: media.title,
        preferred_tier: prefsCache.forceBrowserRelay ? "BROWSER_VPN_RELAY" : null,
        source_kind:
          media.mediaType === "hls"
            ? "hls"
            : media.mediaType === "dash"
            ? "dash"
            : media.mediaType === "ytdlp"
            ? "ytdlp"
            : "video_pinpoint",
        format_id: msg.formatId || null,
        post_convert: msg.postConvert || null,
      });
      await ensureOffscreenRelay();
      await syncProxyAndVpnState();
      sendResponse({ ok: res.ok, error: res.error });
    })();
    return true;
  }

  if (msg.type === "KESTREL_PROBE_MEDIA") {
    (async () => {
      try {
        const r = await fetch(`${API_BASE}/api/media/probe`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: String(msg.url || "") }),
          signal: AbortSignal.timeout(18000),
        });
        if (!r.ok) {
          sendResponse({ ok: false });
          return;
        }
        const probe = await r.json();
        sendResponse({ ok: true, probe });
      } catch {
        sendResponse({ ok: false });
      }
    })();
    return true;
  }

  if (msg.type === "KESTREL_RADAR_SYNC") {
    const media = msg.media as BoundMediaInfo;
    if (tabId >= 0) {
      const existing = tabMediaMap.get(tabId) || [];
      const idx = existing.findIndex((m) => m.id === media.id || (m.postId && m.postId === media.postId));
      if (idx >= 0) existing[idx] = media;
      else existing.unshift(media);
      tabMediaMap.set(tabId, existing.slice(0, 40));
    }
    fetch(`${API_BASE}/api/radar/items`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: media.id,
        tab_id: tabId,
        tab_title: msg.tabTitle || "Browser Tab",
        page_url: media.pageUrl,
        media_url: media.bestUrl,
        media_type: media.mediaType,
        attribution_layer: media.attributionLayer,
        title: media.title || "Media",
        author: media.author || "",
        duration_sec: media.durationSec ?? null,
        resolution: media.variants[0]?.resolution || null,
        thumbnail_url: media.thumbnailUrl || null,
        variants: media.variants,
        captured_at: Date.now() / 1000,
      }),
    }).catch(() => {});
    return false;
  }

  if (msg.type === "KESTREL_BATCH_GALLERY") {
    (async () => {
      const urls = (msg.urls as string[]) || [];
      const cookieHeader = await getScopedCookieHeader(msg.pageUrl);
      for (const u of urls) {
        await sendDownloadToCore({ url: u, cookies: cookieHeader, referer: msg.pageUrl, source_kind: "gallery" });
      }
      sendResponse({ count: urls.length });
    })();
    return true;
  }

  if (msg.type === "KESTREL_GET_TAB_MEDIA") {
    (async () => {
      await prefsReady;
      const items = tabMediaMap.get(msg.tabId) || [];
      sendResponse({ items, prefs: prefsCache });
    })();
    return true;
  }

  if (msg.type === "KESTREL_SET_PREFS") {
    (async () => {
      if (typeof msg.interceptDownloads === "boolean") prefsCache.interceptDownloads = msg.interceptDownloads;
      if (typeof msg.forceBrowserRelay === "boolean") prefsCache.forceBrowserRelay = msg.forceBrowserRelay;
      await chrome.storage.local.set(prefsCache);
      sendResponse({ prefs: prefsCache });
    })();
    return true;
  }
});

ensureOffscreenRelay();
syncProxyAndVpnState();
