import { useEffect, useState } from "react";
import { KeyRound, Plus, RefreshCw, Shield, Trash2 } from "lucide-react";
import { api } from "../lib/api";

interface Props {
  settings: Record<string, string>;
  onNotify: (msg: string) => void;
  onSettingsUpdated: () => void;
}

export function RulesPluginsView({ settings, onNotify, onSettingsUpdated }: Props) {
  const [rules, setRules] = useState<{ id: string; name: string; domain_pattern: string; ext_pattern: string; target_subdir: string; filename_template: string }[]>([]);
  const [passwords, setPasswords] = useState<{ id: string; password: string; label: string }[]>([]);
  const [profiles, setProfiles] = useState<{ domain: string; preferred_tier: string; max_connections: number }[]>([]);
  const [plugins, setPlugins] = useState<{ name: string; priority: number; domains: string[]; file: string; error: string | null }[]>([]);

  const [newPwd, setNewPwd] = useState("");
  const [newPwdLabel, setNewPwdLabel] = useState("");
  const [dirtyPrefs, setDirtyPrefs] = useState(false);
  const [vtKey, setVtKey] = useState("");
  const [focusThrottle, setFocusThrottle] = useState(settings.focus_throttle_enabled !== "0");
  const [autoExtract, setAutoExtract] = useState(settings.auto_extract_archives !== "0");
  const [lanEnabled, setLanEnabled] = useState(settings.lan_deck_enabled === "1");
  const [speedLimitMb, setSpeedLimitMb] = useState(() => {
    const bps = Number(settings.global_speed_limit_bps || "0");
    return bps > 0 ? String((bps / (1024 * 1024)).toFixed(1)) : "0";
  });
  const [maxConcurrent, setMaxConcurrent] = useState(settings.max_concurrent_downloads || "4");

  const [showAddRule, setShowAddRule] = useState(false);
  const [ruleName, setRuleName] = useState("");
  const [ruleDomain, setRuleDomain] = useState("*");
  const [ruleExt, setRuleExt] = useState("*");
  const [ruleSubdir, setRuleSubdir] = useState("Downloads");
  const [ruleTemplate, setRuleTemplate] = useState("{filename}");

  useEffect(() => {
    if (dirtyPrefs) return;
    setFocusThrottle(settings.focus_throttle_enabled !== "0");
    setAutoExtract(settings.auto_extract_archives !== "0");
    setLanEnabled(settings.lan_deck_enabled === "1");
    const bps = Number(settings.global_speed_limit_bps || "0");
    setSpeedLimitMb(bps > 0 ? String((bps / (1024 * 1024)).toFixed(1)) : "0");
    setMaxConcurrent(settings.max_concurrent_downloads || "4");
  }, [settings, dirtyPrefs]);

  async function load() {
    const res = await api.getRules();
    setRules(res.rules);
    setPasswords(res.passwords);
    setProfiles(res.domain_profiles);
    setPlugins(res.plugins);
  }

  useEffect(() => {
    load();
  }, []);

  async function saveEnginePrefs() {
    try {
      const mb = Math.max(0, Number.parseFloat(speedLimitMb || "0") || 0);
      const conc = Math.max(1, Math.min(16, Number.parseInt(maxConcurrent || "4", 10) || 4));
      const payload: Record<string, unknown> = {
        focus_throttle_enabled: focusThrottle,
        auto_extract_archives: autoExtract,
        lan_deck_enabled: lanEnabled,
        global_speed_limit_bps: Math.round(mb * 1024 * 1024),
        max_concurrent_downloads: conc,
      };
      if (vtKey.trim()) {
        payload.virustotal_api_key = vtKey.trim();
      }
      await api.updateSettings(payload);
      setDirtyPrefs(false);
      setVtKey("");
      onNotify("Engine preferences saved");
      onSettingsUpdated();
    } catch (e) {
      onNotify(String(e));
    }
  }

  async function handleSaveRule() {
    if (!ruleName.trim()) {
      onNotify("Enter a rule name");
      return;
    }
    try {
      await api.saveRule({
        name: ruleName.trim(),
        domain_pattern: ruleDomain.trim() || "*",
        ext_pattern: ruleExt.trim() || "*",
        target_subdir: ruleSubdir.trim() || "Downloads",
        filename_template: ruleTemplate.trim() || "{filename}",
        enabled: true,
        priority: 100,
      });
      setRuleName("");
      setShowAddRule(false);
      await load();
      onNotify("Routing rule saved");
    } catch (e) {
      onNotify(String(e));
    }
  }

  return (
    <div className="p-6 flex flex-col gap-6 max-w-[1140px]">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {/* Hot-Reload Extractor SDK */}
        <section className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="flex items-center justify-between mb-3">
            <div>
              <h2 className="font-semibold text-[14px]">Hot-Reload Extractor SDK</h2>
              <p className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
                Drop `.py` BaseExtractor modules into `core/extractors/` for instant activation.
              </p>
            </div>
            <button
              type="button"
              onClick={async () => {
                await api.reloadPlugins();
                await load();
                onNotify("Extractors reloaded from disk");
              }}
              className="k-btn h-7 px-2.5"
              style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
            >
              <RefreshCw className="w-3 h-3" /> Reload
            </button>
          </div>
          <div className="divide-y rounded border" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
            {plugins.map((p) => (
              <div key={p.file} className="px-3 py-2 flex items-center justify-between text-[11.5px]" style={{ borderColor: "var(--border-hairline)" }}>
                <div>
                  <span className="mono font-semibold">{p.name}</span>
                  <span className="mono text-[10px] ml-2" style={{ color: "var(--text-muted)" }}>
                    {p.file}
                  </span>
                </div>
                <span className="mono text-[10px]" style={{ color: p.error ? "var(--danger)" : "var(--ok)" }}>
                  {p.error ? p.error : `P${p.priority} · ACTIVE`}
                </span>
              </div>
            ))}
          </div>
        </section>

        {/* Engine Controls & Security */}
        <section className="p-4 rounded-[8px] border flex flex-col gap-3" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="flex items-center gap-2">
            <Shield className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <h2 className="font-semibold text-[14px]">Automation, Security &amp; LAN Preferences</h2>
          </div>

          <label className="flex items-center justify-between text-[12px] cursor-pointer">
            <span>Auto-Throttle during Fullscreen Games / Zoom / Discord calls</span>
            <input type="checkbox" checked={focusThrottle} onChange={(e) => { setDirtyPrefs(true); setFocusThrottle(e.target.checked); }} style={{ accentColor: "var(--accent)" }} />
          </label>
          <label className="flex items-center justify-between text-[12px] cursor-pointer">
            <span>Auto-Extract ZIP / RAR / 7z Archives upon completion</span>
            <input type="checkbox" checked={autoExtract} onChange={(e) => { setDirtyPrefs(true); setAutoExtract(e.target.checked); }} style={{ accentColor: "var(--accent)" }} />
          </label>
          <label className="flex items-center justify-between text-[12px] cursor-pointer">
            <span>Bind LAN Interface (0.0.0.0) for Mobile QR Deck on restart</span>
            <input type="checkbox" checked={lanEnabled} onChange={(e) => { setDirtyPrefs(true); setLanEnabled(e.target.checked); }} style={{ accentColor: "var(--accent)" }} />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
                SPEED LIMIT (MB/S, 0=UNLIMITED)
              </label>
              <input
                type="number"
                min={0}
                step={0.5}
                value={speedLimitMb}
                onChange={(e) => { setDirtyPrefs(true); setSpeedLimitMb(e.target.value); }}
                className="w-full h-8 px-2.5 rounded mono text-[11.5px]"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              />
            </div>
            <div>
              <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
                MAX CONCURRENT QUEUE (1-16)
              </label>
              <input
                type="number"
                min={1}
                max={16}
                step={1}
                value={maxConcurrent}
                onChange={(e) => { setDirtyPrefs(true); setMaxConcurrent(e.target.value); }}
                className="w-full h-8 px-2.5 rounded mono text-[11.5px]"
                style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
              />
            </div>
          </div>

          <div>
            <label className="block mono text-[10px] mb-1" style={{ color: "var(--text-muted)" }}>
              VIRUSTOTAL API KEY (HASH-ONLY VERIFICATION)
            </label>
            <input
              type="password"
              value={vtKey}
              onChange={(e) => { setDirtyPrefs(true); setVtKey(e.target.value); }}
              placeholder={settings.virustotal_configured === "1" ? "Configured (leave blank to keep)" : "Optional VT v3 key..."}
              className="w-full h-8 px-2.5 rounded mono text-[11.5px]"
              style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
            />
          </div>

          <button type="button" onClick={saveEnginePrefs} className="k-btn h-8 px-4 self-end" style={{ background: "var(--accent)", color: "#fff" }}>
            Save Preferences
          </button>
        </section>
      </div>

      {/* Routing Rules */}
      <section className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold text-[14px]">Smart Folder Routing &amp; Naming Rules</h2>
          <button
            type="button"
            onClick={() => setShowAddRule((v) => !v)}
            className="k-btn h-7 px-2.5"
            style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
          >
            <Plus className="w-3 h-3" /> {showAddRule ? "Close" : "Add Rule"}
          </button>
        </div>

        {showAddRule && (
          <div className="mb-3 p-3 rounded border grid grid-cols-2 sm:grid-cols-6 gap-2 items-end" style={{ background: "var(--bg-well)", borderColor: "var(--border-hairline)" }}>
            <div className="sm:col-span-1">
              <label className="block mono text-[9.5px] mb-1" style={{ color: "var(--text-muted)" }}>NAME</label>
              <input value={ruleName} onChange={(e) => setRuleName(e.target.value)} placeholder="Videos" className="w-full h-7 px-2 rounded text-[11px]" style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }} />
            </div>
            <div>
              <label className="block mono text-[9.5px] mb-1" style={{ color: "var(--text-muted)" }}>DOMAIN</label>
              <input value={ruleDomain} onChange={(e) => setRuleDomain(e.target.value)} placeholder="*x.com*" className="w-full h-7 px-2 rounded mono text-[11px]" style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }} />
            </div>
            <div>
              <label className="block mono text-[9.5px] mb-1" style={{ color: "var(--text-muted)" }}>EXT</label>
              <input value={ruleExt} onChange={(e) => setRuleExt(e.target.value)} placeholder="mp4,mkv" className="w-full h-7 px-2 rounded mono text-[11px]" style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }} />
            </div>
            <div>
              <label className="block mono text-[9.5px] mb-1" style={{ color: "var(--text-muted)" }}>SUBDIR</label>
              <input value={ruleSubdir} onChange={(e) => setRuleSubdir(e.target.value)} placeholder="Social" className="w-full h-7 px-2 rounded mono text-[11px]" style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }} />
            </div>
            <div>
              <label className="block mono text-[9.5px] mb-1" style={{ color: "var(--text-muted)" }}>TEMPLATE</label>
              <input value={ruleTemplate} onChange={(e) => setRuleTemplate(e.target.value)} placeholder="{date}_{filename}" className="w-full h-7 px-2 rounded mono text-[11px]" style={{ background: "var(--bg-panel)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }} />
            </div>
            <button
              type="button"
              onClick={handleSaveRule}
              className="k-btn h-7 px-3"
              style={{ background: "var(--accent)", color: "#fff" }}
            >
              Save Rule
            </button>
          </div>
        )}

        <div className="divide-y rounded border" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
          {rules.map((r) => (
            <div key={r.id} className="px-3 py-2 flex items-center justify-between gap-4 text-[11.5px]" style={{ borderColor: "var(--border-hairline)" }}>
              <div className="flex-1 min-w-0">
                <span className="font-semibold">{r.name}</span>
                <span className="mono text-[10.5px] ml-2" style={{ color: "var(--text-secondary)" }}>
                  [{r.domain_pattern}] · ext:{r.ext_pattern} → {r.target_subdir}/{r.filename_template}
                </span>
              </div>
              <button
                type="button"
                onClick={async () => {
                  await api.deleteRule(r.id);
                  load();
                }}
                className="k-btn w-7 h-7"
                style={{ color: "var(--text-muted)" }}
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}
        </div>
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {/* Archive Password Vault */}
        <section className="p-4 rounded-[8px] border flex flex-col gap-3" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <div className="flex items-center gap-2">
            <KeyRound className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <h2 className="font-semibold text-[14px]">Archive Password Vault</h2>
          </div>
          <div className="flex gap-2">
            <input
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              placeholder="Archive password..."
              className="flex-1 h-8 px-2.5 rounded mono text-[11.5px]"
              style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
            />
            <input
              value={newPwdLabel}
              onChange={(e) => setNewPwdLabel(e.target.value)}
              placeholder="Label"
              className="w-28 h-8 px-2.5 rounded text-[11.5px]"
              style={{ background: "var(--bg-well)", border: "1px solid var(--border-hairline)", color: "var(--text-primary)" }}
            />
            <button
              type="button"
              onClick={async () => {
                if (!newPwd) return;
                await api.addPassword(newPwd, newPwdLabel);
                setNewPwd("");
                setNewPwdLabel("");
                load();
              }}
              className="k-btn h-8 px-3"
              style={{ background: "var(--accent)", color: "#fff" }}
            >
              <Plus className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="divide-y rounded border" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
            {passwords.map((p) => (
              <div key={p.id} className="px-3 py-1.5 flex items-center justify-between text-[11.5px] mono" style={{ borderColor: "var(--border-hairline)" }}>
                <span>{p.label || "Vault Entry"} · ••••••••</span>
                <button
                  type="button"
                  onClick={async () => {
                    await api.deletePassword(p.id);
                    load();
                  }}
                  style={{ color: "var(--text-muted)" }}
                >
                  <Trash2 className="w-3 h-3" />
                </button>
              </div>
            ))}
            {passwords.length === 0 && <div className="p-3 text-[11px]" style={{ color: "var(--text-muted)" }}>No stored passwords yet.</div>}
          </div>
        </section>

        {/* Learned Domain Transport Memory */}
        <section className="p-4 rounded-[8px] border" style={{ background: "var(--bg-rail)", borderColor: "var(--border-hairline)" }}>
          <h2 className="font-semibold text-[14px] mb-3">Domain Transport Memory</h2>
          <div className="divide-y rounded border max-h-[200px] overflow-y-auto" style={{ borderColor: "var(--border-hairline)", background: "var(--bg-well)" }}>
            {profiles.map((dp) => (
              <div key={dp.domain} className="px-3 py-2 flex items-center justify-between mono text-[11px]" style={{ borderColor: "var(--border-hairline)" }}>
                <span className="truncate">{dp.domain}</span>
                <span style={{ color: dp.preferred_tier === "BROWSER_VPN_RELAY" ? "var(--ok)" : "var(--accent)" }}>
                  {dp.preferred_tier} ({dp.max_connections}T)
                </span>
              </div>
            ))}
            {profiles.length === 0 && <div className="p-3 text-[11px]" style={{ color: "var(--text-muted)" }}>Learns automatically as transfers complete.</div>}
          </div>
        </section>
      </div>
    </div>
  );
}
