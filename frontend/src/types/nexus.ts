export type BillingTier = "free_tier_available" | "paid_only" | "credits_required" | "custom";

export type KeyStatus =
  | "awaiting_validation"
  | "valid"
  | "invalid"
  | "quota_exhausted"
  | "rate_limited"
  | "permission_denied"
  | "provider_unavailable";

export interface ImageParameterSchema {
  supports_negative_prompt: boolean;
  aspect_ratios: string[];
  resolutions: string[];
  sizes: string[];
  max_num_images: number;
  qualities: string[];
  thinking_levels: string[];
  backgrounds: string[];
  supports_reference_images: boolean;
  max_reference_images: number;
  supports_image_edit: boolean;
  supports_style_prompting: boolean;
  supports_cancellation: boolean;
  pricing_note: string;
  estimated_usd_per_image: Record<string, number>;
}

export interface ProviderDescriptor {
  id: string;
  display_name: string;
  billing_tier: BillingTier;
  free_tier_summary: string;
  paid_only_summary: string;
  key_prefix_hint: string;
  revocation_url: string;
  docs_url: string;
  supports_custom_base_url: boolean;
  supports_live_model_discovery: boolean;
  supports_chat: boolean;
  supports_image_generation: boolean;
  supports_image_edit: boolean;
  status: string;
  last_tested_at: string | null;
  last_error: string | null;
  total_keys: number;
  valid_keys: number;
}

export interface ModelDescriptor {
  id: string;
  provider: string;
  display_name: string;
  description: string;
  billing_tier: BillingTier;
  free_quota_note: string;
  paid_only_note: string;
  gated_status: string;
  supports_text_chat: boolean;
  supports_streaming: boolean;
  supports_vision_input: boolean;
  supports_image_generation: boolean;
  supports_image_edit: boolean;
  supports_reference_images: boolean;
  max_reference_images: number;
  parameter_schema: ImageParameterSchema | null;
  context_window: number | null;
  live_available: boolean | null;
  supported_methods?: string[];
  metadata_source?: string;
  last_verified?: string;
}

export interface ApiKeyEntry {
  id: string;
  provider: string;
  label: string;
  masked_key: string;
  priority: number;
  is_enabled: boolean;
  status: KeyStatus;
  status_detail: string | null;
  account_group: string | null;
  cooldown_until: string | null;
  last_validated_at: string | null;
  accessible_models_count: number;
  official_quota_info: Record<string, unknown>;
  base_url: string | null;
  source: string;
  local_request_count: number;
  local_success_count: number;
  local_error_count: number;
  local_input_tokens: number;
  local_output_tokens: number;
  local_image_count: number;
  local_estimated_cost_usd: number;
  created_at: string;
}

export interface Conversation {
  id: string;
  title: string;
  active_provider: string | null;
  active_model: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  intent: string | null;
  provider: string | null;
  model: string | null;
  api_key_id: string | null;
  attached_image_id: string | null;
  generated_image_id: string | null;
  status: string;
  error_code: string | null;
  error_message: string | null;
  token_usage: Record<string, unknown> | null;
  created_at: string;
}

export interface GalleryItem {
  id: string;
  kind: "generated" | "uploaded";
  mode?: string;
  prompt?: string;
  negative_prompt?: string | null;
  style_preset?: string | null;
  provider?: string;
  model?: string;
  aspect_ratio?: string | null;
  resolution?: string | null;
  size?: string | null;
  quality?: string | null;
  original_filename?: string;
  width: number;
  height: number;
  mime_type: string;
  estimated_cost_usd?: number;
  source_upload_id?: string | null;
  exif_stripped?: boolean;
  url: string;
  thumb_url: string;
  download_url?: string;
  metadata?: Record<string, unknown>;
  created_at: string;
}

export interface UserSettings {
  theme: "dark" | "light";
  default_chat_provider: string;
  default_chat_model: string;
  default_image_provider: string;
  default_image_model: string;
  stream_responses: boolean;
  smart_routing: boolean;
  warn_before_paid_generation: boolean;
  updated_at: string;
}

export interface CostEstimate {
  provider: string;
  model: string;
  display_name: string;
  billing_tier: BillingTier;
  is_paid: boolean;
  estimated_cost_usd: number | null;
  pricing_note: string;
  warning_message: string;
}

export interface UsageDashboard {
  key_pool_summary: {
    total_keys: number;
    disabled_keys?: number;
    valid_keys: number;
    invalid_keys: number;
    cooling_down_keys: number;
    quota_exhausted_keys: number;
    awaiting_validation_keys: number;
    permission_denied_keys: number;
  };
  providers: Array<{
    id: string;
    display_name: string;
    billing_tier: BillingTier;
    status: string;
    last_tested_at: string | null;
    last_error: string | null;
    free_tier_summary: string;
    paid_only_summary: string;
  }>;
  keys: Array<{
    id: string;
    provider: string;
    label: string;
    masked_key: string;
    priority: number;
    is_enabled: boolean;
    status: KeyStatus;
    status_detail: string | null;
    cooldown_seconds_remaining: number;
    last_validated_at: string | null;
    local_counts: {
      requests: number;
      successes: number;
      errors: number;
      images_generated: number;
      estimated_cost_usd: number;
    };
    provider_reported: {
      input_tokens: number;
      output_tokens: number;
      official_quota_info: Record<string, unknown>;
    };
  }>;
  usage_breakdown: {
    provider_reported: {
      requests: number;
      input_tokens: number;
      output_tokens: number;
      images: number;
      estimated_cost_usd: number;
    };
    local_estimate: {
      requests: number;
      input_tokens: number;
      output_tokens: number;
      images: number;
      estimated_cost_usd: number;
    };
    note: string;
  };
  recent_events: Array<{
    id: string;
    provider: string;
    model: string;
    key_label: string | null;
    operation: string;
    status: string;
    usage_source: string;
    input_tokens: number;
    output_tokens: number;
    image_count: number;
    estimated_cost_usd: number;
    latency_ms: number;
    retries: number;
    cancelled: boolean;
    error_code: string | null;
    created_at: string;
  }>;
}

export interface StorageStats {
  uploaded_count: number;
  generated_count: number;
  uploads_bytes: number;
  generated_bytes: number;
  thumbs_bytes: number;
  database_bytes: number;
  total_bytes: number;
}

export interface AuthStatus {
  auth_required: boolean;
  authenticated: boolean;
  deployment_mode: string;
  password_configured: boolean;
  username: string | null;
}

export interface StyleOption {
  id: string;
  label: string;
  prompt_cue: string;
}
