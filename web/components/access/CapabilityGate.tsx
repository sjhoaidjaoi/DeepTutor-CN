"use client";

import { useModules, moduleRouteAvailable } from "@/hooks/useModules";
import { useTranslation } from "react-i18next";
import { usePathname } from "next/navigation";

import { capabilityForPath } from "@/lib/capability-routes";

import { RequireCapability } from "./RequireCapability";

/**
 * Route-level gate: derives the required model capability from the current
 * pathname and locks the page when the user lacks it. Mounted once per authed
 * layout group, so direct-URL access to a gated feature is covered too.
 */
export default function CapabilityGate({
  children,
  route,
  memberTool,
}: {
  children: React.ReactNode;
  /** An embedded page must pass its own route's module and capability checks. */
  route?: "/learning/student" | "/knowledge-bases";
  memberTool?: "notes" | "community" | "closebook";
}) {
  const currentPath = usePathname();
  const pathname = route ?? currentPath ?? "";
  // These embedded tools work locally or on member data without inference.
  // Keep module availability and model-dependent routes under their original gates.
  const noInference = process.env.NEXT_PUBLIC_CN_COMMUNITY === "1" &&
    route === "/learning/student" && (memberTool === "notes" || memberTool === "community" || memberTool === "closebook");
  const capability = noInference ? null : capabilityForPath(pathname);
  const { modules, error, reload } = useModules();
  const { t } = useTranslation();
  if (error) return <button onClick={reload}>{t("Retry")}</button>;
  if (!modules) return <div aria-busy="true">{t("Loading...")}</div>;
  if (!moduleRouteAvailable(pathname, modules)) {
    return <p className="p-6">{t("This module is not installed or is disabled.")}</p>;
  }
  return (
    <RequireCapability capability={capability}>{children}</RequireCapability>
  );
}
