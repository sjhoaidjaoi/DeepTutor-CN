import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import Rich from '@/components/student/notes/Rich'

it('opens the real rich editor without modifying the original and makes an editable table', async () => {
  const change = vi.fn().mockReturnValue(true)
  const view = render(<Rich body="# 线性代数" change={change} select={() => {}} exit={() => {}} />)
  await waitFor(() =>
    expect(view.container.querySelector('[contenteditable="true"]')).toHaveTextContent('线性代数')
  )
  expect(change).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('格式'))
  fireEvent.click(screen.getByRole('button', { name: '表格' }))
  await waitFor(() => expect(view.container.querySelector('table')).toHaveTextContent('概念'))
  expect(change).toHaveBeenCalledWith(expect.stringContaining('概念'), true)
})
