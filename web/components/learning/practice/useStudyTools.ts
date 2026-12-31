'use client'

import { useAuthStatus } from '@/hooks/useAuthStatus'
import { useModules } from '@/hooks/useModules'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { studyTools } from './studyTools'

export function useStudyTools(policy?: readonly string[] | null) {
  const { learningPolicy, userId, enabled } = useAuthStatus()
  const { modules, available } = useModules()
  return studyTools({
    surfaces: policy ?? learningPolicy?.allowedSurfaces ?? null,
    local:
      !enabled &&
      userId === 'local-admin' &&
      typeof location !== 'undefined' &&
      location.origin === 'http://127.0.0.1:19066' &&
      !activeWorkspaceId(),
    available: path => !modules || available(path),
  })
}
