'use client'

import { BookOpen, CheckCircle2, Eye, Layers, ShieldCheck } from 'lucide-react'
import type { PhotoVerification } from '@/lib/course-library'

type TraceStep = {
  role: string
  model: string
  fallback_from?: string | null
  elapsed_ms: number
}

function modelLabel(id: string) {
  if (id.startsWith('doubao-')) return '豆包'
  if (id.startsWith('deepseek-')) return 'DeepSeek'
  if (id.startsWith('qwen')) return '通义千问'
  return id
}

export function VerificationCard({
  roles = [],
  trace,
  verification,
  refsCount = 0,
  searched = false,
  switched = false,
  summaryLabel = '协作详情',
}: {
  roles?: string[]
  trace?: TraceStep[]
  verification?: PhotoVerification
  refsCount?: number
  searched?: boolean
  switched?: boolean
  summaryLabel?: string
}) {
  const models = trace?.map(t => modelLabel(t.model)) ?? []
  const roleList = verification?.roles?.length ? verification.roles : roles
  const joinedRoles = roleList.join(' ')
  const crossModel =
    verification?.cross_model ??
    (new Set(models).size > 1 ||
      ['千问', 'DeepSeek', '豆包'].filter(name => joinedRoles.includes(name)).length > 1)
  const deterministic =
    verification?.deterministic_check ??
    /本机|精确|矩阵|像素|条件检查|核对/.test(joinedRoles)
  const dualView = verification?.dual_view ?? joinedRoles.includes('双视图')

  return (
    <div className="mb-3 space-y-2">
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        {refsCount > 0 ? (
          <span className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 font-medium text-[#225fb3]">
            <BookOpen size={12} />
            已参考教材 · {refsCount} 处
          </span>
        ) : searched ? (
          <span className="inline-flex items-center gap-1 rounded-full border border-border bg-muted px-2.5 py-0.5 text-muted-foreground">
            教材未匹配 · 通用回答
          </span>
        ) : null}
        {crossModel && (
          <span className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 font-medium text-[#225fb3]">
            <Layers size={12} />
            {roleList.includes('核验') ? '跨模型复核' : '跨模型协作'}
          </span>
        )}
        {dualView && (
          <span className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 font-medium text-sky-800">
            <Eye size={12} />
            双视图识图
          </span>
        )}
        {deterministic && (
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-800">
            <ShieldCheck size={12} />
            本机精确验算
          </span>
        )}
        {switched && (
          <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-amber-800">
            已切换备用模型
          </span>
        )}
      </div>

      {(trace?.length || roleList.length > 0) && (
        <details className="min-w-0 rounded-xl border border-border bg-muted/30 px-3 py-1.5 text-xs text-muted-foreground">
          <summary className="cursor-pointer font-medium hover:text-foreground">
            {roleList.length ? roleList.join(' → ') + ' · ' : ''}
            {summaryLabel}
          </summary>
          <ol className="my-2 space-y-1.5 border-l-2 border-[#225fb3]/40 pl-3">
            {models.length > 0 && (
              <li className="font-medium text-foreground">{models.join(' → ')}</li>
            )}
            {trace?.length
              ? trace.map((t, i) => (
                  <li key={i} className="flex flex-wrap items-center gap-x-2 break-words">
                    <CheckCircle2 size={12} className="shrink-0 text-[#225fb3]" />
                    <span className="font-medium text-foreground">{t.role}</span>
                    <span>
                      {t.fallback_from ? modelLabel(t.fallback_from) + ' 暂时不可用，切换至 ' : ''}
                      {t.model} · {(t.elapsed_ms / 1000).toFixed(2)} 秒
                    </span>
                  </li>
                ))
              : roleList.map((role, i) => (
                  <li key={i} className="flex flex-wrap items-center gap-x-2 break-words">
                    <CheckCircle2
                      size={12}
                      className={
                        /本机|精确|矩阵|像素|核对/.test(role)
                          ? 'shrink-0 text-emerald-700'
                          : 'shrink-0 text-[#225fb3]'
                      }
                    />
                    <span
                      className={
                        /本机|精确|矩阵|像素|核对/.test(role)
                          ? 'font-semibold text-emerald-800'
                          : 'text-foreground'
                      }
                    >
                      {role}
                    </span>
                  </li>
                ))}
          </ol>
          {verification?.summary && (
            <p className="mt-1 rounded-lg bg-background px-2.5 py-1.5 text-foreground">
              {verification.summary}
            </p>
          )}
          {verification?.verified_facts && (
            <p className="mt-1 whitespace-pre-wrap rounded-lg bg-emerald-50/70 px-2.5 py-1.5 text-emerald-900">
              本机核验摘要：{verification.verified_facts}
            </p>
          )}
        </details>
      )}
    </div>
  )
}
