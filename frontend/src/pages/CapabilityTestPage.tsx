import { useEffect, useState } from "react";
import { CheckCircle2, FlaskConical, Loader2, Play, Upload, XCircle } from "lucide-react";
import { ApiError, api } from "../api/client";
import type { GalleryItem, ModelDescriptor, ProviderDescriptor } from "../types/nexus";

interface CapabilityTestPageProps {
  providers: ProviderDescriptor[];
  models: ModelDescriptor[];
  onImageCreated: () => void;
}

export function CapabilityTestPage({ providers, models, onImageCreated }: CapabilityTestPageProps) {
  const [provider, setProvider] = useState(providers[0]?.id || "gemini");
  const [modelId, setModelId] = useState("");
  const [testType, setTestType] = useState<"auth" | "text_chat" | "image_generate" | "image_edit">("auth");
  const [prompt, setPrompt] = useState("A glowing crystal prism resting on dark volcanic stone, studio lighting");
  const [uploads, setUploads] = useState<GalleryItem[]>([]);
  const [sourceUploadId, setSourceUploadId] = useState("");
  const [uploadConsentChecked, setUploadConsentChecked] = useState(false);
  const [confirmPaid, setConfirmPaid] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [errorText, setErrorText] = useState<string | null>(null);

  const provModels = models.filter((m) => {
    if (m.provider !== provider) return false;
    if (testType === "text_chat") return m.supports_text_chat;
    if (testType === "image_generate") return m.supports_image_generation;
    if (testType === "image_edit") return m.supports_image_edit;
    return true;
  });

  useEffect(() => {
    if (provModels.length > 0 && !provModels.some((m) => m.id === modelId)) {
      setModelId(provModels[0].id);
    } else if (provModels.length === 0) {
      setModelId("");
    }
  }, [provider, testType, models]);

  useEffect(() => {
    api.getGallery("uploaded", 12, 0).then((r) => {
      setUploads(r.items);
      if (r.items[0] && !sourceUploadId) setSourceUploadId(r.items[0].id);
    }).catch(() => undefined);
  }, []);

  const selectedModelObj = provModels.find((m) => m.id === modelId);

  const handleUploadTestPhoto = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!uploadConsentChecked) {
      setErrorText("Confirm photo consent before uploading a reference test photo.");
      e.target.value = "";
      return;
    }
    try {
      const res = await api.uploadImage(file, true);
      setUploads((prev) => [res.image, ...prev]);
      setSourceUploadId(res.image.id);
    } catch (err) {
      setErrorText(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      e.target.value = "";
    }
  };

  const handleRun = async () => {
    setRunning(true);
    setErrorText(null);
    setResult(null);
    try {
      const res = await api.runCapabilityTest({
        provider,
        model_id: modelId || "auth-probe",
        test_type: testType,
        prompt,
        source_upload_id: testType === "image_edit" ? sourceUploadId || null : null,
        confirm_paid: confirmPaid,
      });
      setResult(res);
      if (res.generated_image) onImageCreated();
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorText(err.message);
      } else {
        setErrorText(err instanceof Error ? err.message : "Test execution failed.");
      }
    } finally {
      setRunning(false);
    }
  };

  const requiresPaid =
    testType === "image_generate" ||
    testType === "image_edit" ||
    (testType === "text_chat" && selectedModelObj?.billing_tier !== "free_tier_available");

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="max-w-4xl mx-auto space-y-6">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold flex items-center gap-2">
            <FlaskConical className="w-5 h-5 text-cyan-400" />
            Provider Capability Test Lab
          </h1>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Verify real authentication, live text chat, image generation, and image editing against official provider endpoints. Zero mocked results.
          </p>
        </div>

        <div className="glass-panel rounded-2xl p-5 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-semibold mb-1">Provider</label>
              <select
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
              >
                {providers.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name} ({p.valid_keys} valid)
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-semibold mb-1">Verification Test</label>
              <select
                value={testType}
                onChange={(e) => setTestType(e.target.value as typeof testType)}
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
              >
                <option value="auth">1. Auth & Key Validation (No Gen Cost)</option>
                <option value="text_chat">2. Live Text Chat Probe</option>
                <option value="image_generate">3. Live Image Generation (Paid)</option>
                <option value="image_edit">4. Live Image Edit / Reference (Paid)</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-semibold mb-1">Target Model</label>
              <select
                value={modelId}
                disabled={testType === "auth" || provModels.length === 0}
                onChange={(e) => setModelId(e.target.value)}
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs disabled:opacity-50"
              >
                {provModels.length === 0 ? (
                  <option value="">Not supported by this provider</option>
                ) : (
                  provModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name}
                    </option>
                  ))
                )}
              </select>
            </div>
          </div>

          {testType !== "auth" && (
            <div>
              <label className="block text-xs font-semibold mb-1">Test Prompt</label>
              <input
                type="text"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
              />
            </div>
          )}

          {testType === "image_edit" && (
            <div className="rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold">Reference / Test Photo</span>
                <label className="px-2.5 py-1 rounded-lg bg-blue-600/20 text-blue-400 border border-blue-500/30 text-[11px] cursor-pointer inline-flex items-center gap-1">
                  <Upload className="w-3 h-3" />
                  Upload Test Photo
                  <input type="file" accept=".png,.jpg,.jpeg,.webp" onChange={handleUploadTestPhoto} className="hidden" />
                </label>
              </div>
              <label className="flex items-center gap-2 text-[11px] text-slate-400 cursor-pointer">
                <input
                  type="checkbox"
                  checked={uploadConsentChecked}
                  onChange={(e) => setUploadConsentChecked(e.target.checked)}
                  className="rounded"
                />
                <span>Confirm permission to upload and process this photo (EXIF stripped automatically).</span>
              </label>
              {uploads.length > 0 ? (
                <select
                  value={sourceUploadId}
                  onChange={(e) => setSourceUploadId(e.target.value)}
                  className="w-full rounded-lg bg-white dark:bg-[#0B1222] border border-slate-300 dark:border-slate-700 px-2.5 py-1.5 text-xs"
                >
                  {uploads.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.original_filename} ({u.width}×{u.height})
                    </option>
                  ))}
                </select>
              ) : (
                <p className="text-[11px] text-amber-400">Upload a reference photo to run an image-editing capability test.</p>
              )}
            </div>
          )}

          {requiresPaid && (
            <label className="flex items-center gap-2 text-xs text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-xl p-3 cursor-pointer">
              <input
                type="checkbox"
                checked={confirmPaid}
                onChange={(e) => setConfirmPaid(e.target.checked)}
                className="rounded"
              />
              <span>
                Confirm paid API execution ({selectedModelObj?.billing_tier.replace(/_/g, " ") || "paid"}). This sends a live billable request to {provider}.
              </span>
            </label>
          )}

          <button
            type="button"
            disabled={
              running ||
              (testType !== "auth" && provModels.length === 0) ||
              (testType === "image_edit" && !sourceUploadId)
            }
            onClick={handleRun}
            className="nexus-gradient-btn px-4 py-2 rounded-xl text-xs font-semibold inline-flex items-center gap-2 disabled:opacity-50"
          >
            {running ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
            Run Live Verification Test
          </button>

          {errorText && (
            <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-300 flex items-start gap-2">
              <XCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{errorText}</span>
            </div>
          )}

          {result && (
            <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-100 dark:bg-[#060913] p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 font-semibold">
                  {result.passed ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  ) : (
                    <XCircle className="w-4 h-4 text-rose-400" />
                  )}
                  {result.passed ? "Verification Passed" : "Verification Failed"}
                </span>
                <span className="text-slate-400 font-mono">{String(result.latency_ms ?? 0)} ms</span>
              </div>
              {Boolean(result.detail) && <p className="text-slate-700 dark:text-slate-300">{String(result.detail)}</p>}
              {Boolean(result.response_preview) && (
                <div className="p-2.5 rounded-lg bg-slate-900 text-slate-200 font-mono text-[11px]">
                  {String(result.response_preview)}
                </div>
              )}
              {Boolean(result.generated_image) && (
                <div>
                  <img
                    src={(result.generated_image as GalleryItem).url}
                    alt="Verification output"
                    className="max-h-72 rounded-xl border border-slate-700"
                  />
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
