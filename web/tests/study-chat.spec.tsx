import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { StudyComposer, displayName } from '@/components/learning/practice/StudyChat'

function setup(answer = false) {
  const send = vi.fn()
  const props = {
    label: '输入',
    value: '导数',
    change: vi.fn(),
    limit: 500,
    placeholder: '',
    action: '提交',
    send,
    answer,
  }
  const view = render(<StudyComposer {...props} />)
  return { box: screen.getByLabelText('输入'), send, props, ...view }
}
it('does not turn IME confirmation, repeated keys or newlines into questions', () => {
  const { box, send } = setup()
  for (const options of [
    { isComposing: true },
    { keyCode: 229 },
    { shiftKey: true },
    { repeat: true },
  ])
    fireEvent.keyDown(box, { key: 'Enter', ...options })
  expect(send).not.toHaveBeenCalled()
  fireEvent.keyDown(box, { key: 'Enter' })
  expect(send).toHaveBeenCalledTimes(1)
})
it('only submits answers explicitly and blocks blank or pending submissions', () => {
  const { box, send, props, rerender } = setup(true)
  fireEvent.keyDown(box, { key: 'Enter' })
  expect(send).not.toHaveBeenCalled()
  fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true })
  fireEvent.click(screen.getByRole('button', { name: '提交' }))
  expect(send).toHaveBeenCalledTimes(2)
  for (const opts of [{ value: '   ' }, { disabled: true }, { locked: true }]) {
    rerender(<StudyComposer {...props} {...opts} />)
    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true })
    expect(screen.getByRole('button', { name: '提交' })).toBeDisabled()
  }
  expect(send).toHaveBeenCalledTimes(2)
})
it('removes the generated digest prefix while retaining ordinary course names', () => {
  expect(displayName('ab09cd123456-讲义.md')).toBe('讲义.md')
  expect(displayName('2026-12-19-算法.md')).toBe('2026-12-19-算法.md')
})
