import { useEffect, useRef, type Dispatch, type SetStateAction } from 'react'
import { study } from '@/lib/course-library'
import type { Job } from './job'

export function useClassroomVisit(
  workspace: string,
  course: string,
  selected: Job | undefined,
  update: Dispatch<SetStateAction<Job[]>>,
  show: (id: string) => void,
  tell: (message: string) => void
) {
  const current = useRef(selected?.request)
  useEffect(() => {
    current.current = selected?.request
  }, [selected?.request])
  return async () => {
    if (!selected?.stage || selected.status !== 'succeeded' || workspace) return
    const { request, stage } = selected
    try {
      const { opened_ms } = await study<{ opened_ms: number }>(
        workspace,
        'courses/' + course + '/classroom',
        { action: 'opened', request, stage }
      )
      if (!Number.isSafeInteger(opened_ms) || opened_ms <= 0) return
      update(jobs => {
        if (jobs.some(j => (j.opened_ms ?? 0) > opened_ms)) return jobs
        if (!jobs.some(j => j.request === request && j.stage === stage)) return jobs
        return jobs.map(job => ({ ...job, opened_ms: job.request === request ? opened_ms : null }))
      })
    } catch (error) {
      const code = error instanceof Error ? error.message : ''
      if (['403', '404', '409', '410'].includes(code)) {
        update(jobs =>
          jobs.map(j =>
            j.request === request && j.stage === stage ? { ...j, stage: null, opened_ms: null } : j
          )
        )
        if (current.current === request) {
          show('')
          tell('这节课堂已失效或暂不可访问，请刷新记录后选择其他课堂。')
        }
      } else if (current.current === request) {
        tell('上次打开时间未能保存，仍可从课堂列表进入。')
      }
    }
  }
}
