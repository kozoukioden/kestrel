"use strict";
(() => {
  // src/popup.ts
  var API_BASE = "http://127.0.0.1:17920";
  function safeThumbUrl(raw) {
    if (!raw) return "icons/kestrel_48.png";
    if (raw.startsWith("https://") || raw.startsWith("http://") || raw.startsWith("data:image/")) {
      return raw;
    }
    return "icons/kestrel_48.png";
  }
  async function initPopup() {
    const tunnelEl = document.getElementById("tunnelBadge");
    const listEl = document.getElementById("mediaList");
    const openAppBtn = document.getElementById("openAppBtn");
    const dlSelectedBtn = document.getElementById("dlSelectedBtn");
    const interceptToggle = document.getElementById("interceptToggle");
    const relayToggle = document.getElementById("relayToggle");
    try {
      const r = await fetch(`${API_BASE}/api/health`);
      if (r.ok) {
        const h = await r.json();
        tunnelEl.textContent = h.tunnel?.active_default_tier || "CONNECTED";
      } else {
        tunnelEl.textContent = "CORE OFFLINE";
      }
    } catch {
      tunnelEl.textContent = "CORE OFFLINE";
    }
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    let items = [];
    const resp = await chrome.runtime.sendMessage({
      type: "KESTREL_GET_TAB_MEDIA",
      tabId: tab?.id ?? -1
    });
    items = resp?.items || [];
    if (resp?.prefs) {
      interceptToggle.checked = Boolean(resp.prefs.interceptDownloads);
      relayToggle.checked = Boolean(resp.prefs.forceBrowserRelay);
    }
    interceptToggle.addEventListener("change", () => {
      chrome.runtime.sendMessage({
        type: "KESTREL_SET_PREFS",
        interceptDownloads: interceptToggle.checked
      });
    });
    relayToggle.addEventListener("change", () => {
      chrome.runtime.sendMessage({
        type: "KESTREL_SET_PREFS",
        forceBrowserRelay: relayToggle.checked
      });
    });
    if (!items.length) {
      listEl.innerHTML = `<div class="empty">No active videos captured in this tab yet.<br/>Play or scroll past a video to lock its stream.</div>`;
    } else {
      listEl.innerHTML = "";
      items.forEach((item, idx) => {
        const row = document.createElement("label");
        row.className = "item";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.dataset.idx = String(idx);
        cb.checked = true;
        cb.style.accentColor = "#E85520";
        const img = document.createElement("img");
        img.className = "thumb";
        img.src = safeThumbUrl(item.thumbnailUrl);
        img.alt = "";
        const meta = document.createElement("div");
        meta.className = "meta";
        const titleDiv = document.createElement("div");
        titleDiv.className = "title";
        titleDiv.textContent = item.title || "Captured Media";
        const subDiv = document.createElement("div");
        subDiv.className = "sub";
        const tagSpan = document.createElement("span");
        tagSpan.className = "tag";
        tagSpan.textContent = item.attributionLayer.toUpperCase();
        const authorSpan = document.createElement("span");
        authorSpan.textContent = item.author || "";
        const resSpan = document.createElement("span");
        resSpan.textContent = item.variants[0]?.resolution || item.mediaType.toUpperCase();
        subDiv.appendChild(tagSpan);
        subDiv.appendChild(authorSpan);
        subDiv.appendChild(resSpan);
        meta.appendChild(titleDiv);
        meta.appendChild(subDiv);
        row.appendChild(cb);
        row.appendChild(img);
        row.appendChild(meta);
        listEl.appendChild(row);
      });
    }
    openAppBtn.addEventListener("click", () => {
      chrome.tabs.create({ url: API_BASE });
    });
    dlSelectedBtn.addEventListener("click", async () => {
      const checks = Array.from(listEl.querySelectorAll("input[type='checkbox']:checked"));
      for (const cb of checks) {
        const item = items[Number(cb.dataset.idx)];
        if (item) {
          await chrome.runtime.sendMessage({
            type: "KESTREL_DOWNLOAD_PINPOINT",
            media: item,
            pageUrl: tab?.url || item.pageUrl,
            tabTitle: tab?.title || ""
          });
        }
      }
      window.close();
    });
  }
  initPopup();
})();
