'use client'

import { useSyncExternalStore } from 'react'
import { recoveryPrincipal, RECOVERY_PRINCIPAL_CHANGED } from '@/lib/recovery-principal'
import CloseBook from './CloseBook'

function subscribe(f: () => void) {
  window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, f)
  return () => window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, f)
}
export default function CloseBookPanel({ ask }: { ask?: (text: string) => void }) {
  const user = useSyncExternalStore(subscribe, recoveryPrincipal, () => null)
  if (!user && process.env.NEXT_PUBLIC_AUTH_ENABLED === 'true')
    return <p role="status">正在确认身份…</p>
  return <CloseBook key={user ?? 'local'} ask={ask} />
}
