import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Clock,
  ExternalLink,
  HardDrive,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  Shield,
  Sliders,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import type {
  ApiKeyEntry,
  ModelDescriptor,
  ProviderDescriptor,
  StorageStats,
  UsageDashboard,
  UserSettings,
} from "../types/nexus";

interface SettingsPageProps {
  providers: ProviderDescriptor[];
  models: ModelDescriptor[];
  settings: UserSettings;
  onSettingsUpdated: (s: UserSettings) => void;
  onKeysChanged: () => Promise<void>;
}

const STATUS_BADGE: Record<string, string> = {
  valid: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  invalid: "bg-rose-500/15 text-rose-400 border-rose-500/30",
  quota_exhausted: "bg-amber-500/15 text-amber-400 border-amber-500/30",
  rate_limited: "bg-orange-500/15 text-orange-400 border-orange-500/30",
  permission_denied: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  provider_unavailable: "bg-slate-200 dark:bg-slate-500/20 text-slate-700 dark:text-slate-300 border-slate-300 dark:border-slate-500/30",
  awaiting_validation: "bg-blue-500/15 text-blue-400 border-blue-500/30",
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function SettingsPage({
  providers,
  models,
  settings,
  onSettingsUpdated,
  onKeysChanged,
}: SettingsPageProps) {
  const [subTab, setSubTab] = useState<"keys" | "usage" | "preferences">("keys");
  const [keys, setKeys] = useState<ApiKeyEntry[]>([]);
  const [usage, setUsage] = useState<UsageDashboard | null>(null);
  const [storage, setStorage] = useState<StorageStats | null>(null);
  const [loading, setLoading] = useState(true);

  // Add key form state
  const [newProvider, setNewProvider] = useState("gemini");
  const [newLabel, setNewLabel] = useState("");
  const [newKey, setNewKey] = useState("");
  const [newBaseUrl, setNewBaseUrl] = useState("");
  const [newPriority, setNewPriority] = useState(1);
  const [validatingCandidate, setValidatingCandidate] = useState(false);
  const [savingKey, setSavingKey] = useState(false);
  const [formBanner, setFormBanner] = useState<{ ok: boolean; text: string } | null>(null);
  const [busyKeyId, setBusyKeyId] = useState<string | null>(null);
  const [confirmDeleteKeyId, setConfirmDeleteKeyId] = useState<string | null>(null);
  const [replaceKeyId, setReplaceKeyId] = useState<string | null>(null);
  const [replaceValue, setReplaceValue] = useState("");

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [kRes, uRes, sRes] = await Promise.all([
        api.getKeys(),
        api.getUsage(),
        api.getStorage(),
      ]);
      setKeys(kRes.keys);
      setUsage(uRes);
      setStorage(sRes);
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to load key manager telemetry.",
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  // Tick down active cooldown timers locally only while any key is cooling down
  useEffect(() => {
    if (!usage?.keys.some((k) => k.cooldown_seconds_remaining > 0)) return;
    const timer = setInterval(() => {
      setUsage((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          keys: prev.keys.map((k) => ({
            ...k,
            cooldown_seconds_remaining: Math.max(0, k.cooldown_seconds_remaining - 1),
          })),
        };
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [usage?.keys]);

  const selectedProvDesc = providers.find((p) => p.id === newProvider);

  const handleValidateCandidate = async () => {
    if (!newKey.trim()) return;
    setValidatingCandidate(true);
    setFormBanner(null);
    try {
      const res = await api.validateCandidateKey({
        provider: newProvider,
        api_key: newKey,
        base_url: selectedProvDesc?.supports_custom_base_url ? newBaseUrl || null : null,
      });
      setFormBanner({
        ok: res.status === "valid",
        text: `Live Validation [${res.status.toUpperCase()}]: ${res.detail}`,
      });
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Validation check failed.",
      });
    } finally {
      setValidatingCandidate(false);
    }
  };

  const handleAddKey = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingKey(true);
    setFormBanner(null);
    try {
      const res = await api.addKey({
        provider: newProvider,
        label: newLabel.trim() || `${selectedProvDesc?.display_name || newProvider} Key`,
        api_key: newKey,
        priority: newPriority,
        base_url: selectedProvDesc?.supports_custom_base_url ? newBaseUrl || null : null,
        validate_now: true,
      });
      setNewKey("");
      setNewLabel("");
      setFormBanner({
        ok: res.key.status === "valid",
        text:
          res.key.status === "valid"
            ? `Saved & verified '${res.key.label}' (${res.key.masked_key}). Key pool active immediately.`
            : `Saved '${res.key.label}' with status '${res.key.status}': ${res.key.status_detail || ""}`,
      });
      await loadAll();
      await onKeysChanged();
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to save key.",
      });
    } finally {
      setSavingKey(false);
    }
  };

  const handleValidateSaved = async (keyId: string) => {
    setBusyKeyId(keyId);
    try {
      const res = await api.validateSavedKey(keyId);
      setFormBanner({
        ok: res.validation.status === "valid",
        text: `${res.key.label}: ${res.validation.detail}`,
      });
      await loadAll();
      await onKeysChanged();
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Key validation failed.",
      });
    } finally {
      setBusyKeyId(null);
    }
  };

  const handleToggleEnabled = async (k: ApiKeyEntry) => {
    setBusyKeyId(k.id);
    try {
      await api.updateKey(k.id, { is_enabled: !k.is_enabled });
      await loadAll();
      await onKeysChanged();
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to update key state.",
      });
    } finally {
      setBusyKeyId(null);
    }
  };

  const handlePriorityChange = async (k: ApiKeyEntry, delta: number) => {
    setBusyKeyId(k.id);
    try {
      await api.updateKey(k.id, { priority: Math.max(1, k.priority + delta) });
      await loadAll();
      await onKeysChanged();
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to update key priority.",
      });
    } finally {
      setBusyKeyId(null);
    }
  };

  const handleDeleteKey = async (k: ApiKeyEntry) => {
    setBusyKeyId(k.id);
    try {
      const res = await api.deleteKey(k.id);
      setConfirmDeleteKeyId(null);
      setFormBanner({ ok: true, text: res.revocation_guidance });
      await loadAll();
      await onKeysChanged();
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to delete key.",
      });
    } finally {
      setBusyKeyId(null);
    }
  };

  const handleReplaceSubmit = async (keyId: string) => {
    if (!replaceValue.trim()) return;
    setBusyKeyId(keyId);
    try {
      await api.updateKey(keyId, { api_key: replaceValue.trim(), validate_now: true });
      setReplaceKeyId(null);
      setReplaceValue("");
      setFormBanner({ ok: true, text: "Key secret updated and validated." });
      await loadAll();
      await onKeysChanged();
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to replace key.",
      });
    } finally {
      setBusyKeyId(null);
    }
  };

  const handlePreferenceUpdate = async (patch: Partial<UserSettings>) => {
    try {
      const res = await api.updateSettings(patch);
      onSettingsUpdated(res.settings);
    } catch (err) {
      setFormBanner({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to save preference.",
      });
    }
  };

  const chatModels = models.filter((m) => m.supports_text_chat);
  const imageModels = models.filter((m) => m.supports_image_generation || m.supports_image_edit);

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="max-w-6xl mx-auto space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl sm:text-2xl font-bold flex items-center gap-2">
              <KeyRound className="w-5 h-5 text-blue-400" />
              Settings, API Key Manager & Usage Dashboard
            </h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Multi-key Fernet encrypted vault (DPAPI/Master-Key protected), priority failover, and honest usage telemetry.
            </p>
          </div>
          <div className="flex items-center gap-1.5 bg-slate-200/70 dark:bg-[#0B1222] p-1 rounded-xl">
            {(
              [
                ["keys", "API Key Manager", KeyRound],
                ["usage", "Usage Dashboard", Activity],
                ["preferences", "Preferences & Storage", Sliders],
              ] as const
            ).map(([id, label, Icon]) => (
              <button
                key={id}
                type="button"
                onClick={() => setSubTab(id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 ${
                  subTab === id
                    ? "bg-blue-600 text-white"
                    : "text-slate-600 dark:text-slate-300 hover:bg-slate-300/40 dark:hover:bg-slate-800"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {label}
              </button>
            ))}
          </div>
        </div>

        {/* SUB-TAB 1: API KEY MANAGER */}
        {subTab === "keys" && (
          <div className="space-y-6">
            {/* Add Key Panel */}
            <form onSubmit={handleAddKey} className="glass-panel rounded-2xl p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold flex items-center gap-2">
                  <Plus className="w-4 h-4 text-cyan-400" />
                  Add Provider API Key
                </h2>
                <span className="text-[11px] text-emerald-400 inline-flex items-center gap-1">
                  <Shield className="w-3.5 h-3.5" />
                  Stored only in encrypted backend vault (never SQLite or localStorage)
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
                <div>
                  <label className="block text-xs font-medium mb-1">Provider</label>
                  <select
                    value={newProvider}
                    onChange={(e) => setNewProvider(e.target.value)}
                    className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                  >
                    {providers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.display_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium mb-1">Custom Key Name</label>
                  <input
                    type="text"
                    required
                    value={newLabel}
                    onChange={(e) => setNewLabel(e.target.value)}
                    placeholder="e.g. Gemini Key 1"
                    className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium mb-1">Priority (1 = First)</label>
                  <input
                    type="number"
                    min={1}
                    max={999}
                    value={newPriority}
                    onChange={(e) => setNewPriority(Number(e.target.value) || 1)}
                    className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium mb-1">
                    API Key ({selectedProvDesc?.key_prefix_hint || "Secret"})
                  </label>
                  <input
                    type="password"
                    required
                    autoComplete="off"
                    value={newKey}
                    onChange={(e) => setNewKey(e.target.value)}
                    placeholder="Paste API key..."
                    className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs font-mono"
                  />
                </div>
              </div>

              {selectedProvDesc?.supports_custom_base_url && (
                <div>
                  <label className="block text-xs font-medium mb-1">Compatible Base URL (HTTPS)</label>
                  <input
                    type="url"
                    required
                    value={newBaseUrl}
                    onChange={(e) => setNewBaseUrl(e.target.value)}
                    placeholder="https://openrouter.ai/api/v1"
                    className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                  />
                </div>
              )}

              {selectedProvDesc && (
                <div className="rounded-xl bg-slate-100/70 dark:bg-[#060913]/70 border border-slate-200 dark:border-slate-800 p-2.5 text-[11px] text-slate-400 flex flex-wrap items-center justify-between gap-2">
                  <span>
                    <strong>Billing Info:</strong> {selectedProvDesc.free_tier_summary} {selectedProvDesc.paid_only_summary}
                  </span>
                  <a
                    href={selectedProvDesc.revocation_url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="text-blue-400 hover:underline inline-flex items-center gap-1 shrink-0"
                  >
                    Manage / Revoke Console <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
              )}

              {formBanner && (
                <div
                  className={`flex items-start gap-2 rounded-xl p-3 text-xs border ${
                    formBanner.ok
                      ? "bg-emerald-500/10 border-emerald-500/40 text-emerald-300"
                      : "bg-rose-500/10 border-rose-500/40 text-rose-300"
                  }`}
                >
                  {formBanner.ok ? (
                    <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
                  ) : (
                    <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                  )}
                  <span>{formBanner.text}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={validatingCandidate || !newKey.trim()}
                  onClick={handleValidateCandidate}
                  className="px-3.5 py-2 rounded-xl text-xs font-medium border border-cyan-500/40 text-cyan-300 bg-cyan-500/10 hover:bg-cyan-500/20 inline-flex items-center gap-1.5 disabled:opacity-50"
                >
                  {validatingCandidate && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  VALIDATE
                </button>
                <button
                  type="submit"
                  disabled={savingKey || !newKey.trim()}
                  className="nexus-gradient-btn px-4 py-2 rounded-xl text-xs font-semibold inline-flex items-center gap-1.5 disabled:opacity-50"
                >
                  {savingKey && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  Validate & Save to Vault
                </button>
              </div>
            </form>

            {/* Saved Multi-Key Table */}
            <div className="glass-panel rounded-2xl p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">Saved API Keys ({keys.length})</h2>
                <button
                  type="button"
                  onClick={loadAll}
                  className="text-xs text-slate-400 hover:text-slate-200 inline-flex items-center gap-1"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  Refresh
                </button>
              </div>

              {loading ? (
                <div className="py-10 flex justify-center">
                  <Loader2 className="w-5 h-5 animate-spin text-blue-400" />
                </div>
              ) : keys.length === 0 ? (
                <p className="text-xs text-slate-400 py-8 text-center">
                  No API keys saved yet. Add your Gemini, OpenAI, Hugging Face, or compatible keys above.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {keys.map((k) => {
                    const provDesc = providers.find((p) => p.id === k.provider);
                    return (
                      <div
                        key={k.id}
                        className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-100/60 dark:bg-[#060913]/80 p-3.5 space-y-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-semibold text-sm">{k.label}</span>
                            <span className="px-2 py-0.5 rounded-md text-[10px] uppercase font-semibold bg-slate-200 dark:bg-slate-700/60 text-slate-700 dark:text-slate-200">
                              {k.provider}
                            </span>
                            <span className="font-mono text-xs text-slate-400">{k.masked_key}</span>
                            <span
                              className={`px-2 py-0.5 rounded-full text-[10px] border font-medium ${
                                STATUS_BADGE[k.status] || STATUS_BADGE.awaiting_validation
                              }`}
                            >
                              {k.status.replace(/_/g, " ")}
                            </span>
                            {!k.is_enabled && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] bg-slate-600/30 text-slate-400">
                                Disabled
                              </span>
                            )}
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5 text-xs">
                            <span className="text-[11px] text-slate-400 mr-1">
                              Priority #{k.priority}
                            </span>
                            <button
                              type="button"
                              onClick={() => handlePriorityChange(k, -1)}
                              className="px-1.5 py-1 rounded bg-slate-200 dark:bg-slate-800 hover:bg-slate-700 text-[10px]"
                              title="Increase priority"
                            >
                              ↑
                            </button>
                            <button
                              type="button"
                              onClick={() => handlePriorityChange(k, 1)}
                              className="px-1.5 py-1 rounded bg-slate-200 dark:bg-slate-800 hover:bg-slate-700 text-[10px]"
                              title="Decrease priority"
                            >
                              ↓
                            </button>
                            <button
                              type="button"
                              disabled={busyKeyId === k.id}
                              onClick={() => handleValidateSaved(k.id)}
                              className="px-2.5 py-1 rounded-lg bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 hover:bg-cyan-500/25 text-[11px]"
                            >
                              {busyKeyId === k.id ? "..." : "Validate"}
                            </button>
                            <button
                              type="button"
                              disabled={busyKeyId === k.id}
                              onClick={() => handleToggleEnabled(k)}
                              className="px-2.5 py-1 rounded-lg border border-slate-600 hover:bg-slate-800 text-[11px]"
                            >
                              {k.is_enabled ? "Disable" : "Enable"}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setReplaceKeyId(replaceKeyId === k.id ? null : k.id);
                                setReplaceValue("");
                              }}
                              className="px-2.5 py-1 rounded-lg border border-slate-600 hover:bg-slate-800 text-[11px]"
                            >
                              Replace
                            </button>
                            {confirmDeleteKeyId === k.id ? (
                              <span className="inline-flex items-center gap-1 ml-1">
                                <button
                                  type="button"
                                  disabled={busyKeyId === k.id}
                                  onClick={() => handleDeleteKey(k)}
                                  className="px-2 py-1 rounded bg-rose-600 text-white text-[10px] font-medium"
                                >
                                  Confirm
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmDeleteKeyId(null)}
                                  className="px-2 py-1 rounded border border-slate-600 text-[10px]"
                                >
                                  Cancel
                                </button>
                              </span>
                            ) : (
                              <button
                                type="button"
                                disabled={busyKeyId === k.id}
                                onClick={() => setConfirmDeleteKeyId(k.id)}
                                className="p-1.5 rounded-lg text-rose-400 hover:bg-rose-500/20"
                                title="Delete key"
                                aria-label={`Delete ${k.label}`}
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                          <span>{k.status_detail || "No validation detail yet."}</span>
                          <div className="flex flex-wrap items-center gap-3">
                            <span>Models: {k.accessible_models_count}</span>
                            <span>Local Reqs: {k.local_request_count}</span>
                            <span>
                              Validated:{" "}
                              {k.last_validated_at
                                ? new Date(k.last_validated_at).toLocaleString()
                                : "Never"}
                            </span>
                            {provDesc && (
                              <a
                                href={provDesc.revocation_url}
                                target="_blank"
                                rel="noreferrer noopener"
                                className="text-blue-400 hover:underline"
                              >
                                Revoke URL
                              </a>
                            )}
                          </div>
                        </div>

                        {replaceKeyId === k.id && (
                          <div className="flex items-center gap-2 pt-2 border-t border-slate-200 dark:border-slate-800">
                            <input
                              type="password"
                              value={replaceValue}
                              onChange={(e) => setReplaceValue(e.target.value)}
                              placeholder="Paste replacement key..."
                              className="flex-1 rounded-lg bg-white dark:bg-[#0B1222] border border-slate-300 dark:border-slate-700 px-3 py-1.5 text-xs font-mono"
                            />
                            <button
                              type="button"
                              onClick={() => handleReplaceSubmit(k.id)}
                              className="nexus-gradient-btn px-3 py-1.5 rounded-lg text-xs font-medium"
                            >
                              Save & Revalidate
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        {/* SUB-TAB 2: USAGE DASHBOARD */}
        {subTab === "usage" && usage && (
          <div className="space-y-6">
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
              {[
                ["Total Keys", usage.key_pool_summary.total_keys, "text-slate-900 dark:text-slate-100"],
                ["Valid Keys", usage.key_pool_summary.valid_keys, "text-emerald-400"],
                ["Invalid Keys", usage.key_pool_summary.invalid_keys, "text-rose-400"],
                ["Cooling Down", usage.key_pool_summary.cooling_down_keys, "text-orange-400"],
                ["Quota Exhausted", usage.key_pool_summary.quota_exhausted_keys, "text-amber-400"],
              ].map(([label, val, cls]) => (
                <div key={String(label)} className="glass-panel rounded-2xl p-4">
                  <div className="text-[11px] text-slate-400">{label}</div>
                  <div className={`text-2xl font-bold mt-1 ${cls}`}>{val}</div>
                </div>
              ))}
            </div>

            {/* Official Provider-Reported vs Locally Counted Split */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="glass-panel rounded-2xl p-4 space-y-2">
                <h3 className="text-sm font-semibold text-emerald-400">
                  Provider-Reported Usage (Official Response Telemetry)
                </h3>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div>Requests w/ official usage: <strong>{usage.usage_breakdown.provider_reported.requests}</strong></div>
                  <div>Images reported: <strong>{usage.usage_breakdown.provider_reported.images}</strong></div>
                  <div>Input tokens: <strong>{usage.usage_breakdown.provider_reported.input_tokens.toLocaleString()}</strong></div>
                  <div>Output tokens: <strong>{usage.usage_breakdown.provider_reported.output_tokens.toLocaleString()}</strong></div>
                </div>
              </div>

              <div className="glass-panel rounded-2xl p-4 space-y-2">
                <h3 className="text-sm font-semibold text-cyan-400">
                  Locally Counted & Estimated Usage (NEXUS Tracker)
                </h3>
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div>Estimated requests: <strong>{usage.usage_breakdown.local_estimate.requests}</strong></div>
                  <div>Images generated: <strong>{usage.usage_breakdown.local_estimate.images}</strong></div>
                  <div>
                    Est. total spend:{" "}
                    <strong>
                      $
                      {(
                        usage.usage_breakdown.provider_reported.estimated_cost_usd +
                        usage.usage_breakdown.local_estimate.estimated_cost_usd
                      ).toFixed(4)}
                    </strong>
                  </div>
                </div>
                <p className="text-[11px] text-slate-400">{usage.usage_breakdown.note}</p>
              </div>
            </div>

            {/* Per-Key Breakdown */}
            <div className="glass-panel rounded-2xl overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-400">
                  <tr>
                    <th className="p-3">Key</th>
                    <th className="p-3">Status</th>
                    <th className="p-3">Last Validated</th>
                    <th className="p-3">Local Requests (OK/Err)</th>
                    <th className="p-3">Provider Tokens (In/Out)</th>
                    <th className="p-3">Images</th>
                    <th className="p-3">Est. Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {usage.keys.map((k) => (
                    <tr key={k.id}>
                      <td className="p-3">
                        <div className="font-semibold">{k.label}</div>
                        <div className="text-[10px] font-mono text-slate-400">
                          {k.provider} · {k.masked_key}
                        </div>
                      </td>
                      <td className="p-3">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] border ${STATUS_BADGE[k.status] || ""}`}>
                          {k.status.replace(/_/g, " ")}
                        </span>
                        {k.cooldown_seconds_remaining > 0 && (
                          <div className="text-[10px] text-orange-400 mt-1 inline-flex items-center gap-1">
                            <Clock className="w-3 h-3" /> {k.cooldown_seconds_remaining}s
                          </div>
                        )}
                      </td>
                      <td className="p-3 text-[11px] text-slate-400">
                        {k.last_validated_at ? new Date(k.last_validated_at).toLocaleString() : "Never"}
                      </td>
                      <td className="p-3">
                        {k.local_counts.requests} ({k.local_counts.successes}/{k.local_counts.errors})
                      </td>
                      <td className="p-3 font-mono">
                        {k.provider_reported.input_tokens} / {k.provider_reported.output_tokens}
                      </td>
                      <td className="p-3">{k.local_counts.images_generated}</td>
                      <td className="p-3 font-mono">${k.local_counts.estimated_cost_usd.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* SUB-TAB 3: PREFERENCES & STORAGE */}
        {subTab === "preferences" && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="glass-panel rounded-2xl p-5 space-y-4">
              <h2 className="text-sm font-semibold">Model Defaults & Safety Preferences</h2>

              <div>
                <label className="block text-xs font-medium mb-1">
                  Default Chat Model (Free-Tier First Recommended)
                </label>
                <select
                  value={`${settings.default_chat_provider}::${settings.default_chat_model}`}
                  onChange={(e) => {
                    const [p, ...rest] = e.target.value.split("::");
                    handlePreferenceUpdate({
                      default_chat_provider: p,
                      default_chat_model: rest.join("::"),
                    });
                  }}
                  className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                >
                  {chatModels.map((m) => (
                    <option key={`${m.provider}::${m.id}`} value={`${m.provider}::${m.id}`}>
                      {m.provider} · {m.display_name} ({m.billing_tier.replace(/_/g, " ")})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium mb-1">Default Image Studio Model</label>
                <select
                  value={`${settings.default_image_provider}::${settings.default_image_model}`}
                  onChange={(e) => {
                    const [p, ...rest] = e.target.value.split("::");
                    handlePreferenceUpdate({
                      default_image_provider: p,
                      default_image_model: rest.join("::"),
                    });
                  }}
                  className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                >
                  {imageModels.map((m) => (
                    <option key={`${m.provider}::${m.id}`} value={`${m.provider}::${m.id}`}>
                      {m.provider} · {m.display_name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-2.5 pt-2 text-xs">
                <label className="flex items-center justify-between cursor-pointer">
                  <span>Stream chat responses (SSE)</span>
                  <input
                    type="checkbox"
                    checked={settings.stream_responses}
                    onChange={(e) => handlePreferenceUpdate({ stream_responses: e.target.checked })}
                  />
                </label>
                <label className="flex items-center justify-between cursor-pointer">
                  <span>Smart intent auto-routing</span>
                  <input
                    type="checkbox"
                    checked={settings.smart_routing}
                    onChange={(e) => handlePreferenceUpdate({ smart_routing: e.target.checked })}
                  />
                </label>
                <label className="flex items-center justify-between cursor-pointer">
                  <span>Cost & quota warning before paid image generation</span>
                  <input
                    type="checkbox"
                    checked={settings.warn_before_paid_generation}
                    onChange={(e) =>
                      handlePreferenceUpdate({ warn_before_paid_generation: e.target.checked })
                    }
                  />
                </label>
              </div>
            </div>

            {storage && (
              <div className="glass-panel rounded-2xl p-5 space-y-4">
                <h2 className="text-sm font-semibold flex items-center gap-2">
                  <HardDrive className="w-4 h-4 text-violet-400" />
                  Local Storage Management
                </h2>
                <div className="space-y-2 text-xs">
                  <div className="flex justify-between">
                    <span className="text-slate-400">Uploaded Photos ({storage.uploaded_count})</span>
                    <span className="font-mono">{formatBytes(storage.uploads_bytes)}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-400">Generated Images ({storage.generated_count})</span>
                    <span className="font-mono">{formatBytes(storage.generated_bytes)}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-400">WebP Gallery Thumbnails</span>
                    <span className="font-mono">{formatBytes(storage.thumbs_bytes)}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-400">SQLite Database (nexus.db)</span>
                    <span className="font-mono">{formatBytes(storage.database_bytes)}</span>
                  </div>
                  <div className="flex justify-between pt-2 border-t border-slate-300 dark:border-slate-700 font-semibold">
                    <span>Total Local Footprint</span>
                    <span className="font-mono text-cyan-400">{formatBytes(storage.total_bytes)}</span>
                  </div>
                </div>
                <p className="text-[11px] text-slate-400">
                  Manage and delete individual uploaded or generated assets directly from My Gallery.
                </p>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
