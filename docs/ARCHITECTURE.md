# Kestrel System Architecture

## 1. End-to-End Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser (Chrome / Edge / Brave MV3 + Firefox Sniffer)"]
    PH["MAIN World: page_hook.ts\n(GraphQL Shadow + MSE 64B Hash)"]
    CO["ISOLATED: content_overlay.ts\n(4-Layer Matcher + Closed Shadow Pill)"]
    BG["background.ts\n(proxy.settings + cookies + radar)"]
    OR["offscreen_relay.ts\n(Chromium Offscreen Binary WS Relay)"]
    PH --> CO --> BG
    BG --> OR
  end

  subgraph Core["Python 3.13 Async Core (127.0.0.1:17920)"]
    API["FastAPI + /ws/ui + /ws/relay + /api/stream"]
    TUN["3-Tier Adaptive Tunnel\n(curl_cffi / Node PAC / RelayHub)"]
    WS["Work-Stealing Engine\n+ OffsetDiskWriter (Zero-Merge)"]
    TOOLS["ZIP X-Ray | Video Slicer | HLS/DVR\nMedia Studio | Torrent | Security Guard"]
    DB["SQLite WAL"]
    API --> TUN --> WS
    API --> TOOLS
    WS --> DB
  end

  subgraph Desktop["C# .NET 8 Native Shell"]
    WV["MainForm (WebView2 + Dark/Mica + Tray)"]
    DP["DropPillForm (Floating Drag-Drop Widget)"]
    NH["Kestrel.NativeHost (stdio <-> HTTP)"]
  end

  OR <-->|"Binary Frames [4B len][JSON][bytes]"| API
  BG -->|"POST /api/downloads + proxy-sync"| API
  NH --> API
  WV -->|"http://127.0.0.1:17920"| API
```

## 2. 4-Layer DOM-Anchored Video Attribution

```mermaid
flowchart TD
  V["Hovered &lt;video&gt; Element"] --> L1{"Layer 1/2A:\nposter stem in MediaRegistry?"}
  L1 -- "Yes" --> HIT["BoundMediaInfo (DOM-LOCK)"]
  L1 -- "No" --> L2{"Layer 2B:\n&lt;article&gt; /status/ID or player attrs?"}
  L2 -- "Yes" --> HIT
  L2 -- "No" --> L3{"Layer 3:\nMSE SourceBuffer 64B micro-hash match?"}
  L3 -- "Yes" --> HIT
  L3 -- "No" --> L4["Layer 4: Direct non-blob src"]
  HIT --> PILL["Closed Shadow-DOM Pill downloads ONLY this video"]
```

## 3. 3-Tier Browser VPN Adaptive Tunnel

```mermaid
flowchart LR
  REQ["Download Probe"] --> MEM{"Domain Profile\nPrefers Relay?"}
  MEM -- "Yes" --> T3["Tier 3: MV3 Offscreen Binary Relay\n(Routes through active VPN extension)"]
  MEM -- "No" --> PX{"Browser Proxy\nor PAC active?"}
  PX -- "Yes" --> T2["Tier 2: Node V8 PAC + curl_cffi"]
  T2 -- "407 / 403 / Opaque" --> T3
  PX -- "No" --> T1["Tier 1: curl_cffi Chrome131 TLS\n(Direct or OS TUN VPN)"]
  T1 -- "403 / TLS Lock + Relay Up" --> T3
```
