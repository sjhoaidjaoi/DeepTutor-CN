import { useContext } from 'react'
import { LandingMode, LaunchCards } from './StudyLanding'
import { useTranslation } from 'react-i18next'
import { ArrowRight, CalendarClock, ChevronDown, Loader2, RefreshCw } from 'lucide-react'
import { agendaTime } from '@/components/student/agenda'
import type { DailyReview } from './DailyReviewContext'

type Action = {
  title: string
  label: string
  run?: () => void
  href?: string
}
type Props = {
  daily: DailyReview
  plan?: string
  training?: () => void
  openBank: () => void
  drafts: number
  revisions: number
  deadline: { at: string; name: string } | null
  link: (hash: string) => string
}

export function NextAction({
  daily,
  plan,
  training,
  drafts,
  revisions,
  deadline,
  link,
  openBank,
}: Props) {
  const { t } = useTranslation()
  const landing = useContext(LandingMode)
  const due = daily.summary?.due
  const actions: Action[] = []
  const error = daily.summaryError || daily.queueError
  if (!error && due === undefined) {
    actions.push({ title: '正在读取复习数量…', label: '查看题库', run: openBank })
  } else if (error) {
    actions.push({
      title: daily.summaryError ? '暂时无法读取复习数量' : '复习题目加载失败',
      label: t('Retry'),
      run: daily.retry,
    })
  } else if (due && !daily.notice) {
    actions.push({
      title: '到期 ' + due + ' 题' + (due > 20 ? '，本组最多 20 题' : ''),
      label: t("Start today's review"),
      run: daily.start,
    })
  }
  const review = landing && actions.shift()
  if (plan && training) actions.push({ title: plan, label: '查看复习计划', run: training })
  if (drafts)
    actions.push({ title: drafts + ' 套试卷尚未完成', label: '继续作答', href: link('exams') })
  if (revisions)
    actions.push({
      title: revisions + ' 篇写作与翻译待订正',
      label: '去订正',
      href: link('exams?tab=revise'),
    })
  if (landing)
    return <LaunchCards actions={actions} training={training} deadline={deadline && {title: deadline.name + ' · ' + agendaTime(deadline.at) + ' 截止', href: link('schedule?day=' + encodeURIComponent(deadline.at))}}
      review={review || {title: daily.notice || '今天没有到期题目', label: '查看题库', run: openBank}}
      busy={daily.starting} error={!!error} />
  const today = !!error || due !== 0 || !actions.length
  const main = actions.shift() ?? {
    title: daily.notice || '今天没有到期题目',
    label: '查看题库',
    run: openBank,
  }
  const primary =
    'inline-flex min-h-10 shrink-0 items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-60'
  return (
    <nav
      aria-label="接下来做什么"
      className="daily-next mx-auto w-full max-w-3xl px-3 pt-2 sm:px-6"
    >
      <div className="rounded-2xl border border-border bg-card px-3 py-3 shadow-sm sm:px-5">
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 text-xs font-medium text-primary">
              <CalendarClock size={15} />
              {today ? t("Today's review") : '继续学习'}
            </div>
            <p className="mt-1 text-sm font-semibold leading-5" role={error ? 'alert' : 'status'}>
              {main.title}
            </p>
          </div>
          {main.href ? (
            <a data-next-action href={main.href} className={primary}>
              {main.label}
              <ArrowRight size={16} />
            </a>
          ) : (
            <button
              data-next-action
              type="button"
              className={primary}
              disabled={daily.starting}
              onClick={main.run}
            >
              {daily.starting ? (
                <Loader2 size={16} className="animate-spin" />
              ) : error ? (
                <RefreshCw size={16} />
              ) : null}
              {daily.starting ? t('Loading…') : main.label}
            </button>
          )}
        </div>
        {daily.notice && daily.notice !== main.title && (
          <p role="status" className="mt-2 text-xs text-muted-foreground">
            {daily.notice}
          </p>
        )}
        {deadline && (
          <a
            className="mt-2 flex items-center gap-2 text-xs text-muted-foreground hover:underline"
            href={link('schedule?day=' + encodeURIComponent(deadline.at))}
          >
            <span className="truncate">{deadline.name}</span>
            <span className="shrink-0">{agendaTime(deadline.at)} 截止</span>
          </a>
        )}
        {!!actions.length && (
          <details className="mt-2 text-xs text-muted-foreground">
            <summary className="flex w-fit cursor-pointer list-none items-center gap-1">
              还有 {actions.length} 项<ChevronDown size={14} />
            </summary>
            <div className="mt-1 flex flex-wrap gap-x-4">
              {actions.map(action =>
                action.href ? (
                  <a key={action.label} className="py-2 hover:underline" href={action.href}>
                    {action.title} · {action.label}
                  </a>
                ) : (
                  <button
                    key={action.label}
                    type="button"
                    className="py-2 hover:underline"
                    onClick={action.run}
                  >
                    {action.title} · {action.label}
                  </button>
                )
              )}
            </div>
          </details>
        )}
      </div>
    </nav>
  )
}
