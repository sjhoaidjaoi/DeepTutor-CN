import { afterEach, it, expect, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import CapabilityGate from '@/components/access/CapabilityGate'
import CloseBookPanel from '@/components/learning/closebook/CloseBookPanel'
import { updateRecoveryPrincipal } from '@/lib/recovery-principal'
import { act } from 'react'

const state = vi.hoisted(() => ({ installed: true }))
vi.mock('@/hooks/useModules', () => ({
  useModules: () => ({ modules: {} }),
  moduleRouteAvailable: () => state.installed,
}))
vi.mock('@/components/access/CapabilityAccessContext', () => ({
  useCapabilityAccess: () => ({ has: () => false }),
}))
vi.mock('next/navigation', () => ({ usePathname: () => '/learning/practice' }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (s: string) => s }) }))

afterEach(() => {
  cleanup()
  updateRecoveryPrincipal(null)
  state.installed = true
  vi.unstubAllEnvs()
})

it('keeps the community exemption limited to the embedded offline panel', () => {
  vi.stubEnv('NEXT_PUBLIC_CN_COMMUNITY', '1')
  const { rerender } = render(
    <CapabilityGate route="/learning/student" memberTool="closebook">
      课件精讲
    </CapabilityGate>
  )
  expect(screen.getByText('课件精讲')).toBeTruthy()
  rerender(<CapabilityGate route="/learning/student">普通功能</CapabilityGate>)
  expect(screen.queryByText('普通功能')).toBeNull()
  state.installed = false
  rerender(
    <CapabilityGate route="/learning/student" memberTool="closebook">
      课件精讲
    </CapabilityGate>
  )
  expect(screen.queryByText('课件精讲')).toBeNull()
})
it('keeps personal ForkLearn storage out of pending and authenticated sessions', () => {
  vi.stubEnv('NEXT_PUBLIC_AUTH_ENABLED', 'true')
  render(<CloseBookPanel active port={null} />)
  expect(screen.queryByTitle('ForkLearn')).toBeNull()
  act(() => updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'first' }))
  expect(screen.queryByTitle('ForkLearn')).toBeNull()
  act(() => updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'second' }))
  expect(screen.queryByTitle('ForkLearn')).toBeNull()
  expect(screen.queryByRole('radio')).toBeNull()
  expect(screen.getByRole('status').textContent).toContain('个人学习空间')
})
