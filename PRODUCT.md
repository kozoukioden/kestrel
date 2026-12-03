# PRODUCT.md — Kestrel

## Product Definition
**Kestrel** is a precision desktop download, media capture, and network-tunneling engine for Windows (with Chrome/Edge/Brave/Opera & Firefox MV3 browser integration). Named after the kestrel falcon's optical head stabilization—locking onto a single moving target amid chaos—Kestrel solves the systemic failures of legacy managers like IDM, JDownloader 2, and FDM:

1. **DOM-Anchored Pinpoint Video Attribution:** Eliminates multi-video confusion on X/Twitter timelines, bookmarks, Instagram, TikTok, Reddit (including open Shadow-DOM players), and generic MSE `blob:` pages. A 4-layer deterministic attribution stack (MAIN-world GraphQL shadow registry + poster/status DOM-host attribute matching + universal 64-byte `SourceBuffer` MSE micro-hash correlation + Closed Shadow-DOM video hover pill) binds every download button strictly to its single `<video>` element.
2. **Zero-407 3-Tier Adaptive Tunnel:** Works seamlessly behind both OS-level VPNs and browser-only VPN extensions (UrbanVPN, Browsec, ProtonVPN, Windscribe, etc.) via Direct/System-VPN (`curl_cffi` BoringSSL Chrome TLS impersonation + HTTP/2 & HTTP/3), Node V8 arbitrary-size ES6 PAC evaluation, and a Chromium MV3 Offscreen **Binary WebSocket Relay** (`Firefox` supported for DOM pinning + native capture).
3. **Zero-Merge Work-Stealing Scheduler:** Pre-allocated offset disk writing (`OffsetDiskWriter`) with AIMD dynamic connection scaling and live segment bisection—fast workers split and steal remaining byte ranges from slow workers in real time; 100% completion is ready in 0 ms without file concatenation locks.
4. **Seven Power Capabilities Integrated End-to-End:**
   - **Remote ZIP X-Ray:** Fetches only the trailing Central Directory (`Range` request) of multi-gigabyte ZIP archives and extracts individual chosen files via single-entry byte ranges.
   - **Zero-Download Video Slicer:** Cuts exact time intervals from HLS/DASH timelines or progressive HTTP MP4s without downloading the entire video.
   - **Instant Stream-While-Downloading:** Prioritizes head (`0..1 MB`) and tail (`end-512 KB..end`) ranges (adaptive-expanded above 32 MB) and exposes an HTTP `206 Partial Content` local stream proxy for immediate playback within seconds.
   - **Pre-Flight Magic-Byte Security Guard & Hash Verification:** Inspects initial 512 bytes for MIME/extension spoofing (`MZ` disguised as `.pdf`/`.mp4`, double extensions), quarantines threats before disk damage, verifies SHA-256/MD5/CRC32, and optionally queries VirusTotal by hash only.
   - **Developer `cURL`/`HAR` Intake & Domain Transport Memory:** Parses `Copy as cURL` and `.har` captures directly in `Ctrl+K` or LinkGrabber and remembers optimal transport tier/concurrency per domain.
   - **Multi-Track Media Studio & SponsorBlock:** In-process `yt-dlp` (1800+ sites) + `ffmpeg` matrix for multi-language audio muxing, subtitles, SponsorBlock segment trimming, EBU R128 Podcast/Lecture mastering, and Live HLS DVR capture.
   - **LAN QR Mobile Deck & Cross-Tab Media Radar:** Pure-Python SVG QR code pairing for phone-to-PC link pushing and wireless file pulls, plus cross-tab DOM-bound media harvesting and `Alt+Drag` gallery selection.
   - **Built-in BitTorrent / Magnet Client:** Pure-Python `asyncio` engine with BEP-9/10 `ut_metadata`, selective `selected_files` REST API + file-tree UI view, and Head+Tail sequential streaming.

## Target Users & Surface Mode
- **Primary Surface Mode:** `Operate` — high-clarity precision engineering instrument for power users, media archivists, researchers, and developers.
- **Portfolios & Reviewers:** Designed to demonstrate deep systems, browser-internals, network protocol, and UI craft without boilerplate bloat.
