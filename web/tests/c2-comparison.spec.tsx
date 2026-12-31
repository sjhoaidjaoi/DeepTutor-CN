import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Changes } from '@/components/learning/practice/TrainingPlan'
import { initI18n } from '@/i18n/init'

initI18n('en')

it.each([
  ['budget', 'deferred', /available time decreased/i, /higher-priority|other tasks/i],
  ['skipped', 'dependency', /you skipped/i, /prerequisite/i],
  ['incorrect', 'dependency', /was incorrect/i, /prerequisite/i],
  ['pending_review', 'dependency', /is awaiting review/i, /prerequisite/i],
] as const)('shows the before and after queue when triggered by %s', (trigger, reason, heading, omitted) => {
  const session: Parameters<typeof Changes>[0]['session'] = {
    plan: ['mixed'],
    comparison: {
      trigger, condition: 'pop', before_total: 20, after_total: 10, remaining: 6, budget: 9,
      tasks: [
        { condition: 'mixed', minutes: 6, before: 2, after: 1, reason: 'selected' },
        { condition: 'full', minutes: 4, before: 1, after: null, reason },
      ],
    },
  }
  render(<Changes session={session} newRound={false} />)
  const comparison = within(screen.getByRole('region', { name: /plan comparison/i }))
  expect(comparison.getByText(heading)).toBeVisible()
  expect(comparison.getByText(/20 → 10 minutes/)).toBeVisible()
  expect(comparison.getByText(/Deferred/, { selector: 'p' })).toBeVisible()
  expect(comparison.getByText(/old position 2 → new position 1/i)).not.toBeVisible()
  fireEvent.click(comparison.getByText(/Details/))
  expect(comparison.getByText(/old position 2 → new position 1/i)).toBeVisible()
  expect(comparison.getByText(omitted)).toBeVisible()
})

it('shows the remaining budget change when the total minutes stay the same', () => {
  const session: Parameters<typeof Changes>[0]['session'] = {
    plan: [],
    comparison: {
      trigger: 'budget', condition: '', before_total: 20, after_total: 20,
      before_budget: 20, budget: 10, remaining: 7, tasks: [],
    },
  }
  render(<Changes session={session} newRound={false} />)
  expect(screen.getByText(/remaining budget 20 → 10 minutes/i)).toBeVisible()
})
