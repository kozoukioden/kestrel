"use strict";
(() => {
  // src/page_hook.ts
  (() => {
    const WIN = window;
    if (WIN.__KESTREL_PAGE_HOOK__) return;
    const registryByPostId = /* @__PURE__ */ new Map();
    const registryByPosterId = /* @__PURE__ */ new Map();
    const mseBindingsBuffered = [];
    const chunkSigToStream = /* @__PURE__ */ new Map();
    const pendingAppendSigToMediaSource = /* @__PURE__ */ new Map();
    const mediaSourceToBlob = /* @__PURE__ */ new WeakMap();
    const sourceBufferToMediaSource = /* @__PURE__ */ new WeakMap();
    const blobToMediaSource = /* @__PURE__ */ new Map();
    const blobToVideoTag = /* @__PURE__ */ new Map();
    const mediaSourceBoundStream = /* @__PURE__ */ new WeakMap();
    const discoveredStreams = [];
    const discoveredStreamIndex = /* @__PURE__ */ new Map();
    let lastPlaylistUrl;
    let vidCounter = 0;
    function isIgnoredStreamUrl(url) {
      if (!url || !/^https?:\/\//i.test(url)) return true;
      const low = url.toLowerCase();
      if (low.includes("googlevideo.com") || low.includes("/videoplayback")) return true;
      if (low.startsWith("http://127.0.0.1:17920") || low.startsWith("http://localhost:17920")) return true;
      const noQuery = low.split("?")[0];
      if (/\.(ts|m4s|key|vtt|srt|css|html|js|mjs|woff2?|ico|svg)(\b|$)/i.test(noQuery)) return true;
      return false;
    }
    function parseHlsMasterVariants(text, baseUrl) {
      const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
      const parsed = [];
      for (let i = 0; i < lines.length; i++) {
        const ln = lines[i];
        if (!ln.startsWith("#EXT-X-STREAM-INF:")) continue;
        let uri = "";
        for (let j = i + 1; j < lines.length; j++) {
          if (!lines[j].startsWith("#")) {
            uri = lines[j];
            i = j;
            break;
          }
        }
        if (!uri) continue;
        let absUri = uri;
        try {
          absUri = new URL(uri, baseUrl).href;
        } catch {
        }
        const mBw = ln.match(/BANDWIDTH=(\d+)/i);
        const mRes = ln.match(/RESOLUTION=(\d+x\d+)/i);
        const h = mRes ? mRes[1].split("x")[1] : void 0;
        const bw = mBw ? parseInt(mBw[1], 10) : 0;
        const kbps = bw ? `${Math.round(bw / 1e3)} kbps` : "";
        const lbl = h ? `${h}p HLS${kbps ? ` (${kbps})` : ""}` : kbps ? `HLS (${kbps})` : "HLS Variant";
        parsed.push({
          url: absUri,
          label: lbl,
          resolution: h ? `${h}p` : void 0,
          bitrate: bw || void 0,
          isHls: true
        });
      }
      parsed.sort((a, b) => (b.bitrate ?? 0) - (a.bitrate ?? 0));
      if (parsed.length) {
        return [
          {
            url: baseUrl,
            label: `Best HLS Master (${parsed[0].resolution || "Auto"})`,
            resolution: parsed[0].resolution || "Auto",
            bitrate: parsed[0].bitrate,
            isHls: true
          },
          ...parsed
        ];
      }
      return [{ url: baseUrl, label: "HLS Stream", isHls: true }];
    }
    function emitStreamDiscovered(url, mediaType, variants) {
      if (isIgnoredStreamUrl(url)) return;
      if (mediaType === "hls" || mediaType === "dash") {
        lastPlaylistUrl = url;
      }
      const cleanVariants = variants && variants.length ? variants : [{ url, label: mediaType === "hls" ? "HLS Stream" : mediaType === "dash" ? "DASH Stream" : "MP4 Stream", isHls: mediaType === "hls" }];
      const cleanTitle = document.title ? document.title.trim().slice(0, 100) : "Captured Stream";
      const entry = {
        id: `sniff_${Math.abs(url.split("").reduce((a, c) => (a << 5) - a + c.charCodeAt(0) | 0, 0)).toString(36)}_${cleanVariants.length}`,
        title: cleanTitle || "Captured Stream",
        mediaType,
        attributionLayer: "stream_sniff",
        pageUrl: location.href,
        variants: cleanVariants,
        bestUrl: url
      };
      const existingIdx = discoveredStreamIndex.get(url);
      if (existingIdx !== void 0) {
        const prev = discoveredStreams[existingIdx];
        if (prev && cleanVariants.length <= prev.variants.length) return;
        discoveredStreams[existingIdx] = entry;
      } else {
        discoveredStreamIndex.set(url, discoveredStreams.length);
        discoveredStreams.push(entry);
        if (discoveredStreams.length > 40) discoveredStreams.shift();
      }
      window.postMessage({ __kestrel: true, type: "STREAM_DISCOVERED", stream: entry }, "*");
    }
    function sniffTextManifest(url, txt) {
      if (!txt || txt.length > 1048576) return;
      const trimmed = txt.trimStart();
      if (trimmed.startsWith("#EXTM3U")) {
        emitStreamDiscovered(url, "hls", parseHlsMasterVariants(txt, url));
      } else if (trimmed.includes("<MPD") && trimmed.includes("AdaptationSet")) {
        emitStreamDiscovered(url, "dash", [{ url, label: "DASH Master" }]);
      }
    }
    function ensureVideoTag(el) {
      let tag = el.getAttribute("data-kestrel-vid");
      if (!tag) {
        tag = `kv_${++vidCounter}`;
        try {
          el.setAttribute("data-kestrel-vid", tag);
        } catch {
        }
      }
      return tag;
    }
    function extractThumbStem(url) {
      if (!url) return void 0;
      const mTw = url.match(/(?:amplify_video_thumb|ext_tw_video_thumb|tweet_video_thumb|tw_video_thumb)\/(\d+)/i);
      if (mTw) return mTw[1];
      const clean = url.split("?")[0].split("/").pop() || "";
      const stem = clean.replace(/\.[a-z0-9]{2,5}$/i, "");
      return stem.length >= 6 ? stem : void 0;
    }
    function fnv64MicroHash(buf) {
      if (!buf || buf.length < 16) return null;
      let start = 0;
      while (start < buf.length && start < 256 && buf[start] === 0) start++;
      if (start >= buf.length) start = 0;
      const end = Math.min(buf.length, start + 64);
      if (end - start < 12) return null;
      let h1 = 2166136261;
      let h2 = 2654435769;
      for (let i = start; i < end; i++) {
        h1 ^= buf[i];
        h1 = Math.imul(h1, 16777619) >>> 0;
        h2 ^= buf[i] + i;
        h2 = Math.imul(h2, 2246822507) >>> 0;
      }
      return `${h1.toString(16).padStart(8, "0")}${h2.toString(16).padStart(8, "0")}`;
    }
    function emitEntries(entries) {
      if (!entries.length) return;
      for (const e of entries) {
        if (e.postId) registryByPostId.set(e.postId, e);
        if (e.posterId) registryByPosterId.set(e.posterId, e);
      }
      window.postMessage({ __kestrel: true, type: "MEDIA_REGISTRY_UPSERT", entries }, "*");
    }
    function parseXVariantLabel(v) {
      const url = String(v.url || "");
      const mRes = url.match(/\/(\d+x\d+)\//);
      const br = typeof v.bitrate === "number" ? Math.round(v.bitrate / 1e3) : 0;
      if (mRes) {
        const h = mRes[1].split("x")[1];
        return br ? `${h}p (${br} kbps)` : `${h}p`;
      }
      if (String(v.content_type || "").includes("mpegURL") || url.includes(".m3u8")) return "HLS Master";
      return br ? `MP4 (${br} kbps)` : "MP4";
    }
    function walkJsonForMedia(node, out, depth = 0, inheritedTweet) {
      if (!node || typeof node !== "object" || depth > 24) return;
      if (Array.isArray(node)) {
        for (const item of node) walkJsonForMedia(item, out, depth + 1, inheritedTweet);
        return;
      }
      const obj = node;
      let ctx = inheritedTweet;
      if (typeof obj.rest_id === "string" && (obj.legacy || obj.core || obj.tweet)) {
        const target = obj.tweet || obj;
        const legacy = target.legacy || {};
        const core = target.core || {};
        const userRes = core.user_results?.result || {};
        const userLegacy = userRes.legacy || {};
        const screenName = userLegacy.screen_name || userRes.core?.screen_name || void 0;
        ctx = {
          id: String(target.rest_id || obj.rest_id),
          author: screenName ? `@${screenName}` : void 0,
          title: typeof legacy.full_text === "string" ? legacy.full_text.replace(/https?:\/\/t\.co\/\S+/g, "").trim().slice(0, 90) : void 0
        };
      }
      if (obj.video_info && typeof obj.video_info === "object") {
        const vi = obj.video_info;
        const rawVariants = Array.isArray(vi.variants) ? vi.variants : [];
        const variants = [];
        for (const rv of rawVariants) {
          if (typeof rv.url !== "string") continue;
          const isHls = String(rv.content_type || "").includes("mpegURL") || rv.url.includes(".m3u8");
          const mRes = rv.url.match(/\/(\d+x\d+)\//);
          variants.push({
            url: rv.url,
            label: parseXVariantLabel(rv),
            resolution: mRes ? `${mRes[1].split("x")[1]}p` : void 0,
            bitrate: typeof rv.bitrate === "number" ? rv.bitrate : void 0,
            mimeType: String(rv.content_type || "video/mp4"),
            isHls
          });
        }
        variants.sort((a, b) => (b.bitrate ?? -1) - (a.bitrate ?? -1));
        if (variants.length > 0) {
          const thumb = typeof obj.media_url_https === "string" ? obj.media_url_https : void 0;
          const posterId = (thumb ? extractThumbStem(thumb) : void 0) || (typeof obj.id_str === "string" ? obj.id_str : void 0);
          const postId = ctx?.id || (typeof obj.id_str === "string" ? obj.id_str : void 0);
          const bestMp4 = variants.find((v) => !v.isHls) || variants[0];
          out.push({
            id: `tw_${postId || posterId || Math.random().toString(36).slice(2, 8)}`,
            postId,
            posterId,
            author: ctx?.author,
            title: ctx?.title || "X Video",
            thumbnailUrl: thumb,
            durationSec: typeof vi.duration_millis === "number" ? Math.round(vi.duration_millis / 1e3) : void 0,
            mediaType: bestMp4.isHls ? "hls" : "video",
            attributionLayer: "graphql_shadow",
            pageUrl: location.href,
            variants,
            bestUrl: bestMp4.url
          });
        }
      }
      if (Array.isArray(obj.video_versions) && obj.video_versions.length > 0) {
        const vv = obj.video_versions;
        const variants = vv.filter((v) => typeof v.url === "string").map((v) => ({
          url: String(v.url),
          label: v.height ? `${v.height}p MP4` : "MP4",
          resolution: v.height ? `${v.height}p` : void 0,
          bitrate: typeof v.width === "number" ? v.width : 0,
          mimeType: "video/mp4"
        }));
        if (variants.length) {
          const imgCands = obj.image_versions2?.candidates || [];
          const thumb = typeof imgCands[0]?.url === "string" ? String(imgCands[0].url) : void 0;
          const postId = typeof obj.pk === "string" || typeof obj.pk === "number" ? String(obj.pk) : typeof obj.code === "string" ? obj.code : void 0;
          out.push({
            id: `ig_${postId || Math.random().toString(36).slice(2, 8)}`,
            postId,
            posterId: thumb ? extractThumbStem(thumb) : void 0,
            author: obj.user?.username || void 0,
            title: obj.caption?.text?.slice(0, 80) || "Instagram Video",
            thumbnailUrl: thumb,
            mediaType: "video",
            attributionLayer: "graphql_shadow",
            pageUrl: location.href,
            variants,
            bestUrl: variants[0].url
          });
        }
      }
      if (obj.reddit_video && typeof obj.reddit_video === "object") {
        const rv = obj.reddit_video;
        const variants = [];
        if (typeof rv.hls_url === "string") variants.push({ url: rv.hls_url, label: "HLS + Audio", isHls: true });
        if (typeof rv.fallback_url === "string") variants.push({ url: rv.fallback_url, label: rv.height ? `${rv.height}p MP4` : "MP4" });
        if (variants.length) {
          out.push({
            id: `rd_${Math.random().toString(36).slice(2, 10)}`,
            title: "Reddit Video",
            durationSec: typeof rv.duration === "number" ? rv.duration : void 0,
            mediaType: variants[0].isHls ? "hls" : "video",
            attributionLayer: "graphql_shadow",
            pageUrl: location.href,
            variants,
            bestUrl: variants[0].url
          });
        }
      }
      for (const k of Object.keys(obj)) {
        if (k === "variants" || k === "video_versions") continue;
        walkJsonForMedia(obj[k], out, depth + 1, ctx);
      }
    }
    function emitMseBinding(ms, match) {
      mediaSourceBoundStream.set(ms, match);
      const blobUrl = mediaSourceToBlob.get(ms);
      if (!blobUrl) return;
      let vidTag = blobToVideoTag.get(blobUrl);
      if (!vidTag) {
        for (const v of Array.from(document.querySelectorAll("video"))) {
          if (v.src === blobUrl || v.currentSrc === blobUrl) {
            vidTag = ensureVideoTag(v);
            blobToVideoTag.set(blobUrl, vidTag);
            break;
          }
        }
      }
      if (vidTag) {
        const binding = {
          vidTag,
          blobUrl,
          streamUrl: match.streamUrl,
          parentPlaylistUrl: match.playlistUrl,
          sig: match.sig,
          mime: match.mime
        };
        mseBindingsBuffered.push(binding);
        window.postMessage(
          {
            __kestrel: true,
            type: "MSE_VIDEO_BOUND",
            mseBinding: binding
          },
          "*"
        );
      }
    }
    function registerChunkSig(sig, info) {
      chunkSigToStream.set(sig, info);
      const waitingMs = pendingAppendSigToMediaSource.get(sig);
      if (waitingMs) {
        pendingAppendSigToMediaSource.delete(sig);
        if (!mediaSourceBoundStream.has(waitingMs)) {
          emitMseBinding(waitingMs, {
            streamUrl: info.url,
            playlistUrl: info.playlistUrl,
            sig,
            mime: info.mime
          });
        }
      }
    }
    const origFetch = window.fetch.bind(window);
    window.fetch = async function(input, init) {
      const rawReqUrl = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      let reqUrl = rawReqUrl;
      try {
        reqUrl = new URL(rawReqUrl, location.href).href;
      } catch {
      }
      const resp = await origFetch(input, init);
      try {
        const ctype = (resp.headers.get("content-type") || "").toLowerCase();
        const clenHeader = resp.headers.get("content-length");
        const clen = clenHeader ? parseInt(clenHeader, 10) : 0;
        const isPlaylistHint = reqUrl.includes(".m3u8") || reqUrl.includes(".mpd") || ctype.includes("mpegurl") || ctype.includes("dash+xml");
        if (isPlaylistHint) {
          const isDash = reqUrl.includes(".mpd") || ctype.includes("dash+xml");
          emitStreamDiscovered(reqUrl, isDash ? "dash" : "hls");
          window.postMessage({ __kestrel: true, type: "PLAYLIST_DISCOVERED", playlistUrl: reqUrl }, "*");
          resp.clone().text().then((txt) => sniffTextManifest(reqUrl, txt)).catch(() => {
          });
        } else if (ctype.includes("json") || reqUrl.includes("graphql") || reqUrl.includes("Timeline") || reqUrl.includes("Bookmarks")) {
          const clone = resp.clone();
          clone.text().then((txt) => {
            if (!txt || txt.length > 6e6) return;
            const trimmed = txt.trim();
            if (!(trimmed.startsWith("{") || trimmed.startsWith("["))) return;
            const parsed = JSON.parse(trimmed);
            const found = [];
            walkJsonForMedia(parsed, found);
            emitEntries(found);
          }).catch(() => {
          });
        } else if (!isIgnoredStreamUrl(reqUrl) && (!clen || clen <= 1048576) && !/text\/css|text\/html|javascript|font\/|image\/(?:jpeg|webp|svg)/i.test(ctype) && (ctype.includes("text") || ctype.includes("octet-stream") || ctype.includes("png") || ctype === "" || /m3u|hls|playlist|master|stream/i.test(reqUrl))) {
          resp.clone().text().then((txt) => sniffTextManifest(reqUrl, txt)).catch(() => {
          });
        }
        if (!isPlaylistHint && (ctype.includes("video") || ctype.includes("audio") || ctype.includes("octet-stream") || /\.(m4s|mp4|ts|webm|aac)(\?|$)/i.test(reqUrl))) {
          const clone = resp.clone();
          const reader = clone.body?.getReader();
          if (reader) {
            (async () => {
              try {
                const head = new Uint8Array(512);
                let filled = 0;
                while (filled < 512) {
                  const { done, value } = await reader.read();
                  if (done || !value) break;
                  const copyLen = Math.min(512 - filled, value.byteLength);
                  head.set(value.subarray(0, copyLen), filled);
                  filled += copyLen;
                }
                await reader.cancel().catch(() => {
                });
                if (filled > 0) {
                  const sig = fnv64MicroHash(head.subarray(0, filled));
                  if (sig) {
                    registerChunkSig(sig, { url: reqUrl, playlistUrl: lastPlaylistUrl, mime: ctype, ts: Date.now() });
                  }
                }
              } catch {
              }
            })();
          }
        }
      } catch {
      }
      return resp;
    };
    const origXhrOpen = XMLHttpRequest.prototype.open;
    const origXhrSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(method, url, ...rest) {
      this.__kestrelUrl = String(url);
      return origXhrOpen.apply(this, [method, url, ...rest]);
    };
    XMLHttpRequest.prototype.send = function(body) {
      this.addEventListener("load", () => {
        try {
          const rawUrl = String(this.__kestrelUrl || this.responseURL || "");
          let reqUrl = rawUrl;
          try {
            reqUrl = new URL(rawUrl, location.href).href;
          } catch {
          }
          const ctype = (this.getResponseHeader("content-type") || "").toLowerCase();
          const isPlaylistHint = reqUrl.includes(".m3u8") || reqUrl.includes(".mpd") || ctype.includes("mpegurl") || ctype.includes("dash+xml");
          if (isPlaylistHint && reqUrl) {
            emitStreamDiscovered(reqUrl, reqUrl.includes(".mpd") || ctype.includes("dash+xml") ? "dash" : "hls");
          }
          if (this.responseType === "arraybuffer" && this.response instanceof ArrayBuffer) {
            if (this.response.byteLength > 0 && this.response.byteLength <= 1048576 && reqUrl && !isIgnoredStreamUrl(reqUrl)) {
              try {
                const headTxt = new TextDecoder().decode(new Uint8Array(this.response, 0, Math.min(2048, this.response.byteLength)));
                if (headTxt.trimStart().startsWith("#EXTM3U") || headTxt.includes("<MPD")) {
                  sniffTextManifest(reqUrl, new TextDecoder().decode(new Uint8Array(this.response)));
                }
              } catch {
              }
            }
            const sig = fnv64MicroHash(new Uint8Array(this.response.slice(0, 512)));
            if (sig && reqUrl) {
              registerChunkSig(sig, { url: reqUrl, playlistUrl: lastPlaylistUrl, mime: ctype, ts: Date.now() });
            }
          } else if (this.responseType === "" || this.responseType === "text") {
            const txt = this.responseText;
            if (txt && txt.length < 6e6) {
              const trimmed = txt.trimStart();
              if (reqUrl && (trimmed.startsWith("#EXTM3U") || trimmed.includes("<MPD") && trimmed.includes("AdaptationSet"))) {
                sniffTextManifest(reqUrl, txt);
              } else if (ctype.includes("json") || reqUrl.includes("graphql")) {
                const parsed = JSON.parse(txt);
                const found = [];
                walkJsonForMedia(parsed, found);
                emitEntries(found);
              }
            }
          }
        } catch {
        }
      });
      return origXhrSend.call(this, body);
    };
    const origCreateObjUrl = URL.createObjectURL.bind(URL);
    URL.createObjectURL = function(obj) {
      const blobUrl = origCreateObjUrl(obj);
      if (typeof MediaSource !== "undefined" && obj instanceof MediaSource) {
        mediaSourceToBlob.set(obj, blobUrl);
        blobToMediaSource.set(blobUrl, obj);
      }
      return blobUrl;
    };
    if (typeof MediaSource !== "undefined" && typeof SourceBuffer !== "undefined") {
      const origAddSB = MediaSource.prototype.addSourceBuffer;
      MediaSource.prototype.addSourceBuffer = function(mimeType) {
        const sb = origAddSB.call(this, mimeType);
        sourceBufferToMediaSource.set(sb, this);
        return sb;
      };
      const origAppend = SourceBuffer.prototype.appendBuffer;
      SourceBuffer.prototype.appendBuffer = function(data) {
        try {
          const u8 = data instanceof ArrayBuffer ? new Uint8Array(data, 0, Math.min(512, data.byteLength)) : new Uint8Array(data.buffer, data.byteOffset, Math.min(512, data.byteLength));
          const sig = fnv64MicroHash(u8);
          if (sig) {
            const match = chunkSigToStream.get(sig);
            const ms = sourceBufferToMediaSource.get(this);
            if (match && ms && !mediaSourceBoundStream.has(ms)) {
              emitMseBinding(ms, {
                streamUrl: match.url,
                playlistUrl: match.playlistUrl,
                sig,
                mime: match.mime
              });
            } else if (!match && ms) {
              pendingAppendSigToMediaSource.set(sig, ms);
            }
          }
        } catch {
        }
        return origAppend.call(this, data);
      };
    }
    const srcDesc = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "src");
    if (srcDesc && srcDesc.set) {
      const origSrcSet = srcDesc.set;
      Object.defineProperty(HTMLMediaElement.prototype, "src", {
        ...srcDesc,
        set(val) {
          origSrcSet.call(this, val);
          if (typeof val === "string" && val.startsWith("blob:")) {
            const tag = ensureVideoTag(this);
            blobToVideoTag.set(val, tag);
            const ms = blobToMediaSource.get(val);
            if (ms) {
              const existing = mediaSourceBoundStream.get(ms);
              if (existing) emitMseBinding(ms, existing);
            }
          }
        }
      });
    }
    window.addEventListener("message", (ev) => {
      if (ev.source === window && ev.data && ev.data.__kestrel === true && ev.data.type === "OVERLAY_READY") {
        const allEntries = Array.from(/* @__PURE__ */ new Set([...registryByPostId.values(), ...registryByPosterId.values()]));
        if (allEntries.length) {
          window.postMessage({ __kestrel: true, type: "MEDIA_REGISTRY_UPSERT", entries: allEntries }, "*");
        }
        for (const b of mseBindingsBuffered) {
          window.postMessage({ __kestrel: true, type: "MSE_VIDEO_BOUND", mseBinding: b }, "*");
        }
        for (const s of discoveredStreams) {
          window.postMessage({ __kestrel: true, type: "STREAM_DISCOVERED", stream: s }, "*");
        }
      }
    });
    WIN.__KESTREL_PAGE_HOOK__ = {
      getRegistrySize: () => registryByPostId.size + registryByPosterId.size
    };
  })();
})();
