import { afterEach, it, expect, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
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
      本地自测
    </CapabilityGate>
  )
  expect(screen.getByText('本地自测')).toBeTruthy()
  rerender(<CapabilityGate route="/learning/student">普通功能</CapabilityGate>)
  expect(screen.queryByText('普通功能')).toBeNull()
  state.installed = false
  rerender(
    <CapabilityGate route="/learning/student" memberTool="closebook">
      本地自测
    </CapabilityGate>
  )
  expect(screen.queryByText('本地自测')).toBeNull()
})
it('drops answers on account change, including a pending login', () => {
  vi.stubEnv('NEXT_PUBLIC_AUTH_ENABLED', 'true')
  render(<CloseBookPanel />)
  expect(screen.queryByRole('radio')).toBeNull()
  act(() => updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'first' }))
  fireEvent.click(screen.getAllByRole('radio')[0])
  expect((screen.getAllByRole('radio')[0] as HTMLInputElement).checked).toBe(true)
  act(() => updateRecoveryPrincipal({ enabled: true, authenticated: true, user_id: 'second' }))
  expect((screen.getAllByRole('radio')[0] as HTMLInputElement).checked).toBe(false)
  act(() => updateRecoveryPrincipal(null))
  expect(screen.queryByRole('radio')).toBeNull()
})
