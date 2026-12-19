"use client";

import { useEffect, useState } from "react";
import { ChevronDown } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import {
  extractUiCapabilityInfo,
  fetchStructuredCapabilityProfile,
  type StructuredCapabilityProfileResponse,
  type TriStateSupport,
} from "@/lib/model-capability-profile";
import type {
  CatalogModel,
  ModelCapabilityKey,
} from "@/features/settings/store/SettingsStore";
import { selectClass, selectOptionClass } from "./shared";

type Defaults = { tools: boolean; vision: boolean; json_output: boolean };

const ROWS: { key: ModelCapabilityKey; label: string }[] = [
  { key: "tools", label: "Tool calling" },
  { key: "vision", label: "Image input" },
  { key: "json_output", label: "JSON output" },
  { key: "reasoning", label: "Reasoning controls" },
];

function stateLabelKey(state: TriStateSupport): string {
  if (state === "supported") return "Supported";
  if (state === "unsupported") return "Not supported";
  return "Unknown";
}

/**
 * Per-model capability overrides.
 *
 * Each row is a three-way choice: follow DeepTutor's capability registry ("Auto",
 * shown with Supported / Not supported / Unknown plus evidence status), or
 * declare an explicit override.
 */
export function ModelCapabilityFields({
  binding,
  model,
  reasoningKnown,
  onChange,
}: {
  binding: string | undefined;
  model: CatalogModel;
  reasoningKnown: boolean;
  onChange: (key: ModelCapabilityKey, value: boolean | null) => void;
}) {
  const { t } = useTranslation();
  const [fetched, setFetched] = useState<{
    modelId: string;
    defaults: Defaults | null;
    structured: StructuredCapabilityProfileResponse | null;
  } | null>(null);
  const modelId = (model.model || "").trim();
  const activeFetched = fetched?.modelId === modelId ? fetched : null;

  useEffect(() => {
    if (!modelId) return;
    let cancelled = false;
    const controller = new AbortController();
    const handle = window.setTimeout(async () => {
      try {
        const structured = await fetchStructuredCapabilityProfile({
          binding,
          modelId,
          signal: controller.signal,
        });
        if (!cancelled && structured) {
          setFetched({ modelId, defaults: null, structured });
          return;
        }
        const response = await apiFetch(
          apiUrl("/api/settings/model-capabilities"),
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ binding: binding ?? "", model: modelId }),
            signal: controller.signal,
          },
        );
        if (!response.ok) return;
        const payload = (await response.json()) as { defaults?: Defaults };
        if (!cancelled && payload.defaults) {
          setFetched({ modelId, defaults: payload.defaults, structured: null });
        }
      } catch {
        // Leave Auto label at Unknown/unspecified; explicit overrides still work.
      }
    }, 250);
    return () => {
      cancelled = true;
      controller.abort();
      window.clearTimeout(handle);
    };
  }, [binding, modelId]);

  const autoInfo = (
    key: ModelCapabilityKey,
  ): { state: TriStateSupport; source: string; conflicted: boolean } => {
    if (activeFetched?.structured) {
      const info = extractUiCapabilityInfo(activeFetched.structured, key);
      return {
        state: info.state,
        source: info.evidenceSummary,
        conflicted: info.conflicted,
      };
    }
    if (key === "reasoning") {
      return {
        state: reasoningKnown ? "supported" : "unknown",
        source: reasoningKnown ? "upstream_builtin" : "unknown",
        conflicted: false,
      };
    }
    if (activeFetched?.defaults) {
      return {
        state: activeFetched.defaults[key] ? "supported" : "unsupported",
        source: "upstream_builtin",
        conflicted: false,
      };
    }
    return { state: "unknown", source: "unknown", conflicted: false };
  };

  return (
    <div className="sm:col-span-2">
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[12px] text-[var(--muted-foreground)]">
        <span>{t("Capabilities")}</span>
        {activeFetched?.structured && (
          <span className="font-mono text-[11px]">
            {t("Budget")}: {activeFetched.structured.budget_precision}
          </span>
        )}
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        {ROWS.map(({ key, label }) => {
          const declared = model.capabilities?.[key];
          const auto = autoInfo(key);
          const autoLabel = t("Auto ({{value}})", {
            value: t(stateLabelKey(auto.state)),
          });
          return (
            <label key={key} className="block">
              <span className="mb-1 block text-[11.5px] text-[var(--muted-foreground)]">
                {t(label)}
              </span>
              <span className="relative block">
                <select
                  className={selectClass}
                  value={declared === undefined ? "" : declared ? "yes" : "no"}
                  onChange={(event) => {
                    const next = event.target.value;
                    onChange(key, next === "" ? null : next === "yes");
                  }}
                >
                  <option className={selectOptionClass} value="">
                    {autoLabel}
                  </option>
                  <option className={selectOptionClass} value="yes">
                    {t("Supported")}
                  </option>
                  <option className={selectOptionClass} value="no">
                    {t("Not supported")}
                  </option>
                </select>
                <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--muted-foreground)]" />
              </span>
              {activeFetched?.structured && (
                <span className="mt-1 block truncate text-[10.5px] text-[var(--muted-foreground)]">
                  {t("Source")}:{" "}
                  {auto.source === "unknown" ? t("Unknown") : auto.source}
                  {auto.conflicted ? ` (${t("Unknown")})` : ""}
                </span>
              )}
            </label>
          );
        })}
      </div>
      <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--muted-foreground)]">
        {t(
          "Override what DeepTutor assumes about this model. Auto follows the built-in tables.",
        )}
      </p>
    </div>
  );
}
