"use client";

import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { apiUrl } from "@/lib/api";
import {
  knowledgeBaseFilePath,
  previewKnowledgeRetrieval,
  type RetrievalPreviewMode,
  type RetrievalPreviewResult,
} from "@/features/knowledge/api/client";

export default function KbRetrievalPreview({ kbName }: { kbName: string }) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<RetrievalPreviewMode>("keyword");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<RetrievalPreviewResult>();
  const modes = {
    keyword: t("kb.preview.keyword"),
    semantic: t("kb.preview.semantic"),
    hybrid: t("kb.preview.hybrid"),
    cahr: t("kb.preview.cahr"),
  };

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !query.trim()) return;
    setBusy(true);
    setError("");
    setResult(undefined);
    try {
      setResult(await previewKnowledgeRetrieval(kbName, query.trim(), mode));
    } catch (failure) {
      setError(failure instanceof Error && failure.message ? failure.message : t("kb.preview.unavailable"));
    } finally {
      setBusy(false);
    }
  }

  const preview = result?.preview;
  const inputStyle = "rounded-md border border-[var(--border)] bg-[var(--background)] px-3 py-2";

  return (
    <div className="space-y-4 text-sm">
      <form onSubmit={search} className="flex flex-wrap items-end gap-3">
        <label className="flex min-w-0 flex-[2_1_12rem] flex-col gap-1">
          {t("kb.preview.query")}
          <input className={inputStyle} value={query} maxLength={2000} required
            onChange={(event) => setQuery(event.target.value)} />
        </label>
        <label className="flex flex-col gap-1">
          {t("kb.preview.mode")}
          <select className={inputStyle} value={mode}
            onChange={(event) => setMode(event.target.value as RetrievalPreviewMode)}>
            {Object.entries(modes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !query.trim()}
          className="rounded-md bg-[var(--primary)] px-4 py-2 text-[var(--primary-foreground)] disabled:opacity-50">
          {busy ? t("kb.preview.waiting") : t("kb.preview.search")}
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {preview?.index && (
        <p>{t("kb.preview.index")} {preview.index.version} · {preview.index.model ?? t("kb.preview.model")}
          {preview.index.dimension ? ` · ${preview.index.dimension}D` : ""}</p>
      )}
      {preview && preview.sufficiency !== "SUFFICIENT" && (
        <p role="status">
          {preview.sufficiency === "RETRIEVAL_UNAVAILABLE"
            ? t("kb.preview.unavailable")
            : t("kb.preview.limited")}
        </p>
      )}
      {preview?.channels.semantic === "index_identity_unverified" && (
        <p role="alert">{t("kb.preview.unverified")}</p>
      )}
      {preview?.channels.semantic === "budget_exhausted" && (
        <p role="alert">{t("kb.preview.exhausted")}</p>
      )}
      {result?.sources.length ? (
        <ol className="space-y-2">
          {result.sources.map((source) => (
            <li key={source.chunk_id} className="rounded-md border border-[var(--border)] p-3">
              <a href={apiUrl(knowledgeBaseFilePath(kbName, source.source, source.document_version))} target="_blank"
                rel="noreferrer" className="break-words font-medium underline">
                {source.title}
              </a>
              {source.page && <span> · {t("kb.preview.page")} {source.page}</span>}
              <p className="mt-1 whitespace-pre-wrap break-words">{source.content}</p>
              <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                {Object.entries(source.retrieval_ranks)
                  .map(([path, rank]) => `${modes[path as RetrievalPreviewMode]} #${rank}`)
                  .join(" · ")}
              </p>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}
