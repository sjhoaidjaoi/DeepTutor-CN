import { apiFetch } from '@/lib/api'
import { scopedUrl } from '@/lib/workspace-scope'
import type { Citation } from './course-library'

export type DoubtInput = { course: string; term: string; source: string; question: string }
export type Doubt = DoubtInput & {
  links?: Citation[]
  id: string
  revision: number
  resolved: 0 | 1
  created_ms: number
}
export type DoubtAction = 'resolve' | 'reopen' | 'delete'
type Mutation = (DoubtInput | { action: DoubtAction; base_revision: number }) & {
  request_id: string
}

export async function courseQuestions(workspace: string, mutation?: Mutation, id?: string) {
  const path = '/api/question-notebook/practice/cn/v1/doubts' + (id ? '/' + id : '')
  const response = await apiFetch(scopedUrl(path, workspace), {
    cache: 'no-store',
    ...(mutation && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(mutation),
    }),
  })
  if (!response.ok) throw new Error(String(response.status))
  return mutation ? [] : ((await response.json()) as Doubt[])
}
