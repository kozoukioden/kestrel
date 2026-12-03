# Design System: Kestrel

## 1. Visual Theme & Atmosphere
- **Aesthetic Direction:** *Precision Swiss-Industrial Instrument* (Braun / Dieter Rams functional restraint × Teenage Engineering tactile hardware precision × Raycast keyboard speed).
- **Mood & Density:** Clinical, disciplined, dark-first cockpit (`VISUAL_DENSITY: 7`, `DESIGN_VARIANCE: 5`, `MOTION_INTENSITY: 4`). Every surface behaves like a calibrated measurement tool—flat matte finishes separated by crisp `1px` structural hairlines rather than muddy drop shadows or glowing gradients.
- **Theme Modes:**
  - **Obsidian Carbon (Default):** Dark matte carbon slate engineered for long desktop sessions without glare.
  - **Studio Paper (Light Toggle):** Warm architectural drafting paper with deep graphite ink.

## 2. Color Palette & Roles

### Obsidian Carbon (Dark Default)
- **Carbon Canvas (`#0E0F11`)** — Primary application workspace background (never `#000000`).
- **Machined Rail (`#15171A`)** — Navigation rail, top bar, inspector drawer background.
- **Active Panel (`#1C1F24`)** — Selected transfer row, hover surfaces, input wells, popover surfaces.
- **Structural Hairline (`rgba(255, 255, 255, 0.08)`)** — Crisp `1px` dividers between rows, rails, and telemetry zones.
- **Strong Rule (`rgba(255, 255, 255, 0.16)`)** — Active input borders, segment frame boundaries.
- **Titanium Ink (`#ECEEF0`)** — Primary headings, filenames, active values.
- **Slate Telemetry (`#8B929E`)** — Secondary metadata, domain labels, labels.
- **Recessed Dim (`#5A616E`)** — Idle hints, keyboard shortcut legends.
- **Signal Vermilion (`#E85520` / hover `#FF642C`)** — Single primary accent (saturation calibrated for matte dark hardware): primary CTA, active download segment fill, active focus ring, selection indicator.
- **Tunnel Emerald (`#22C55E`)** — Verified Browser VPN Relay / System VPN active lock, SHA-256 verified badge, completed state.
- **Amber Caution (`#E5A00D`)** — Work-stealing segment handoff pulse, Focus/Eco throttle active, paused queue.
- **Quarantine Crimson (`#EF4444`)** — Pre-flight Magic-Byte spoof quarantine alert, checksum mismatch, dead link.

### Studio Paper (Light)
- **Drafting Paper (`#F5F4F0`)** — Primary background.
- **Pure Sheet (`#FFFFFF`)** — Primary list / drawer surface.
- **Tactile Well (`#EAE8E2`)** — Active row / hover surface.
- **Hairline Rule (`rgba(20, 21, 23, 0.10)`)** — Structural dividers.
- **Graphite Ink (`#141517`)** — Primary text.
- **Drafting Slate (`#5B606A`)** — Secondary text.
- **Signal Vermilion Dark (`#D44512`)** — Primary accent on light paper (AA+ contrast).

## 3. Typography Rules
- **Primary UI Sans:** `Plus Jakarta Sans`, `Segoe UI Variable`, system-ui, sans-serif (never `Inter`). Tight tracking (`-0.02em`) on titles, crisp `13px–14px` body density, `11px` uppercase tracked labels (`+0.06em`) strictly for table headers and instrument status keys.
- **Telemetry & Numeric Mono:** `JetBrains Mono`, `Cascadia Mono`, monospace with `font-variant-numeric: tabular-nums` enforced on ALL speeds (`48.2 MB/s`), byte offsets, worker percentages, ETAs, ports, and cryptographic hashes so live 60fps updates never jitter horizontally.

## 4. Component Stylings
- **Buttons:** Flat hardware keycaps (`rounded-md`, `6px`), zero neon/outer glow. Primary uses Signal Vermilion `#E85520` with `#FFFFFF` crisp label and subtle `1px` top highlight; active press uses `transform: scale(0.97)` over `90ms ease-out`.
- **Transfer Rows:** Full-bleed hairline list rows (`border-b` `1px`), never stacked cards-inside-cards. Each active row houses a signature **Work-Stealing Segment Ribbon** (`8px` tall segmented track showing 8–16 discrete byte slices filling live, pulsing amber `#E5A00D` briefly during dynamic bisection steals).
- **Inputs & Command Palette (`Ctrl+K`):** Zero entrance/exit animation on keyboard-invoked command palette (`0ms` crisp instant display per Raycast/Emil craft rule). Label above input, error inline below.
- **Browser Surfaces:** Custom themed thin scrollbars (`6px`), custom Signal Vermilion `::selection`, crisp `2px` Vermilion `:focus-visible` rings.
- **Icons:** `lucide-react` uniform `1.75px` stroke weight + bespoke geometric Kestrel falcon SVG mark. Zero emojis anywhere in UI chrome.

## 5. Layout Principles
- **3-Zone Desktop Instrument Shell:**
  1. **Left Rail (`220px` fixed):** Kestrel wordmark + view navigation (`Transfers`, `LinkGrabber`, `Media Radar`, `Torrents`, `X-Ray & Slicer`, `Telemetry`, `Rules & SDK`) + bottom live status module (`Extension Heartbeat`, `Tunnel Tier`, `Disk Free`).
  2. **Center Workbench (`1fr`):** Precision top toolbar (`38px`–`48px`) with global live throughput readout, Focus/Eco throttle indicator, Theme switch, LAN QR button, `+ New` CTA, filter chips, and high-density transfer list / specialized tool view.
  3. **Right Inspector Drawer (`380px`, collapsible):** Live video/stream preview (`Stream-While-Downloading`), active Worker Bisection telemetry table, Transport/TLS JA3 & Proxy Forensics, Magic-Byte & SHA-256/VT panel, and Media Studio actions.

## 6. Motion & Interaction
- `150ms–200ms cubic-bezier(0.22, 1, 0.36, 1)` for drawers/modals only.
- `0ms` instant feedback on keyboard commands (`Ctrl+K`, selection, pause/resume).
- Smooth `transform`/`opacity` only; honor `prefers-reduced-motion`.

## 7. Anti-Patterns (Banned)
- No emojis in interface chrome or labels.
- No `Inter` font.
- No `#000000` pure black.
- No AI purple/blue neon gradients or glowing box shadows.
- No cards-inside-cards-inside-cards nesting.
- No eyebrow kickers above headings.
- No generic spinning loaders when layout skeletons or progress bars apply.
- No AI marketing copy clichés.
