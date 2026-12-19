import React from "react";
import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ModelCapabilityFields } from "@/components/settings/ModelCapabilityFields";

const mocks = vi.hoisted(() => ({ fetch: vi.fn() }));

vi.mock("@/lib/api", () => ({
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
  apiUrl: (url: string) => url,
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, args?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(args?.[name] ?? name)),
  }),
}));

describe("Phase 02.2 ModelCapabilityFields tri-state and provenance UI", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    mocks.fetch.mockReset();
  });

  it("displays Unknown explicitly for unverified custom models without defaulting to supported", async () => {
    mocks.fetch.mockResolvedValue({
      ok: true,
      json: async () => ({
        binding: "custom",
        model: "campus-llm",
        budget_precision: "exact_network",
        credentials_configured: true,
        domestic_provider: null,
        profile: {
          identity: {
            canonical_key: "llm:p1:m1",
            provider_id: "custom",
            profile_id: "p1",
            vendor_model_id: "campus-llm",
            display_name: "Campus LLM",
            protocol: "openai_chat",
            service_type: "llm",
            origin: "user_custom",
            status: "active",
            domestic_cn: true,
            budget_precision: "exact_network",
          },
          capabilities: {
            tool_calling: {
              capability: "tool_calling",
              state: "unknown",
              conflicted: false,
              conflict_detail: "",
              real_vendor_verified: false,
              evidences: [],
            },
            image_input: {
              capability: "image_input",
              state: "unsupported",
              conflicted: false,
              conflict_detail: "",
              real_vendor_verified: false,
              evidences: [
                {
                  capability: "image_input",
                  state: "unsupported",
                  evidence_type: "official_doc",
                  source: "Vendor docs",
                  source_url_or_version: "https://example.invalid",
                  checked_at: "2026-12-08",
                  verification_type: "official_documentation",
                  verification_result: "documented",
                },
              ],
            },
            structured_json_output: {
              capability: "structured_json_output",
              state: "supported",
              conflicted: false,
              conflict_detail: "",
              real_vendor_verified: false,
              evidences: [
                {
                  capability: "structured_json_output",
                  state: "supported",
                  evidence_type: "simulated_protocol_test",
                  source: "Local fixture",
                  source_url_or_version: "local://127.0.0.1",
                  checked_at: "2026-12-08",
                  verification_type: "local_protocol_simulation",
                  verification_result: "passed_local_only",
                },
              ],
            },
            reasoning_mode: {
              capability: "reasoning_mode",
              state: "unknown",
              conflicted: false,
              conflict_detail: "",
              real_vendor_verified: false,
              evidences: [],
            },
          },
          limits: {
            context_window: null,
            context_window_source: null,
            max_output_tokens: null,
            supported_embedding_dimensions: null,
            supported_reasoning_params: [],
            budget_precision: "exact_network",
          },
          cost_availability: {
            input_price: null,
            output_price: null,
            credentials_configured: true,
            auto_routing_eligible: true,
            availability_status: "available",
            known_limitations: [],
          },
          summary: {
            supported_count: 1,
            unsupported_count: 1,
            unknown_count: 2,
            conflicted_capabilities: [],
            real_vendor_verified_capabilities: [],
          },
        },
      }),
    });

    render(
      <ModelCapabilityFields
        binding="custom"
        model={{ id: "m1", name: "Campus", model: "campus-llm" }}
        reasoningKnown={false}
        onChange={() => {}}
      />,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(screen.getAllByText("Auto (Unknown)").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Auto (Not supported)")).toBeInTheDocument();
    expect(screen.getByText("Auto (Supported)")).toBeInTheDocument();
    expect(screen.getByText(/Budget: exact_network/)).toBeInTheDocument();
    expect(screen.getByText(/simulated_protocol_test/)).toBeInTheDocument();
    // Never leaks raw secret placeholders
    expect(document.body.textContent).not.toContain("sk-");

    vi.useRealTimers();
  });
});
