# Kestrel — Precision Download, Media Attribution & VPN Relay Engine

**Kestrel** is an engineering-grade Windows desktop download manager and MV3 browser extension designed to solve systemic limitations in IDM, JDownloader 2, and Free Download Manager.

## Key Engineering Highlights

1. **DOM-Anchored 4-Layer Pinpoint Video Attribution (`extension/src/page_hook.ts`, `content_overlay.ts`)**
   - Solves multi-video timeline mix-ups on X/Twitter timelines, Bookmarks, Instagram, Reddit (including open Shadow-DOM players), and unknown `blob:` MSE streams without manual link copying.
   - Layer 1: Non-destructive `fetch`/`XHR` GraphQL shadow registry mapping `tweetId` & `posterId` to MP4/HLS variants (streaming-bounded 512-byte peek with zero memory bloat).
   - Layer 2: `<video poster>` stem matching + enclosing `<article>`/`/status/<id>`/`player-host` attribute correlation.
   - Layer 3: Universal MSE `SourceBuffer.appendBuffer()` 64-byte FNV-1a micro-hash matching fetched media fragments directly to specific `<video>` tags.
   - Layer 4: Closed Shadow-DOM hover pill bound per-video + `Alt+Drag` full-res `srcset` gallery selector.

2. **Zero-407 3-Tier Adaptive Tunnel (`core/engine/tunnel.py`, `pac_eval.py`, `extension/src/offscreen_relay.ts`)**
   - Works behind OS-level VPNs **and** browser-only VPN extensions (UrbanVPN, Browsec, ProtonVPN, Windscribe, etc.) where legacy tools fail with HTTP 407 or 50 KB PAC limits.
   - Automatically cascades between Direct/System-VPN (`curl_cffi` BoringSSL Chrome TLS impersonation + HTTP/2 & HTTP/3), Node V8 arbitrary-size ES6 PAC evaluation, and a Chromium MV3 Offscreen **Binary WebSocket Relay** with origin-restricted loopback isolation.

3. **Zero-Merge Work-Stealing Engine & Turbo Multi-Track Downloader (`core/engine/work_stealing.py`, `disk_writer.py`, `media_studio.py`)**
   - Pre-allocates target files and writes atomically at exact byte offsets (`OffsetDiskWriter`) with 512 KB chunk coalescing and instant multi-worker launch—0 ms assembly wait at 100%.
   - Automatically accelerates multi-track media (such as YouTube video + audio) over concurrent `curl_cffi` HTTP Range workers with lossless FFmpeg muxing, plus universal HTML/XHR `#EXTM3U`/embed fallback (`page_hook.ts`, `sniff_embed_media_url()`) and non-Range fallback for strict WAF/PDF servers.
   - Includes a one-click **Clear Completed** toolbar action & `Ctrl+K` command to clean finished transfers from the list without deleting downloaded files from disk.

4. **Seven Built-in Power Tools**
   - **Remote ZIP X-Ray (`core/engine/remote_zip.py`):** Reads trailing ZIP/ZIP64 Central Directory via HTTP `Range` and extracts individual chosen files from multi-GB archives.
   - **Zero-Download Video Slicer (`core/engine/video_slicer.py`):** Cuts exact time ranges from HLS/DASH timelines or progressive HTTP MP4s without downloading the whole video.
   - **Instant Stream-While-Downloading (`core/engine/stream_proxy.py`):** Head+Tail range priority + local HTTP `206` streaming proxy.
   - **Pre-Flight Magic-Byte Security Guard (`core/engine/security.py`):** Quarantines MIME/extension masquerading (`MZ` disguised as `.pdf`/`.mp4`) on the first 512 bytes + SHA-256/MD5/CRC32 & hash-only VirusTotal lookup.
   - **LinkGrabber + Copy-as-cURL/HAR + Archive Vault (`core/engine/link_grabber.py`):** Parses pasted cURL/HAR/URLs, probes live status, auto-extracts `.zip/.rar/.7z` via installed 7z/UnRAR & password vault.
   - **Media Studio & Live DVR (`core/engine/media_studio.py`, `hls_dash.py`):** In-process `yt-dlp` (1800+ sites), SponsorBlock auto-trim, FFmpeg multi-track/podcast/MP3/FLAC/GIF mastering, AES-128 HLS & sliding Live DVR.
   - **Pure-Python BitTorrent/Magnet (`core/engine/torrent.py`) & LAN QR Mobile Deck (`core/lan_deck.py`):** Selective/sequential torrenting + ISO/IEC 18004 SVG QR pairing for wireless phone-to-PC queuing and pulling.

## Local-First Privacy Architecture

All download records, URLs, credentials/passwords, domain transport profiles, LAN pairing tokens (`data/lan_token.txt`), and settings are stored **strictly locally on your own machine** inside `data/kestrel.db` and bound to `127.0.0.1:17920`. Every user's download list stays private on their own device — `data/` and `*.db*` are excluded from version control and never shared or synced across installations.

## Quick Start

### 1. Install Python Dependencies
```powershell
pip install -r requirements.txt
```
*(Optional: ensure `ffmpeg` and `deno`/`node` are on `PATH` for multi-track muxing and JS signature extraction.)*

### 2. Run Desktop Application
Double-click `Kestrel_Baslat.bat` in the project root, or run:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_kestrel.ps1
```
Or launch Core + Web UI directly:
```powershell
python core\main.py
# Open http://127.0.0.1:17920
```

### 2. Load the Browser Extension (Chrome / Edge / Brave)
1. Open `chrome://extensions` and enable **Developer mode**.
2. Click **Load unpacked** and select **`extension\dist`** (important: select the compiled `dist` subfolder, not the root `extension` source folder).
3. Optional: Register Chrome Native Messaging host for auto-wake:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\install_native_host.ps1 -ExtensionOrigin "chrome-extension://<YOUR_EXTENSION_ID>/"
   ```
