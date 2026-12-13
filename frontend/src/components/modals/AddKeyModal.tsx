import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, KeyRound, Loader2, ShieldAlert, X } from "lucide-react";
import { api } from "../../api/client";
import type { ProviderDescriptor } from "../../types/nexus";

interface AddKeyModalProps {
  open: boolean;
  providers: ProviderDescriptor[];
  defaultProvider?: string;
  exhaustedNotice?: string | null;
  onClose: () => void;
  onAddedAndReady: (canRetry: boolean) => void;
}

export function AddKeyModal({
  open,
  providers,
  defaultProvider = "gemini",
  exhaustedNotice,
  onClose,
  onAddedAndReady,
}: AddKeyModalProps) {
  const [provider, setProvider] = useState(defaultProvider);
  const [label, setLabel] = useState("New API Key");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [priority, setPriority] = useState(1);
  const [submitting, setSubmitting] = useState(false);
  const [resultMsg, setResultMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    if (open) {
      setProvider(defaultProvider || "gemini");
      setApiKey("");
      setResultMsg(null);
    }
  }, [open, defaultProvider]);

  if (!open) return null;

  const selectedProvider = providers.find((p) => p.id === provider);

  const handleSaveAndValidate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setResultMsg(null);
    try {
      const res = await api.addKey({
        provider,
        label: label.trim() || `${provider} Key`,
        api_key: apiKey,
        priority,
        base_url: selectedProvider?.supports_custom_base_url ? baseUrl.trim() || null : null,
        validate_now: true,
      });
      const isValid = res.key.status === "valid";
      setResultMsg({
        ok: isValid,
        text: isValid
          ? `Validated & saved (${res.key.masked_key}). Key pool refreshed — no restart needed.`
          : `Saved with status '${res.key.status}': ${res.key.status_detail || "Validation failed."}`,
      });
      setApiKey("");
      if (isValid) {
        onAddedAndReady(true);
      }
    } catch (err) {
      setResultMsg({
        ok: false,
        text: err instanceof Error ? err.message : "Failed to save key.",
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="glass-panel w-full max-w-lg rounded-2xl p-6 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-xl bg-blue-500/15 text-blue-400">
              <KeyRound className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-lg font-semibold">Add New API Key</h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Encrypted in backend Fernet vault & validated live with provider.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800/50"
            aria-label="Close modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {exhaustedNotice && (
          <div className="flex items-start gap-2.5 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
            <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
            <div>
              <p className="font-medium">{exhaustedNotice}</p>
              <p className="mt-1 opacity-85">
                Note: Keys from the same account/organization often share quotas. Add an authorized key from an active quota tier to continue.
              </p>
            </div>
          </div>
        )}

        <form onSubmit={handleSaveAndValidate} className="space-y-3.5">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium mb-1">Provider</label>
              <select
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm"
              >
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Priority (1 = Highest)</label>
              <input
                type="number"
                min={1}
                max={999}
                value={priority}
                onChange={(e) => setPriority(Number(e.target.value) || 1)}
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium mb-1">Custom Key Name</label>
            <input
              type="text"
              required
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="e.g. Gemini Key 2 (Personal Billing)"
              className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm"
            />
          </div>

          {selectedProvider?.supports_custom_base_url && (
            <div>
              <label className="block text-xs font-medium mb-1">Compatible Base URL (HTTPS)</label>
              <input
                type="url"
                required
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://openrouter.ai/api/v1"
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm"
              />
            </div>
          )}

          <div>
            <label className="block text-xs font-medium mb-1">
              API Key ({selectedProvider?.key_prefix_hint || "Secret"})
            </label>
            <input
              type="password"
              required
              autoComplete="off"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={`Paste ${selectedProvider?.display_name || "provider"} key...`}
              className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-sm font-mono"
            />
          </div>

          {resultMsg && (
            <div
              className={`flex items-start gap-2 rounded-xl p-3 text-xs border ${
                resultMsg.ok
                  ? "bg-emerald-500/10 border-emerald-500/40 text-emerald-300"
                  : "bg-rose-500/10 border-rose-500/40 text-rose-300"
              }`}
            >
              {resultMsg.ok ? <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" /> : <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />}
              <span>{resultMsg.text}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl text-sm border border-slate-300 dark:border-slate-700 hover:bg-slate-200/40 dark:hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || !apiKey.trim()}
              className="nexus-gradient-btn px-4 py-2 rounded-xl text-sm font-medium flex items-center gap-2 disabled:opacity-50"
            >
              {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
              Validate & Save Key
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
