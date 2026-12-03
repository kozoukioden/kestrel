import { useEffect, useState } from "react";
import { RefreshCw, Smartphone, X } from "lucide-react";
import { api } from "../lib/api";

interface Props {
  open: boolean;
  onClose: () => void;
}

export function LanQrModal({ open, onClose }: Props) {
  const [qrData, setQrData] = useState<{ url: string; svg: string; lan_ip: string } | null>(null);

  async function load(rotate = false) {
    try {
      const res = await api.getMobileQr(rotate);
      setQrData(res);
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    if (open) load(false);
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(8, 9, 11, 0.76)" }}
      onClick={onClose}
    >
      <div
        className="w-full max-w-[400px] rounded-[8px] overflow-hidden shadow-2xl"
        style={{ background: "var(--bg-rail)", border: "1px solid var(--border-strong)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 h-12 flex items-center justify-between border-b" style={{ borderColor: "var(--border-hairline)" }}>
          <span className="flex items-center gap-2 font-semibold text-[13.5px]">
            <Smartphone className="w-4 h-4" style={{ color: "var(--accent)" }} />
            LAN QR Mobile Deck
          </span>
          <button type="button" onClick={onClose} className="k-btn w-7 h-7" style={{ background: "var(--bg-well)", color: "var(--text-secondary)" }}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>

        <div className="p-5 flex flex-col items-center gap-4 text-center">
          <p className="text-[12px]" style={{ color: "var(--text-secondary)" }}>
            Scan with your phone on the same Wi-Fi to push X/TikTok/YouTube links directly to Kestrel or pull finished files wirelessly.
          </p>

          {qrData ? (
            <>
              <div
                className="p-3 rounded-[8px] bg-white border"
                style={{ borderColor: "var(--border-strong)" }}
                dangerouslySetInnerHTML={{ __html: qrData.svg }}
              />
              <div className="w-full p-2 rounded mono text-[10.5px] break-all select-all" style={{ background: "var(--bg-well)", color: "var(--text-secondary)" }}>
                {qrData.url}
              </div>
              <button
                type="button"
                onClick={() => load(true)}
                className="k-btn h-8 px-3.5"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              >
                <RefreshCw className="w-3.5 h-3.5" /> Rotate Pairing Token
              </button>
            </>
          ) : (
            <div className="py-12 mono text-[11px]" style={{ color: "var(--text-muted)" }}>
              Generating vector QR matrix...
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
