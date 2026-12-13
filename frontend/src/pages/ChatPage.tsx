import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  Copy,
  Download,
  ImagePlus,
  KeyRound,
  Loader2,
  Mic,
  MicOff,
  Paperclip,
  RefreshCw,
  Send,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { ApiError, api, streamChat } from "../api/client";
import { MarkdownRenderer } from "../components/chat/MarkdownRenderer";
import type { ChatMessage, ModelDescriptor, ProviderDescriptor } from "../types/nexus";

interface ChatPageProps {
  providers: ProviderDescriptor[];
  models: ModelDescriptor[];
  activeConversationId: string | null;
  messages: ChatMessage[];
  defaultProvider: string;
  defaultModel: string;
  streamEnabled: boolean;
  onConversationChange: (convId: string) => Promise<void>;
  onOpenAddKeyModal: (provider: string, notice: string, retryCallback: () => void) => void;
  onGoToStudio: () => void;
}

interface SpeechRecognitionInstance {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export function ChatPage({
  providers,
  models,
  activeConversationId,
  messages,
  defaultProvider,
  defaultModel,
  streamEnabled,
  onConversationChange,
  onOpenAddKeyModal,
  onGoToStudio,
}: ChatPageProps) {
  const [selectedProvider, setSelectedProvider] = useState(defaultProvider);
  const [selectedModel, setSelectedModel] = useState(defaultModel);
  const [mode, setMode] = useState<"auto" | "chat" | "code" | "image_generate" | "image_edit">("auto");
  const [input, setInput] = useState("");
  const [localMessages, setLocalMessages] = useState<ChatMessage[]>(messages);
  const [streamingText, setStreamingText] = useState("");
  const [streamingRouting, setStreamingRouting] = useState<{ intent: string; provider: string; model: string; reason: string } | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<{
    intent: string;
    provider: string;
    model: string;
    prompt: string;
    attached_image_id?: string;
    message: string;
  } | null>(null);
  const [isSending, setIsSending] = useState(false);
  const [errorBanner, setErrorBanner] = useState<{ code: string; message: string; action?: string } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  // Reference upload attachment inside chat
  const [attachedImage, setAttachedImage] = useState<{ id: string; thumbUrl: string; name: string } | null>(null);
  const [consentChecked, setConsentChecked] = useState(false);
  const [uploadingRef, setUploadingRef] = useState(false);

  // Voice input via Web Speech API (future-ready fallback when unsupported)
  const [listening, setListening] = useState(false);
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);
  const speechSupported =
    typeof window !== "undefined" &&
    ("SpeechRecognition" in window || "webkitSpeechRecognition" in window);

  const abortRef = useRef<AbortController | null>(null);
  const currentJobIdRef = useRef<string | null>(null);
  const activeStreamConvRef = useRef<string | null>(activeConversationId);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setLocalMessages(messages);
    setPendingConfirm(null);
    setErrorBanner(null);
  }, [messages, activeConversationId]);

  useEffect(() => {
    if (!activeConversationId) {
      setSelectedProvider(defaultProvider);
      setSelectedModel(defaultModel);
    }
  }, [defaultProvider, defaultModel, activeConversationId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [localMessages, streamingText]);

  const chatModels = models.filter((m) => m.supports_text_chat);
  const currentModelObj = chatModels.find(
    (m) => m.provider === selectedProvider && m.id === selectedModel
  );
  const activeProvObj = providers.find((p) => p.id === selectedProvider);

  const handleUploadFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!consentChecked) {
      setErrorBanner({
        code: "CONSENT_REQUIRED",
        message: "Please check photo processing consent before uploading.",
      });
      return;
    }
    setUploadingRef(true);
    setErrorBanner(null);
    try {
      const res = await api.uploadImage(file, true);
      setAttachedImage({
        id: res.image.id,
        thumbUrl: res.image.thumb_url,
        name: res.image.original_filename || "Uploaded photo",
      });
    } catch (err) {
      setErrorBanner({
        code: "UPLOAD_ERROR",
        message: err instanceof Error ? err.message : "Upload failed.",
      });
    } finally {
      setUploadingRef(false);
      e.target.value = "";
    }
  };

  const handleToggleVoice = () => {
    if (!speechSupported) return;
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionInstance;
      webkitSpeechRecognition?: new () => SpeechRecognitionInstance;
    };
    const Ctor = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!Ctor) return;
    const rec = new Ctor();
    rec.continuous = false;
    rec.interimResults = false;
    rec.lang = "en-US";
    rec.onresult = (ev) => {
      const transcript = ev.results?.[0]?.[0]?.transcript || "";
      if (transcript) {
        setInput((prev) => (prev ? `${prev} ${transcript}` : transcript));
      }
    };
    rec.onerror = () => setListening(false);
    rec.onend = () => setListening(false);
    recognitionRef.current = rec;
    setListening(true);
    rec.start();
  };

  const handleStop = async () => {
    if (currentJobIdRef.current) {
      api.cancelJob(currentJobIdRef.current).catch(() => undefined);
    }
    abortRef.current?.abort();
    setIsSending(false);
    const cid = activeStreamConvRef.current || activeConversationId;
    if (cid) {
      setTimeout(() => {
        onConversationChange(cid).catch(() => undefined);
      }, 250);
    }
  };

  const sendMessage = async (
    textOverride?: string,
    options?: { confirmPaid?: boolean; attachedIdOverride?: string | null; modeOverride?: typeof mode }
  ) => {
    const promptText = (textOverride ?? input).trim();
    if (!promptText || isSending) return;

    const useMode = options?.modeOverride ?? mode;
    const useAttached =
      options?.attachedIdOverride !== undefined ? options.attachedIdOverride : attachedImage?.id ?? null;

    setIsSending(true);
    setErrorBanner(null);
    setPendingConfirm(null);
    setStreamingText("");
    setStreamingRouting(null);

    const optimisticUser: ChatMessage = {
      id: `temp-${Date.now()}`,
      conversation_id: activeConversationId || "pending",
      role: "user",
      content: promptText,
      intent: useMode,
      provider: selectedProvider,
      model: selectedModel,
      api_key_id: null,
      attached_image_id: useAttached,
      generated_image_id: null,
      status: "completed",
      error_code: null,
      error_message: null,
      token_usage: null,
      created_at: new Date().toISOString(),
    };
    if (!options?.confirmPaid) {
      setLocalMessages((prev) => [...prev, optimisticUser]);
      if (!textOverride) setInput("");
    }

    const controller = new AbortController();
    abortRef.current = controller;
    let resolvedConvId = activeConversationId;
    activeStreamConvRef.current = activeConversationId;

    try {
      if (streamEnabled) {
        await streamChat(
          {
            conversation_id: activeConversationId,
            message: promptText,
            provider: selectedProvider,
            model: selectedModel,
            mode: useMode,
            attached_image_id: useAttached,
            confirm_paid: Boolean(options?.confirmPaid),
          },
          {
            onJob: (d) => {
              currentJobIdRef.current = d.job_id;
              resolvedConvId = d.conversation_id;
              activeStreamConvRef.current = d.conversation_id;
            },
            onRouting: (r) => setStreamingRouting(r),
            onToken: (delta) => setStreamingText((prev) => prev + delta),
            onConfirmPaidImage: (c) => setPendingConfirm(c),
            onDone: async (d) => {
              resolvedConvId = d.conversation_id || resolvedConvId;
              setStreamingText("");
              if (resolvedConvId) {
                await onConversationChange(resolvedConvId);
              }
            },
            onError: (err) => {
              setErrorBanner({
                code: err.error_code,
                message: err.message,
                action: err.action,
              });
              if (err.action === "ADD_NEW_API_KEY") {
                onOpenAddKeyModal(selectedProvider, err.message, () =>
                  sendMessage(promptText, { confirmPaid: options?.confirmPaid, attachedIdOverride: useAttached, modeOverride: useMode })
                );
              }
            },
          },
          controller.signal
        );
      } else {
        const res = await api.chatSync({
          conversation_id: activeConversationId,
          message: promptText,
          provider: selectedProvider,
          model: selectedModel,
          mode: useMode,
          attached_image_id: useAttached,
          confirm_paid: Boolean(options?.confirmPaid),
        });
        if (res.action_required === "CONFIRM_PAID_IMAGE_GENERATION") {
          const routing = (res.routing || {}) as { intent?: string; provider?: string; model?: string };
          setPendingConfirm({
            intent: routing.intent || "image_generation",
            provider: routing.provider || selectedProvider,
            model: routing.model || selectedModel,
            prompt: promptText,
            attached_image_id: useAttached || undefined,
            message: String(res.message || "Paid API confirmation required."),
          });
        } else {
          const cid = String(res.conversation_id || activeConversationId || "");
          if (cid) await onConversationChange(cid);
        }
      }
      if (!options?.confirmPaid) {
        setAttachedImage(null);
      }
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        if (err instanceof ApiError) {
          setErrorBanner({ code: err.errorCode, message: err.message, action: err.action });
          if (err.action === "ADD_NEW_API_KEY") {
            onOpenAddKeyModal(selectedProvider, err.message, () =>
              sendMessage(promptText, { confirmPaid: options?.confirmPaid, attachedIdOverride: useAttached, modeOverride: useMode })
            );
          }
        } else {
          const msg = err instanceof Error ? err.message : "Failed to send message.";
          setErrorBanner({ code: "CHAT_ERROR", message: msg });
        }
      }
    } finally {
      setIsSending(false);
      currentJobIdRef.current = null;
      abortRef.current = null;
    }
  };

  const handleRegenerate = async (assistantIndex: number) => {
    for (let i = assistantIndex - 1; i >= 0; i--) {
      if (localMessages[i].role === "user") {
        await sendMessage(localMessages[i].content, {
          attachedIdOverride: localMessages[i].attached_image_id,
        });
        return;
      }
    }
  };

  const handleCopyResponse = async (id: string, text: string) => {
    await navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1600);
  };

  return (
    <div className="flex flex-col h-full">
      {/* Top Bar */}
      <header className="px-4 py-3 border-b border-slate-200 dark:border-slate-800/80 flex flex-wrap items-center justify-between gap-3 bg-white/60 dark:bg-[#080D1A]/60 backdrop-blur-md">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Select chat provider and model"
            value={`${selectedProvider}::${selectedModel}`}
            onChange={(e) => {
              const [prov, ...rest] = e.target.value.split("::");
              setSelectedProvider(prov);
              setSelectedModel(rest.join("::"));
            }}
            className="rounded-xl bg-slate-100 dark:bg-[#0B1222] border border-slate-300 dark:border-slate-700 px-3 py-1.5 text-xs font-medium"
          >
            {providers
              .filter((p) => p.supports_chat)
              .map((prov) => {
                const provModels = chatModels.filter((m) => m.provider === prov.id);
                if (!provModels.length) return null;
                return (
                  <optgroup
                    key={prov.id}
                    label={`${prov.display_name} (${prov.valid_keys > 0 ? `${prov.valid_keys} key OK` : prov.status.replace(/_/g, " ")})`}
                  >
                    {provModels.map((m) => (
                      <option key={`${prov.id}::${m.id}`} value={`${prov.id}::${m.id}`}>
                        {m.display_name} ·{" "}
                        {m.billing_tier === "free_tier_available"
                          ? "Free Tier"
                          : m.billing_tier === "credits_required"
                            ? "Credits Req"
                            : m.billing_tier === "custom"
                              ? "Custom"
                              : "Paid Only"}
                      </option>
                    ))}
                  </optgroup>
                );
              })}
          </select>

          {currentModelObj && (
            <span
              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                currentModelObj.billing_tier === "free_tier_available"
                  ? "bg-emerald-500/15 text-emerald-400 border border-emerald-500/30"
                  : "bg-amber-500/15 text-amber-400 border border-amber-500/30"
              }`}
            >
              {currentModelObj.billing_tier === "free_tier_available"
                ? "Free Tier Available"
                : currentModelObj.billing_tier === "credits_required"
                  ? "Credits Required"
                  : "Paid API"}
            </span>
          )}

          {activeProvObj && activeProvObj.valid_keys === 0 && (
            <button
              type="button"
              onClick={() =>
                onOpenAddKeyModal(
                  selectedProvider,
                  `${activeProvObj.display_name} has no validated key yet.`,
                  () => undefined
                )
              }
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] bg-blue-500/15 text-blue-400 border border-blue-500/30 hover:bg-blue-500/25"
            >
              <KeyRound className="w-3 h-3" />
              Configure Key
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          <select
            aria-label="Request routing mode"
            value={mode}
            onChange={(e) => setMode(e.target.value as typeof mode)}
            className="rounded-xl bg-slate-100 dark:bg-[#0B1222] border border-slate-300 dark:border-slate-700 px-2.5 py-1.5 text-xs"
          >
            <option value="auto">Smart Auto-Route</option>
            <option value="chat">Chat Only</option>
            <option value="code">Coding Assistant</option>
            <option value="image_generate">Generate Image (Paid)</option>
            <option value="image_edit">Edit Image (Paid)</option>
          </select>
          <button
            type="button"
            onClick={onGoToStudio}
            className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs border border-violet-500/40 bg-violet-500/10 text-violet-300 hover:bg-violet-500/20"
          >
            <Sparkles className="w-3.5 h-3.5" />
            Image Studio
          </button>
        </div>
      </header>

      {/* Message Feed */}
      <div className="flex-1 overflow-y-auto px-4 py-6 space-y-5">
        {localMessages.length === 0 && !streamingText ? (
          <div className="max-w-3xl mx-auto pt-8 space-y-6">
            <div className="text-center space-y-2">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs bg-blue-500/10 border border-blue-500/30 text-blue-400">
                <Sparkles className="w-3.5 h-3.5" />
                Intelligent Multi-Model Chat & Visual Studio
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">
                Welcome to NEXUS AI
              </h1>
              <p className="text-sm text-slate-500 dark:text-slate-400 max-w-xl mx-auto">
                Chat with verified Gemini, OpenAI, and Hugging Face models, route coding tasks cleanly, or launch paid image creation & reference-photo edits.
              </p>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              {[
                {
                  title: "Explain & Architect",
                  prompt: "Explain how SQLite WAL mode improves concurrency for local web apps.",
                  tag: "Chat (Free-Tier Eligible)",
                },
                {
                  title: "Code & Debug",
                  prompt: "Write a typed Python FastAPI endpoint with Pydantic validation and async error handling.",
                  tag: "Coding Mode",
                },
                {
                  title: "Cinematic Scene (Image Studio)",
                  prompt: "Generate a realistic futuristic city at night with rain reflections and electric blue neon.",
                  tag: "Image Gen (Paid API)",
                },
                {
                  title: "Portrait Reference Edit",
                  prompt: "Use my uploaded photo as a face reference for a cinematic superhero movie poster.",
                  tag: "Image Edit (Paid API)",
                },
              ].map((card) => (
                <button
                  key={card.title}
                  type="button"
                  onClick={() => setInput(card.prompt)}
                  className="glass-panel text-left rounded-2xl p-4 hover:border-blue-500/50 transition-all space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold">{card.title}</span>
                    <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-200 dark:bg-slate-800 text-slate-500 dark:text-slate-300">
                      {card.tag}
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 dark:text-slate-400 line-clamp-2">
                    {card.prompt}
                  </p>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="max-w-3xl mx-auto space-y-5">
            {localMessages.map((msg, idx) => (
              <div
                key={msg.id}
                className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div
                  className={`max-w-[88%] rounded-2xl px-4 py-3 space-y-2 ${
                    msg.role === "user"
                      ? "bg-gradient-to-br from-blue-600/90 to-indigo-700/90 text-white shadow-md"
                      : "glass-panel"
                  }`}
                >
                  {msg.role === "assistant" && (msg.intent || msg.model) && (
                    <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
                      {msg.intent && (
                        <span className="px-2 py-0.5 rounded-full bg-blue-500/15 text-blue-400 uppercase tracking-wider font-semibold">
                          {msg.intent.replace("_", " ")}
                        </span>
                      )}
                      {msg.provider && msg.model && (
                        <span className="font-mono">{msg.provider}/{msg.model}</span>
                      )}
                    </div>
                  )}

                  {msg.attached_image_id && (
                    <img
                      src={`/api/images/file/thumb_uploaded/${msg.attached_image_id}`}
                      alt="Uploaded reference"
                      loading="lazy"
                      className="w-28 h-28 object-cover rounded-xl border border-white/20"
                    />
                  )}

                  {msg.role === "user" ? (
                    <p className="text-sm whitespace-pre-wrap">{msg.content}</p>
                  ) : msg.status === "error" ? (
                    <div className="text-xs text-rose-400 flex items-start gap-2">
                      <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                      <span>{msg.error_message || "Generation failed."}</span>
                    </div>
                  ) : (
                    <MarkdownRenderer content={msg.content} />
                  )}

                  {msg.generated_image_id && (
                    <div className="space-y-2 pt-1">
                      <img
                        src={`/api/images/file/generated/${msg.generated_image_id}`}
                        alt="Generated artwork"
                        loading="lazy"
                        className="rounded-xl max-h-96 border border-slate-700/60"
                      />
                      <div className="flex items-center gap-2">
                        <a
                          href={`/api/images/download/${msg.generated_image_id}`}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs bg-blue-600/20 text-blue-300 border border-blue-500/30 hover:bg-blue-600/30"
                        >
                          <Download className="w-3.5 h-3.5" />
                          Download
                        </a>
                      </div>
                    </div>
                  )}

                  {msg.role === "assistant" && msg.status !== "error" && (
                    <div className="flex items-center gap-3 pt-1 text-[11px] text-slate-400">
                      <button
                        type="button"
                        onClick={() => handleCopyResponse(msg.id, msg.content)}
                        className="inline-flex items-center gap-1 hover:text-slate-200"
                      >
                        {copiedId === msg.id ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                        {copiedId === msg.id ? "Copied" : "Copy"}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleRegenerate(idx)}
                        disabled={isSending}
                        className="inline-flex items-center gap-1 hover:text-slate-200 disabled:opacity-40"
                      >
                        <RefreshCw className="w-3 h-3" />
                        Regenerate
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))}

            {streamingText && (
              <div className="flex justify-start">
                <div className="max-w-[88%] glass-panel rounded-2xl px-4 py-3 space-y-2">
                  {streamingRouting && (
                    <div className="flex items-center gap-2 text-[10px] text-slate-400">
                      <span className="px-2 py-0.5 rounded-full bg-blue-500/15 text-blue-400 uppercase font-semibold">
                        {streamingRouting.intent.replace("_", " ")}
                      </span>
                      <span className="font-mono">{streamingRouting.provider}/{streamingRouting.model}</span>
                    </div>
                  )}
                  <MarkdownRenderer content={streamingText} />
                </div>
              </div>
            )}

            {pendingConfirm && (
              <div className="glass-panel rounded-2xl p-4 border-amber-500/40 bg-amber-500/5 space-y-3">
                <div className="flex items-start gap-2.5 text-sm">
                  <Sparkles className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                  <div>
                    <p className="font-medium text-amber-300">Paid Image Confirmation Required</p>
                    <p className="text-xs text-slate-400 mt-0.5">{pendingConfirm.message}</p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      sendMessage(pendingConfirm.prompt, {
                        confirmPaid: true,
                        attachedIdOverride: pendingConfirm.attached_image_id ?? null,
                        modeOverride: pendingConfirm.intent === "image_editing" ? "image_edit" : "image_generate",
                      })
                    }
                    className="nexus-gradient-btn px-3.5 py-1.5 rounded-xl text-xs font-medium"
                  >
                    Confirm & Generate with {pendingConfirm.provider}/{pendingConfirm.model}
                  </button>
                  <button
                    type="button"
                    onClick={onGoToStudio}
                    className="px-3.5 py-1.5 rounded-xl text-xs border border-slate-300 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-800"
                  >
                    Open in Image Studio
                  </button>
                </div>
              </div>
            )}

            {errorBanner && (
              <div className="glass-panel rounded-2xl p-3.5 border-rose-500/40 bg-rose-500/10 flex flex-wrap items-center justify-between gap-3 text-xs text-rose-200">
                <div className="flex items-start gap-2">
                  <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                  <span>{errorBanner.message}</span>
                </div>
                {errorBanner.action === "ADD_NEW_API_KEY" && (
                  <button
                    type="button"
                    onClick={() =>
                      onOpenAddKeyModal(selectedProvider, errorBanner.message, () => undefined)
                    }
                    className="px-3 py-1.5 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/40 font-medium inline-flex items-center gap-1.5"
                  >
                    <KeyRound className="w-3.5 h-3.5" />
                    Add New API Key
                  </button>
                )}
              </div>
            )}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      {/* Prompt Composer */}
      <footer className="px-4 pb-4 pt-2">
        <div className="max-w-3xl mx-auto glass-panel rounded-2xl p-3 space-y-2">
          {attachedImage && (
            <div className="flex items-center gap-2.5 px-2 py-1.5 rounded-xl bg-slate-100 dark:bg-[#060913] border border-slate-300 dark:border-slate-700 w-fit">
              <img src={attachedImage.thumbUrl} alt="Attached" className="w-9 h-9 rounded-lg object-cover" />
              <span className="text-xs max-w-[180px] truncate">{attachedImage.name}</span>
              <button
                type="button"
                onClick={() => setAttachedImage(null)}
                className="text-slate-400 hover:text-rose-400"
                aria-label="Remove attachment"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          )}

          <textarea
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
              }
            }}
            placeholder="Message NEXUS AI, ask coding questions, or describe an image..."
            className="w-full bg-transparent resize-none outline-none text-sm placeholder:text-slate-400 px-1"
          />

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-200 dark:border-slate-800/80">
            <div className="flex items-center gap-1.5">
              <input
                ref={fileInputRef}
                type="file"
                accept=".png,.jpg,.jpeg,.webp"
                onChange={handleUploadFile}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploadingRef}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs hover:bg-slate-200/70 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300"
                title="Upload reference or vision image"
              >
                {uploadingRef ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Paperclip className="w-3.5 h-3.5" />}
                Attach Image
              </button>

              <button
                type="button"
                onClick={() => setMode((m) => (m === "image_generate" ? "auto" : "image_generate"))}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs transition-colors ${
                  mode === "image_generate"
                    ? "bg-violet-600/20 text-violet-300 border border-violet-500/40"
                    : "hover:bg-slate-200/70 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300"
                }`}
                title="Toggle explicit Image Generation mode"
              >
                <ImagePlus className="w-3.5 h-3.5" />
                Image Mode
              </button>

              <button
                type="button"
                onClick={handleToggleVoice}
                disabled={!speechSupported}
                title={speechSupported ? "Voice input (Web Speech API)" : "Voice input unavailable in this browser"}
                className={`inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl text-xs ${
                  listening
                    ? "bg-rose-500/20 text-rose-400"
                    : "hover:bg-slate-200/70 dark:hover:bg-slate-800 text-slate-500 dark:text-slate-400 disabled:opacity-40"
                }`}
              >
                {listening ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5" />}
                {speechSupported ? (listening ? "Listening..." : "Voice") : "Voice N/A"}
              </button>
            </div>

            <div className="flex items-center gap-2">
              <label className="hidden sm:inline-flex items-center gap-1 text-[10px] text-slate-400 cursor-pointer">
                <input
                  type="checkbox"
                  checked={consentChecked}
                  onChange={(e) => setConsentChecked(e.target.checked)}
                  className="rounded"
                />
                Photo consent
              </label>

              {isSending ? (
                <button
                  type="button"
                  onClick={handleStop}
                  className="px-3.5 py-2 rounded-xl text-xs font-medium bg-rose-600 hover:bg-rose-500 text-white inline-flex items-center gap-1.5"
                >
                  <Square className="w-3.5 h-3.5 fill-current" />
                  Stop
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => sendMessage()}
                  disabled={!input.trim()}
                  className="nexus-gradient-btn px-4 py-2 rounded-xl text-xs font-medium inline-flex items-center gap-1.5 disabled:opacity-50"
                >
                  <Send className="w-3.5 h-3.5" />
                  Send
                </button>
              )}
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
