import { apiFetch, apiUrl } from "@/lib/api";
import type { ModelCapabilityKey } from "@/features/settings/store/SettingsStore";

export type TriStateSupport = "supported" | "unsupported" | "unknown";

export type CapabilityEvidenceItem = {
  capability: string;
  state: TriStateSupport;
  evidence_type: string;
  source: string;
  source_url_or_version: string;
  checked_at: string;
  verification_type: string;
  verification_result: string;
  known_limitations?: string;
};

export type CapabilityRecordItem = {
  capability: string;
  state: TriStateSupport;
  conflicted: boolean;
  conflict_detail: string;
  real_vendor_verified: boolean;
  evidences: CapabilityEvidenceItem[];
};

export type DomesticProviderSummary = {
  provider_id: string;
  display_name: string;
  chinese_name: string;
  tier: string;
  domestic_cn: boolean;
  budget_precision: string;
  known_limitations: string[];
};

export type StructuredCapabilityProfileResponse = {
  binding: string;
  model: string;
  budget_precision: string;
  credentials_configured: boolean;
  domestic_provider: DomesticProviderSummary | null;
  profile: {
    identity: {
      canonical_key: string;
      provider_id: string;
      profile_id: string;
      vendor_model_id: string;
      display_name: string;
      protocol: string;
      service_type: string;
      origin: string;
      status: string;
      domestic_cn: boolean;
      budget_precision: string;
    };
    capabilities: Record<string, CapabilityRecordItem>;
    limits: {
      context_window: number | null;
      context_window_source: string | null;
      max_output_tokens: number | null;
      supported_embedding_dimensions: number[] | null;
      supported_reasoning_params: string[];
      budget_precision: string;
    };
    cost_availability: {
      input_price: number | null;
      output_price: number | null;
      credentials_configured: boolean;
      auto_routing_eligible: boolean;
      availability_status: string;
      known_limitations: string[];
    };
    summary: {
      supported_count: number;
      unsupported_count: number;
      unknown_count: number;
      conflicted_capabilities: string[];
      real_vendor_verified_capabilities: string[];
    };
  };
};

export const UI_KEY_TO_CANONICAL_CAPABILITY: Record<ModelCapabilityKey, string> = {
  tools: "tool_calling",
  vision: "image_input",
  json_output: "structured_json_output",
  reasoning: "reasoning_mode",
};

export type ResolvedUiCapabilityInfo = {
  state: TriStateSupport;
  evidenceSummary: string;
  conflicted: boolean;
  realVendorVerified: boolean;
};

export function extractUiCapabilityInfo(
  payload: StructuredCapabilityProfileResponse | null,
  key: ModelCapabilityKey,
): ResolvedUiCapabilityInfo {
  const canonical = UI_KEY_TO_CANONICAL_CAPABILITY[key];
  const rec = payload?.profile?.capabilities?.[canonical];
  if (!rec) {
    return {
      state: "unknown",
      evidenceSummary: "unknown",
      conflicted: false,
      realVendorVerified: false,
    };
  }
  const sources = [...new Set(rec.evidences.map((item) => item.evidence_type))];
  const evidenceSummary = sources.length ? sources.join(" + ") : "unknown";
  return {
    state: rec.state,
    evidenceSummary,
    conflicted: rec.conflicted,
    realVendorVerified: rec.real_vendor_verified,
  };
}

export async function fetchStructuredCapabilityProfile({
  binding,
  modelId,
  profileId = "",
  serviceType = "llm",
  signal,
}: {
  binding: string | undefined;
  modelId: string;
  profileId?: string;
  serviceType?: string;
  signal?: AbortSignal;
}): Promise<StructuredCapabilityProfileResponse | null> {
  if (!modelId.trim()) return null;
  const response = await apiFetch(
    apiUrl("/api/settings/model-capability-profile"),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        binding: binding ?? "",
        model: modelId,
        profile_id: profileId,
        service_type: serviceType,
      }),
      signal,
    },
  );
  if (!response.ok) return null;
  const payload =
    (await response.json()) as Partial<StructuredCapabilityProfileResponse>;
  if (!payload?.profile?.capabilities) return null;
  return payload as StructuredCapabilityProfileResponse;
}
