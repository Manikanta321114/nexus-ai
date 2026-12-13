import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Download,
  ImagePlus,
  KeyRound,
  Loader2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { PaidWarningModal } from "../components/modals/PaidWarningModal";
import type {
  CostEstimate,
  GalleryItem,
  ModelDescriptor,
  ProviderDescriptor,
  StyleOption,
} from "../types/nexus";

interface ImageStudioPageProps {
  providers: ProviderDescriptor[];
  models: ModelDescriptor[];
  defaultProvider: string;
  defaultModel: string;
  warnBeforePaid: boolean;
  preselectedUpload?: GalleryItem | null;
  onClearPreselectedUpload: () => void;
  onOpenAddKeyModal: (provider: string, notice: string, retryCallback: () => void) => void;
  onImageCreated: () => void;
}

const EXAMPLE_PROMPTS = [
  "Generate a cinematic superhero portrait in rain-soaked twilight, dramatic rim lighting",
  "Create a realistic futuristic city at night with elevated maglev rails and neon reflections",
  "Use my uploaded photo as a face reference for a fictional sci-fi explorer character",
  "Change the uploaded photograph into a dramatic studio cinematic portrait",
  "Create a realistic theatrical movie-poster-style composition with atmospheric mist",
];

export function ImageStudioPage({
  providers,
  models,
  defaultProvider,
  defaultModel,
  warnBeforePaid,
  preselectedUpload,
  onClearPreselectedUpload,
  onOpenAddKeyModal,
  onImageCreated,
}: ImageStudioPageProps) {
  const imageModels = models.filter((m) => m.supports_image_generation || m.supports_image_edit);
  const [selectedProvider, setSelectedProvider] = useState(defaultProvider);
  const [selectedModel, setSelectedModel] = useState(defaultModel);

  const currentModel =
    imageModels.find((m) => m.provider === selectedProvider && m.id === selectedModel) ||
    imageModels[0];
  const schema = currentModel?.parameter_schema;

  const [studioMode, setStudioMode] = useState<"generate" | "edit">("generate");
  const [prompt, setPrompt] = useState("");
  const [negativePrompt, setNegativePrompt] = useState("");
  const [stylePreset, setStylePreset] = useState("cinematic_photography");
  const [aspectRatio, setAspectRatio] = useState("1:1");
  const [resolution, setResolution] = useState("1K");
  const [size, setSize] = useState("auto");
  const [quality, setQuality] = useState("auto");
  const [thinkingLevel, setThinkingLevel] = useState("medium");
  const [background, setBackground] = useState("auto");
  const [numImages, setNumImages] = useState(1);

  const [styles, setStyles] = useState<StyleOption[]>([]);
  const [uploads, setUploads] = useState<GalleryItem[]>([]);
  const [selectedRefIds, setSelectedRefIds] = useState<string[]>([]);
  const [consentChecked, setConsentChecked] = useState(false);
  const [uploading, setUploading] = useState(false);

  const [costEstimate, setCostEstimate] = useState<CostEstimate | null>(null);
  const [warningModalOpen, setWarningModalOpen] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [results, setResults] = useState<GalleryItem[]>([]);
  const [confirmDeleteResultId, setConfirmDeleteResultId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<{ code: string; message: string; action?: string } | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setSelectedProvider(defaultProvider);
    setSelectedModel(defaultModel);
  }, [defaultProvider, defaultModel]);

  useEffect(() => {
    api.getStyles().then((r) => setStyles(r.styles)).catch(() => undefined);
    api.getGallery("uploaded", 24, 0).then((r) => setUploads(r.items)).catch(() => undefined);
    api.getGallery("generated", 8, 0).then((r) => setResults(r.items)).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (preselectedUpload) {
      setSelectedRefIds([preselectedUpload.id]);
      setStudioMode("edit");
      onClearPreselectedUpload();
    }
  }, [preselectedUpload, onClearPreselectedUpload]);

  // Synchronize controlled inputs whenever selected model's parameter_schema changes
  useEffect(() => {
    if (!currentModel) return;
    const s = currentModel.parameter_schema;
    if (!s) return;

    if (!currentModel.supports_image_generation && currentModel.supports_image_edit) {
      setStudioMode("edit");
    } else if (!currentModel.supports_image_edit && studioMode === "edit") {
      setStudioMode("generate");
    }

    if (!s.supports_negative_prompt) setNegativePrompt("");
    if (s.aspect_ratios.length && !s.aspect_ratios.includes(aspectRatio)) {
      setAspectRatio(s.aspect_ratios[0]);
    }
    if (s.resolutions.length && !s.resolutions.includes(resolution)) {
      setResolution(s.resolutions.includes("1K") ? "1K" : s.resolutions[0]);
    }
    if (s.sizes.length && !s.sizes.includes(size)) {
      setSize(s.sizes[0]);
    }
    if (s.qualities.length && !s.qualities.includes(quality)) {
      setQuality(s.qualities[0]);
    }
    if (s.thinking_levels.length && !s.thinking_levels.includes(thinkingLevel)) {
      setThinkingLevel(s.thinking_levels.includes("medium") ? "medium" : s.thinking_levels[0]);
    }
    if (s.backgrounds.length && !s.backgrounds.includes(background)) {
      setBackground(s.backgrounds[0]);
    }
    if (numImages > s.max_num_images) {
      setNumImages(s.max_num_images);
    }
    if (!s.supports_reference_images) {
      setSelectedRefIds([]);
    } else if (selectedRefIds.length > s.max_reference_images) {
      setSelectedRefIds((prev) => prev.slice(0, s.max_reference_images));
    }
  }, [currentModel?.id]);

  // Refresh live cost estimate when model or cost-relevant settings change
  useEffect(() => {
    if (!currentModel) return;
    api
      .estimateImageCost({
        provider: currentModel.provider,
        model: currentModel.id,
        resolution: schema?.resolutions.length ? resolution : null,
        quality: schema?.qualities.length ? quality : null,
        num_images: numImages,
      })
      .then(setCostEstimate)
      .catch(() => undefined);
  }, [currentModel?.id, resolution, quality, numImages]);

  const handleUploadPhoto = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!consentChecked) {
      setErrorMsg({
        code: "CONSENT_REQUIRED",
        message: "Please confirm photo privacy & usage consent before uploading.",
      });
      e.target.value = "";
      return;
    }
    setUploading(true);
    setErrorMsg(null);
    try {
      const res = await api.uploadImage(file, true);
      setUploads((prev) => [res.image, ...prev]);
      const maxRefs = schema?.max_reference_images || 1;
      setSelectedRefIds((prev) => [...prev.slice(0, maxRefs - 1), res.image.id]);
    } catch (err) {
      setErrorMsg({
        code: "UPLOAD_ERROR",
        message: err instanceof Error ? err.message : "Upload failed.",
      });
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const toggleRefId = (id: string) => {
    if (!schema?.supports_reference_images) return;
    setSelectedRefIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      if (prev.length >= schema.max_reference_images) {
        return [...prev.slice(1), id];
      }
      return [...prev, id];
    });
  };

  const runGeneration = async (confirmPaid: boolean) => {
    if (!currentModel || !prompt.trim()) return;

    if (warnBeforePaid && costEstimate?.is_paid && !confirmPaid) {
      setWarningModalOpen(true);
      return;
    }

    setWarningModalOpen(false);
    setGenerating(true);
    setErrorMsg(null);

    const controller = new AbortController();
    abortRef.current = controller;

    const payload: Record<string, unknown> = {
      provider: currentModel.provider,
      model: currentModel.id,
      prompt: prompt.trim(),
      style_preset: stylePreset,
      confirm_paid: confirmPaid,
      num_images: schema?.max_num_images && schema.max_num_images > 1 ? numImages : 1,
    };

    if (schema?.supports_negative_prompt && negativePrompt.trim()) {
      payload.negative_prompt = negativePrompt.trim();
    }
    if (schema?.aspect_ratios.length) payload.aspect_ratio = aspectRatio;
    if (schema?.resolutions.length) payload.resolution = resolution;
    if (schema?.sizes.length) payload.size = size;
    if (schema?.qualities.length) payload.quality = quality;
    if (schema?.thinking_levels.length) payload.thinking_level = thinkingLevel;
    if (schema?.backgrounds.length) payload.background = background;
    if (schema?.supports_reference_images && selectedRefIds.length > 0) {
      payload.reference_upload_ids = selectedRefIds;
    }

    const isEditCall =
      studioMode === "edit" ||
      (!currentModel.supports_image_generation && currentModel.supports_image_edit);

    try {
      const res = isEditCall
        ? await api.editImage(payload, controller.signal)
        : await api.generateImage(payload, controller.signal);
      setResults((prev) => [...res.images, ...prev]);
      onImageCreated();
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        setErrorMsg({
          code: "CANCELLED",
          message:
            "Request wait cancelled locally. Note: if the upstream provider had already accepted the request, billing may still apply.",
        });
      } else if (err instanceof ApiError) {
        setErrorMsg({
          code: err.errorCode,
          message: err.message,
          action: err.action,
        });
        if (err.action === "ADD_NEW_API_KEY") {
          onOpenAddKeyModal(currentModel.provider, err.message, () => runGeneration(true));
        }
      } else {
        setErrorMsg({
          code: "GENERATION_FAILED",
          message: err instanceof Error ? err.message : "Image generation failed.",
        });
      }
    } finally {
      setGenerating(false);
      abortRef.current = null;
    }
  };

  const activeStyleObj = styles.find((s) => s.id === stylePreset);
  const provInfo = providers.find((p) => p.id === currentModel?.provider);

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="max-w-6xl mx-auto space-y-6">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl sm:text-2xl font-bold flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-violet-400" />
              Image Studio
            </h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Schema-driven studio exposing only settings verified and supported by your chosen model.
            </p>
          </div>
          {provInfo && (
            <div className="flex items-center gap-2 text-xs">
              <span
                className={`px-2.5 py-1 rounded-full border font-medium ${
                  provInfo.valid_keys > 0
                    ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"
                    : "bg-amber-500/10 border-amber-500/30 text-amber-400"
                }`}
              >
                {provInfo.display_name}: {provInfo.valid_keys > 0 ? `${provInfo.valid_keys} Valid Key` : provInfo.status.replace(/_/g, " ")}
              </span>
              {provInfo.valid_keys === 0 && (
                <button
                  type="button"
                  onClick={() => onOpenAddKeyModal(provInfo.id, `Add an API key for ${provInfo.display_name}.`, () => undefined)}
                  className="px-2.5 py-1 rounded-lg bg-blue-600/20 text-blue-400 border border-blue-500/30 inline-flex items-center gap-1"
                >
                  <KeyRound className="w-3.5 h-3.5" />
                  Add Key
                </button>
              )}
            </div>
          )}
        </div>

        {/* Paid Banner Notice */}
        {costEstimate && (
          <div className="glass-panel rounded-2xl p-3.5 border-amber-500/35 bg-amber-500/5 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
              <div>
                <p className="font-semibold text-amber-300">
                  Paid API Model — {currentModel?.display_name} ({currentModel?.billing_tier.replace(/_/g, " ")})
                </p>
                <p className="text-slate-400 mt-0.5">
                  {costEstimate.estimated_cost_usd !== null
                    ? `Estimated ~$${costEstimate.estimated_cost_usd.toFixed(4)} USD for ${numImages} image(s). `
                    : ""}
                  {costEstimate.pricing_note}
                </p>
              </div>
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* Left Controls Column */}
          <div className="lg:col-span-5 space-y-4">
            <div className="glass-panel rounded-2xl p-4 space-y-4">
              {/* Model Selector */}
              <div>
                <label className="block text-xs font-semibold mb-1.5">Provider & Image Model</label>
                <select
                  value={currentModel ? `${currentModel.provider}::${currentModel.id}` : ""}
                  onChange={(e) => {
                    const [p, ...rest] = e.target.value.split("::");
                    setSelectedProvider(p);
                    setSelectedModel(rest.join("::"));
                  }}
                  className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs font-medium"
                >
                  {providers
                    .filter((p) => p.supports_image_generation || p.supports_image_edit)
                    .map((prov) => {
                      const pMods = imageModels.filter((m) => m.provider === prov.id);
                      if (!pMods.length) return null;
                      return (
                        <optgroup key={prov.id} label={`${prov.display_name} (${prov.billing_tier.replace(/_/g, " ")})`}>
                          {pMods.map((m) => (
                            <option key={`${prov.id}::${m.id}`} value={`${prov.id}::${m.id}`}>
                              {m.display_name} {m.supports_image_edit ? "· Gen+Edit" : "· Gen Only"}
                            </option>
                          ))}
                        </optgroup>
                      );
                    })}
                </select>
                {currentModel && (
                  <p className="text-[11px] text-slate-400 mt-1.5">{currentModel.description}</p>
                )}
              </div>

              {/* Mode Switch */}
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={!currentModel?.supports_image_generation}
                  onClick={() => setStudioMode("generate")}
                  className={`py-2 rounded-xl text-xs font-medium border transition-colors ${
                    studioMode === "generate"
                      ? "bg-blue-600/20 border-blue-500 text-blue-300"
                      : "border-slate-300 dark:border-slate-700 text-slate-400"
                  } disabled:opacity-40`}
                >
                  Text-to-Image
                </button>
                <button
                  type="button"
                  disabled={!currentModel?.supports_image_edit}
                  onClick={() => setStudioMode("edit")}
                  className={`py-2 rounded-xl text-xs font-medium border transition-colors ${
                    studioMode === "edit"
                      ? "bg-violet-600/20 border-violet-500 text-violet-300"
                      : "border-slate-300 dark:border-slate-700 text-slate-400"
                  } disabled:opacity-40`}
                >
                  Image Edit / Reference
                </button>
              </div>

              {/* Prompt */}
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs font-semibold">Prompt</label>
                  <select
                    aria-label="Example prompts"
                    value=""
                    onChange={(e) => e.target.value && setPrompt(e.target.value)}
                    className="text-[11px] rounded-lg bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2 py-0.5 max-w-[180px]"
                  >
                    <option value="">Insert example...</option>
                    {EXAMPLE_PROMPTS.map((ex, i) => (
                      <option key={i} value={ex}>
                        {ex.slice(0, 38)}...
                      </option>
                    ))}
                  </select>
                </div>
                <textarea
                  rows={4}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  placeholder="Describe the scene, lighting, subject, or edits to apply..."
                  className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 p-3 text-sm"
                />
              </div>

              {/* Negative Prompt — ONLY exposed when model supports it */}
              {schema?.supports_negative_prompt && (
                <div>
                  <label className="block text-xs font-semibold mb-1">
                    Negative Prompt <span className="text-emerald-400 font-normal">(Supported by this model)</span>
                  </label>
                  <input
                    type="text"
                    value={negativePrompt}
                    onChange={(e) => setNegativePrompt(e.target.value)}
                    placeholder="blurry, distorted hands, watermark..."
                    className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                  />
                </div>
              )}

              {/* Style Preset */}
              <div>
                <label className="block text-xs font-semibold mb-1">Artistic & Cinematic Style</label>
                <select
                  value={stylePreset}
                  onChange={(e) => setStylePreset(e.target.value)}
                  className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-3 py-2 text-xs"
                >
                  {styles.map((st) => (
                    <option key={st.id} value={st.id}>
                      {st.label}
                    </option>
                  ))}
                </select>
                {activeStyleObj?.prompt_cue && (
                  <p className="text-[10px] text-slate-400 mt-1">
                    Appended cue: <em>{activeStyleObj.prompt_cue}</em>
                  </p>
                )}
              </div>

              {/* Dynamic Schema-Gated Controls Grid */}
              <div className="grid grid-cols-2 gap-3">
                {schema && schema.aspect_ratios.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">Aspect Ratio</label>
                    <select
                      value={aspectRatio}
                      onChange={(e) => setAspectRatio(e.target.value)}
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    >
                      {schema.aspect_ratios.map((ar) => (
                        <option key={ar} value={ar}>
                          {ar}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {schema && schema.resolutions.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">Resolution</label>
                    <select
                      value={resolution}
                      onChange={(e) => setResolution(e.target.value)}
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    >
                      {schema.resolutions.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {schema && schema.sizes.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">Output Size</label>
                    <select
                      value={size}
                      onChange={(e) => setSize(e.target.value)}
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    >
                      {schema.sizes.map((sz) => (
                        <option key={sz} value={sz}>
                          {sz}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {schema && schema.qualities.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">Quality</label>
                    <select
                      value={quality}
                      onChange={(e) => setQuality(e.target.value)}
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    >
                      {schema.qualities.map((q) => (
                        <option key={q} value={q}>
                          {q}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {schema && schema.thinking_levels.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">Visual Thinking</label>
                    <select
                      value={thinkingLevel}
                      onChange={(e) => setThinkingLevel(e.target.value)}
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    >
                      {schema.thinking_levels.map((tl) => (
                        <option key={tl} value={tl}>
                          {tl}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {schema && schema.backgrounds.length > 0 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">Background</label>
                    <select
                      value={background}
                      onChange={(e) => setBackground(e.target.value)}
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    >
                      {schema.backgrounds.map((bg) => (
                        <option key={bg} value={bg}>
                          {bg}
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {schema && schema.max_num_images > 1 && (
                  <div>
                    <label className="block text-xs font-semibold mb-1">
                      Number of Images (1–{schema.max_num_images})
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={schema.max_num_images}
                      value={numImages}
                      onChange={(e) =>
                        setNumImages(Math.max(1, Math.min(schema.max_num_images, Number(e.target.value) || 1)))
                      }
                      className="w-full rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 px-2.5 py-2 text-xs"
                    />
                  </div>
                )}
              </div>

              {/* Reference / Face Photo Upload Section */}
              {schema?.supports_reference_images ? (
                <div className="rounded-xl bg-slate-100/80 dark:bg-[#060913]/80 border border-slate-200 dark:border-slate-800 p-3 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold flex items-center gap-1.5">
                      <ImagePlus className="w-3.5 h-3.5 text-cyan-400" />
                      Reference / Face Photos (Max {schema.max_reference_images})
                    </span>
                    <input
                      ref={fileRef}
                      type="file"
                      accept=".png,.jpg,.jpeg,.webp"
                      onChange={handleUploadPhoto}
                      className="hidden"
                    />
                    <button
                      type="button"
                      onClick={() => fileRef.current?.click()}
                      disabled={uploading}
                      className="px-2.5 py-1 rounded-lg text-[11px] bg-blue-600/20 text-blue-400 border border-blue-500/30 inline-flex items-center gap-1"
                    >
                      {uploading ? <Loader2 className="w-3 h-3 animate-spin" /> : <Upload className="w-3 h-3" />}
                      Upload Photo
                    </button>
                  </div>

                  <label className="flex items-start gap-2 text-[11px] text-slate-400 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={consentChecked}
                      onChange={(e) => setConsentChecked(e.target.checked)}
                      className="mt-0.5 rounded"
                    />
                    <span>
                      I confirm I have consent to upload and process this photo (EXIF metadata is stripped automatically; reference identity is an AI approximation, not an exact face match).
                    </span>
                  </label>

                  {uploads.length > 0 && (
                    <div className="flex flex-wrap gap-2 pt-1">
                      {uploads.slice(0, 8).map((u) => {
                        const selected = selectedRefIds.includes(u.id);
                        return (
                          <button
                            key={u.id}
                            type="button"
                            onClick={() => toggleRefId(u.id)}
                            className={`relative rounded-lg overflow-hidden border-2 transition-all ${
                              selected ? "border-cyan-400 ring-2 ring-cyan-400/30" : "border-transparent opacity-75 hover:opacity-100"
                            }`}
                          >
                            <img
                              src={u.thumb_url}
                              alt={u.original_filename || "Uploaded"}
                              className="w-14 h-14 object-cover"
                              loading="lazy"
                            />
                            {selected && (
                              <span className="absolute top-0.5 right-0.5 bg-cyan-500 text-black text-[9px] font-bold px-1 rounded">
                                REF
                              </span>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              ) : (
                <div className="rounded-xl bg-slate-100/60 dark:bg-[#060913]/60 border border-slate-200 dark:border-slate-800 p-2.5 text-[11px] text-slate-400 flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 shrink-0 text-slate-500" />
                  <span>Selected model does not accept reference image inputs (text-to-image only).</span>
                </div>
              )}

              {errorMsg && (
                <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200 space-y-2">
                  <p>{errorMsg.message}</p>
                  {errorMsg.action === "ADD_NEW_API_KEY" && currentModel && (
                    <button
                      type="button"
                      onClick={() =>
                        onOpenAddKeyModal(currentModel.provider, errorMsg.message, () => runGeneration(true))
                      }
                      className="px-3 py-1 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/40 inline-flex items-center gap-1"
                    >
                      <KeyRound className="w-3 h-3" />
                      Add New API Key
                    </button>
                  )}
                </div>
              )}

              {/* Action Buttons */}
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={
                    generating ||
                    !prompt.trim() ||
                    (studioMode === "edit" && selectedRefIds.length === 0)
                  }
                  onClick={() => runGeneration(false)}
                  className="flex-1 nexus-gradient-btn py-2.5 px-4 rounded-xl text-sm font-semibold flex items-center justify-center gap-2 disabled:opacity-50"
                >
                  {generating ? <Loader2 className="w-4 h-4 animate-spin" /> : <Wand2 className="w-4 h-4" />}
                  {generating
                    ? "Generating..."
                    : studioMode === "edit"
                      ? "Edit with Reference"
                      : "Generate Image"}
                </button>
                {generating && (
                  <button
                    type="button"
                    onClick={() => abortRef.current?.abort()}
                    className="px-3 py-2.5 rounded-xl text-xs bg-rose-600/90 hover:bg-rose-500 text-white inline-flex items-center gap-1"
                  >
                    <X className="w-3.5 h-3.5" />
                    Cancel
                  </button>
                )}
              </div>
            </div>
          </div>

          {/* Right Results Column */}
          <div className="lg:col-span-7 space-y-4">
            <div className="glass-panel rounded-2xl p-4">
              <h2 className="text-sm font-semibold mb-3">Studio Results ({results.length})</h2>
              {results.length === 0 ? (
                <div className="py-16 text-center text-xs text-slate-400">
                  Generated and edited artwork will appear here with download and metadata inspection.
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  {results.map((item) => (
                    <div
                      key={item.id}
                      className="rounded-xl overflow-hidden border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-[#060913] flex flex-col"
                    >
                      <img
                        src={item.url}
                        alt={item.prompt || "Generated image"}
                        loading="lazy"
                        className="w-full h-56 object-cover"
                      />
                      <div className="p-3 space-y-2 flex-1 flex flex-col justify-between">
                        <div>
                          <div className="flex items-center justify-between text-[10px] text-slate-400 font-mono">
                            <span>{item.provider}/{item.model}</span>
                            <span>{item.width}×{item.height}</span>
                          </div>
                          <p className="text-xs mt-1 line-clamp-2">{item.prompt}</p>
                        </div>
                        <div className="flex items-center justify-between pt-2 border-t border-slate-200 dark:border-slate-800">
                          {item.download_url && (
                            <a
                              href={item.download_url}
                              className="inline-flex items-center gap-1 text-xs text-blue-400 hover:text-blue-300 font-medium"
                            >
                              <Download className="w-3.5 h-3.5" />
                              Download
                            </a>
                          )}
                          {confirmDeleteResultId === item.id ? (
                            <span className="inline-flex items-center gap-1">
                              <button
                                type="button"
                                onClick={async () => {
                                  try {
                                    await api.deleteImage("generated", item.id);
                                    setResults((prev) => prev.filter((r) => r.id !== item.id));
                                    setConfirmDeleteResultId(null);
                                  } catch (err) {
                                    setErrorMsg({
                                      code: "DELETE_ERROR",
                                      message: err instanceof Error ? err.message : "Failed to delete result.",
                                    });
                                  }
                                }}
                                className="px-2 py-0.5 rounded bg-rose-600 text-white text-[10px]"
                              >
                                Confirm
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteResultId(null)}
                                className="px-2 py-0.5 rounded border border-slate-600 text-[10px]"
                              >
                                Cancel
                              </button>
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteResultId(item.id)}
                              className="inline-flex items-center gap-1 text-xs text-rose-400 hover:text-rose-300"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                              Delete
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>

      <PaidWarningModal
        open={warningModalOpen}
        estimate={costEstimate}
        onCancel={() => setWarningModalOpen(false)}
        onConfirm={() => runGeneration(true)}
      />
    </div>
  );
}
