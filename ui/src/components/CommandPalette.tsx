import { useEffect, useRef, useState } from "react";
import { ArrowRight, Command, Pause, Play, Scissors, Terminal, Trash2, Zap } from "lucide-react";

interface Props {
  open: boolean;
  onClose: () => void;
  onQuickDownload: (rawInput: string) => void;
  onOpenSlicerWithUrl: (url: string) => void;
  onPauseAll: () => void;
  onResumeAll: () => void;
  onClearCompleted: () => void;
  onToggleTheme: () => void;
  onOpenQr: () => void;
}

export function CommandPalette({
  open,
  onClose,
  onQuickDownload,
  onOpenSlicerWithUrl,
  onPauseAll,
  onResumeAll,
  onClearCompleted,
  onToggleTheme,
  onOpenQr,
}: Props) {
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      inputRef.current?.focus();
    }
  }, [open]);

  if (!open) return null;

  const trimmed = query.trim();
  const isCurl = trimmed.toLowerCase().startsWith("curl ");
  const isMagnet = trimmed.toLowerCase().startsWith("magnet:");
  const isUrl = /^https?:\/\//i.test(trimmed);

  const actions = [
    ...(isUrl || isMagnet || isCurl
      ? [
          {
            label: isCurl
              ? "Import Copy-as-cURL & Accelerate (16x)"
              : isMagnet
              ? "Add Magnet Torrent (Sequential Stream)"
              : "Download URL Now",
            hint: trimmed.slice(0, 56),
            icon: ArrowRight,
            run: () => {
              onQuickDownload(trimmed);
              onClose();
            },
          },
          ...(isUrl
            ? [
                {
                  label: "Open in Zero-Download Video Slicer / ZIP X-Ray",
                  hint: "Inspect timeline or archive tree first",
                  icon: Scissors,
                  run: () => {
                    onOpenSlicerWithUrl(trimmed);
                    onClose();
                  },
                },
              ]
            : []),
        ]
      : []),
    {
      label: "Pause All Active Transfers",
      hint: "Preserve exact segment byte cursors",
      icon: Pause,
      run: () => {
        onPauseAll();
        onClose();
      },
    },
    {
      label: "Resume All Paused Transfers",
      hint: "Continue zero-merge segments",
      icon: Play,
      run: () => {
        onResumeAll();
        onClose();
      },
    },
    {
      label: "Clear Completed Transfers",
      hint: "Remove finished items from list (keeps files on disk)",
      icon: Trash2,
      run: () => {
        onClearCompleted();
        onClose();
      },
    },
    {
      label: "Toggle Obsidian Carbon / Studio Paper Theme",
      hint: "Switch instrument lighting",
      icon: Zap,
      run: () => {
        onToggleTheme();
        onClose();
      },
    },
    {
      label: "Show LAN QR Mobile Deck",
      hint: "Pair phone over local Wi-Fi",
      icon: Terminal,
      run: () => {
        onOpenQr();
        onClose();
      },
    },
  ];

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[14vh]"
      style={{ background: "rgba(8, 9, 11, 0.72)" }}
      onClick={onClose}
    >
      <div
        className="w-full max-w-[580px] rounded-[8px] overflow-hidden shadow-2xl"
        style={{ background: "var(--bg-rail)", border: "1px solid var(--border-strong)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 px-4 h-12 border-b" style={{ borderColor: "var(--border-hairline)" }}>
          <Command className="w-4 h-4 shrink-0" style={{ color: "var(--accent)" }} />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "Enter" && actions[0]) actions[0].run();
            }}
            placeholder="Paste URL, Magnet, Copy-as-cURL, or type a command..."
            className="w-full bg-transparent border-none outline-none text-[13.5px]"
            style={{ color: "var(--text-primary)" }}
          />
          <span className="mono text-[10px]" style={{ color: "var(--text-muted)" }}>
            ESC
          </span>
        </div>

        <div className="p-2 flex flex-col gap-0.5 max-h-[340px] overflow-y-auto">
          {actions.map((act, idx) => {
            const Icon = act.icon;
            return (
              <button
                key={idx}
                type="button"
                onClick={act.run}
                className="k-btn w-full justify-between px-3 py-2.5 text-left hover:bg-[var(--bg-hover)]"
                style={{ background: idx === 0 ? "var(--bg-panel)" : "transparent", color: "var(--text-primary)" }}
              >
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon className="w-4 h-4 shrink-0" style={{ color: idx === 0 ? "var(--accent)" : "var(--text-secondary)" }} />
                  <span className="truncate font-medium">{act.label}</span>
                </span>
                <span className="mono text-[10px] truncate max-w-[200px]" style={{ color: "var(--text-muted)" }}>
                  {act.hint}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
