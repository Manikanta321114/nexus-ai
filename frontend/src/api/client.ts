import type {
  ApiKeyEntry,
  AuthStatus,
  ChatMessage,
  Conversation,
  CostEstimate,
  GalleryItem,
  ModelDescriptor,
  ProviderDescriptor,
  StorageStats,
  StyleOption,
  UsageDashboard,
  UserSettings,
} from "../types/nexus";

export class ApiError extends Error {
  status: number;
  errorCode: string;
  action?: string;
  retryAfterSeconds?: number;
  estimate?: CostEstimate;

  constructor(
    status: number,
    message: string,
    errorCode = "API_ERROR",
    extra?: { action?: string; retryAfterSeconds?: number; estimate?: CostEstimate }
  ) {
    super(message);
    this.status = status;
    this.errorCode = errorCode;
    this.action = extra?.action;
    this.retryAfterSeconds = extra?.retryAfterSeconds;
    this.estimate = extra?.estimate;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "include",
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      payload = await res.text();
    }
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? (payload as { detail: unknown }).detail
        : payload;
    if (detail && typeof detail === "object") {
      const d = detail as Record<string, unknown>;
      throw new ApiError(
        res.status,
        String(d.message || "Request failed"),
        String(d.error_code || "API_ERROR"),
        {
          action: d.action ? String(d.action) : undefined,
          retryAfterSeconds:
            typeof d.retry_after_seconds === "number" ? d.retry_after_seconds : undefined,
          estimate: d.estimate as CostEstimate | undefined,
        }
      );
    }
    throw new ApiError(res.status, String(detail || `HTTP ${res.status}`));
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<{ status: string; master_key_protection: string; auth_mode: string }>("/api/health"),

  // Auth
  authStatus: () => request<AuthStatus>("/api/auth/status"),
  authSetup: (username: string, password: string) =>
    request<{ authenticated: boolean; username: string }>("/api/auth/setup", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  authLogin: (username: string, password: string) =>
    request<{ authenticated: boolean; username: string }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  authLogout: () => request<{ authenticated: boolean }>("/api/auth/logout", { method: "POST" }),

  // Providers, Models & Key Manager
  getProviders: () => request<{ providers: ProviderDescriptor[] }>("/api/providers"),
  getModels: (params?: { provider?: string; capability?: string }) => {
    const qs = new URLSearchParams();
    if (params?.provider) qs.set("provider", params.provider);
    if (params?.capability) qs.set("capability", params.capability);
    const q = qs.toString();
    return request<{ models: ModelDescriptor[] }>(`/api/models${q ? `?${q}` : ""}`);
  },
  getKeys: (provider?: string) =>
    request<{ keys: ApiKeyEntry[] }>(`/api/keys${provider ? `?provider=${encodeURIComponent(provider)}` : ""}`),
  validateCandidateKey: (body: { provider: string; api_key: string; base_url?: string | null }) =>
    request<{
      status: string;
      detail: string;
      accessible_models_count: number;
      accessible_models_sample: string[];
      official_quota_info: Record<string, unknown>;
    }>("/api/keys/validate", { method: "POST", body: JSON.stringify(body) }),
  addKey: (body: {
    provider: string;
    label: string;
    api_key: string;
    priority: number;
    base_url?: string | null;
    validate_now?: boolean;
  }) =>
    request<{ key: ApiKeyEntry; validation: { status: string; detail: string } | null }>("/api/keys", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateKey: (
    keyId: string,
    body: { label?: string; priority?: number; is_enabled?: boolean; api_key?: string; base_url?: string | null; validate_now?: boolean }
  ) => request<{ key: ApiKeyEntry }>(`/api/keys/${keyId}`, { method: "PATCH", body: JSON.stringify(body) }),
  validateSavedKey: (keyId: string) =>
    request<{ key: ApiKeyEntry; validation: { status: string; detail: string } }>(`/api/keys/${keyId}/validate`, {
      method: "POST",
    }),
  deleteKey: (keyId: string) =>
    request<{ deleted: boolean; revocation_guidance: string }>(`/api/keys/${keyId}`, { method: "DELETE" }),
  testProvider: (body: { provider: string; key_id?: string }) =>
    request<{ provider: string; status: string; detail: string; accessible_models_count: number }>(
      "/api/providers/test",
      { method: "POST", body: JSON.stringify(body) }
    ),

  // Conversations & Chat
  listConversations: () => request<{ conversations: Conversation[] }>("/api/conversations"),
  createConversation: (body?: { title?: string; active_provider?: string; active_model?: string }) =>
    request<{ conversation: Conversation }>("/api/conversations", {
      method: "POST",
      body: JSON.stringify(body || {}),
    }),
  getConversation: (id: string) =>
    request<{ conversation: Conversation; messages: ChatMessage[] }>(`/api/conversations/${id}`),
  renameConversation: (id: string, title: string) =>
    request<{ id: string; title: string }>(`/api/conversations/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    }),
  deleteConversation: (id: string) =>
    request<{ deleted: boolean }>(`/api/conversations/${id}`, { method: "DELETE" }),
  chatSync: (body: {
    conversation_id?: string | null;
    message: string;
    provider?: string;
    model?: string;
    mode?: string;
    attached_image_id?: string | null;
    confirm_paid?: boolean;
  }) => request<Record<string, unknown>>("/api/chat", { method: "POST", body: JSON.stringify(body) }),
  cancelJob: (jobId: string) =>
    request<{ job_id: string; cancelled: boolean }>(`/api/jobs/${jobId}/cancel`, { method: "POST" }),

  // Images & Gallery
  getStyles: () => request<{ styles: StyleOption[] }>("/api/images/styles"),
  estimateImageCost: (body: {
    provider: string;
    model: string;
    resolution?: string | null;
    quality?: string | null;
    num_images: number;
  }) => request<CostEstimate>("/api/images/estimate-cost", { method: "POST", body: JSON.stringify(body) }),
  uploadImage: (file: File, consentAcknowledged: boolean) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("consent_acknowledged", consentAcknowledged ? "true" : "false");
    return request<{ image: GalleryItem }>("/api/images/upload", { method: "POST", body: fd });
  },
  generateImage: (body: Record<string, unknown>, signal?: AbortSignal) =>
    request<{ images: GalleryItem[] }>("/api/images/generate", {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  editImage: (body: Record<string, unknown>, signal?: AbortSignal) =>
    request<{ images: GalleryItem[] }>("/api/images/edit", {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  getGallery: (kind = "all", limit = 24, offset = 0) =>
    request<{ items: GalleryItem[]; total: number; limit: number; offset: number }>(
      `/api/images/gallery?kind=${encodeURIComponent(kind)}&limit=${limit}&offset=${offset}`
    ),
  deleteImage: (kind: "generated" | "uploaded", id: string) =>
    request<{ deleted: boolean }>(`/api/images/${kind}/${id}`, { method: "DELETE" }),

  // Capability Test Lab
  runCapabilityTest: (body: {
    provider: string;
    model_id: string;
    test_type: "auth" | "text_chat" | "image_generate" | "image_edit";
    prompt?: string;
    source_upload_id?: string | null;
    confirm_paid?: boolean;
  }) => request<Record<string, unknown>>("/api/capability-test/run", { method: "POST", body: JSON.stringify(body) }),

  // Settings, Usage & Storage
  getSettings: () => request<{ settings: UserSettings }>("/api/settings"),
  updateSettings: (body: Partial<UserSettings>) =>
    request<{ settings: UserSettings }>("/api/settings", { method: "PUT", body: JSON.stringify(body) }),
  getUsage: () => request<UsageDashboard>("/api/usage"),
  getStorage: () => request<StorageStats>("/api/storage"),
};

export interface StreamHandlers {
  onJob?: (data: { job_id: string; conversation_id: string }) => void;
  onRouting?: (data: { intent: string; provider: string; model: string; reason: string }) => void;
  onToken?: (delta: string) => void;
  onImage?: (data: {
    generated_image_id: string;
    url: string;
    thumb_url: string;
    download_url: string;
    provider: string;
    model: string;
    width: number;
    height: number;
  }) => void;
  onConfirmPaidImage?: (data: {
    intent: string;
    provider: string;
    model: string;
    attached_image_id?: string;
    prompt: string;
    message: string;
  }) => void;
  onUsage?: (data: Record<string, unknown>) => void;
  onDone?: (data: { conversation_id: string; message?: ChatMessage; awaiting_confirmation?: boolean }) => void;
  onError?: (err: { error_code: string; message: string; action?: string; retry_after_seconds?: number }) => void;
}

export async function streamChat(
  body: {
    conversation_id?: string | null;
    message: string;
    provider: string;
    model: string;
    mode: string;
    attached_image_id?: string | null;
    confirm_paid?: boolean;
  },
  handlers: StreamHandlers,
  signal: AbortSignal
): Promise<void> {
  const res = await fetch("/api/chat/stream", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });

  if (!res.ok || !res.body) {
    throw new ApiError(res.status, `Stream connection failed (${res.status})`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchBlock = (rawBlock: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of rawBlock.split("\n")) {
      if (line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = (line.startsWith("event: ") ? line.slice(7) : line.slice(6)).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.startsWith("data: ") ? line.slice(6) : line.slice(5));
      }
    }
    const dataStr = dataLines.join("\n").trim();
    if (!dataStr) return;
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(dataStr) as Record<string, unknown>;
    } catch {
      handlers.onError?.({
        error_code: "STREAM_PARSE_ERROR",
        message: "Received an unexpected malformed event frame from stream.",
      });
      return;
    }
    if (eventName === "job") handlers.onJob?.(parsed as Parameters<NonNullable<StreamHandlers["onJob"]>>[0]);
    else if (eventName === "routing") handlers.onRouting?.(parsed as Parameters<NonNullable<StreamHandlers["onRouting"]>>[0]);
    else if (eventName === "token") handlers.onToken?.(String(parsed.delta || ""));
    else if (eventName === "image") handlers.onImage?.(parsed as Parameters<NonNullable<StreamHandlers["onImage"]>>[0]);
    else if (eventName === "confirm_paid_image") handlers.onConfirmPaidImage?.(parsed as Parameters<NonNullable<StreamHandlers["onConfirmPaidImage"]>>[0]);
    else if (eventName === "usage") handlers.onUsage?.(parsed);
    else if (eventName === "done") handlers.onDone?.(parsed as Parameters<NonNullable<StreamHandlers["onDone"]>>[0]);
    else if (eventName === "error") handlers.onError?.(parsed as Parameters<NonNullable<StreamHandlers["onError"]>>[0]);
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

    let sepIdx = buffer.indexOf("\n\n");
    while (sepIdx !== -1) {
      const rawBlock = buffer.slice(0, sepIdx);
      buffer = buffer.slice(sepIdx + 2);
      if (rawBlock.trim()) {
        dispatchBlock(rawBlock);
      }
      sepIdx = buffer.indexOf("\n\n");
    }
  }
  const trailing = buffer + decoder.decode();
  if (trailing.trim()) {
    dispatchBlock(trailing);
  }
}
