"use client";

import { Lock } from "lucide-react";
import { useTranslation } from "react-i18next";

import { CAPABILITY_LABEL, type Capability } from "@/lib/capability-routes";

import { useCapabilityAccess } from "./CapabilityAccessContext";

/**
 * Full-surface "this feature is locked" notice. Shown in place of a feature
 * page when the current user lacks the required model capability. Never hides
 * the feature — it explains why it is unavailable and what to do.
 */
export function LockedFeatureNotice({
  capability,
}: {
  capability: Capability;
}) {
  const { t } = useTranslation();
  const modelLabel = t(CAPABILITY_LABEL[capability]);
  if (process.env.NEXT_PUBLIC_CN_COMMUNITY === "1" && capability === "llm") {
    return (
      <div className="col-span-full row-start-4 grid h-full w-full place-content-center gap-4 p-6 text-center">
        <h2 className="text-xl font-semibold">当前账号未分配模型</h2>
        <p className="text-sm text-muted-foreground">社区交流和个人笔记可以直接使用。</p>
        <div className="flex justify-center gap-5 text-primary">
          <a href="/learning/practice#community">进入学习社区</a>
          <a href="/learning/practice#notes">打开我的笔记</a>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full w-full items-center justify-center p-6">
      <div className="flex max-w-md flex-col items-center gap-4 rounded-2xl border border-[var(--border)] bg-[var(--secondary)]/40 px-8 py-10 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-[var(--background)] text-[var(--muted-foreground)]">
          <Lock size={20} strokeWidth={1.8} />
        </div>
        <h2 className="text-base font-semibold text-[var(--foreground)]">
          {t("Feature locked")}
        </h2>
        <p className="text-sm leading-relaxed text-[var(--muted-foreground)]">
          {t(
            "Your account doesn't have {{model}} assigned yet. Please contact your administrator to get access.",
            { model: modelLabel },
          )}
        </p>
      </div>
    </div>
  );
}

/**
 * Renders {children} only when the user has the required capability; otherwise
 * renders the locked notice. Pass capability=null to never gate.
 */
export function RequireCapability({
  capability,
  children,
}: {
  capability: Capability | null;
  children: React.ReactNode;
}) {
  const { has } = useCapabilityAccess();
  if (capability && !has(capability)) {
    return <LockedFeatureNotice capability={capability} />;
  }
  return <>{children}</>;
}
