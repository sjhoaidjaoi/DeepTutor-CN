'use client'

import { useTranslation } from 'react-i18next'
import type { Session } from '@/lib/course-library'

export const algorithmGoals = ['binary', 'stack']
const reviewLabel = '近期自测有误，优先复习'
const input = 'min-w-0 max-w-[48%] shrink-0 rounded-lg border border-border bg-background px-2 py-2'

export function TrainingPreferences({
  session,
  goal,
  prefs,
  change,
}: {
  session: Session
  goal: string
  prefs: Record<string, string>
  change: (key: string, value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="grid gap-2 md:grid-cols-2">
      {Object.entries(session.status)
        .filter(([key]) =>
          goal
            ? session.goals?.[key] === goal
            : !session.goals?.[key] || algorithmGoals.includes(session.goals[key])
        )
        .map(([key, status]) => (
          <div
            key={key}
            className="flex min-w-0 items-center justify-between gap-2 rounded-lg bg-card p-2"
          >
            <span>
              {t('study.' + key)}
              {session.remediation?.includes(key) && (
                <span className="ml-1 text-xs text-primary">
                  {session.reasons?.[key] ?? reviewLabel}
                </span>
              )}
              {session.due?.includes(key) && (
                <span className="ml-1 text-xs text-primary">{t('study.dueNow')}</span>
              )}
              <span className="block text-xs text-muted-foreground">
                {t(
                  status === 'unseen' && session.history?.some(row => row.condition === key)
                    ? 'c1.seenNoSupport'
                    : 'study.' + status
                )}{' '}
                · {session.minutes[key]} {t('study.unit')}
              </span>
            </span>
            <select
              className={input}
              aria-label={t('study.' + key)}
              value={prefs[key] ?? 'normal'}
              onChange={e => change(key, e.target.value)}
            >
              {['normal', 'focus', 'locked', 'exclude'].map(v => (
                <option value={v} key={v}>
                  {t('study.' + v)}
                </option>
              ))}
            </select>
          </div>
        ))}
    </div>
  )
}
