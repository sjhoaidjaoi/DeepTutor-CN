import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { noteText, route, link } from '@/components/student/community/model'
import { Editor } from '@/components/student/community/Editor'

vi.mock('@/components/student/shared', () => ({
  useSection: () => [
    {
      current: 'private-id',
      pages: [
        {
          id: 'private-id',
          title: '极限',
          body: '正文 [[私有标题]] ![姓名](asset/image-id)',
          tags: '私人标签',
          versions: [{ body: '历史内容' }],
        },
        { id: 'trash-id', title: '回收站内容', trash: true },
      ],
    },
  ],
}))

it('uses only public fields of a note snapshot', () => {
  const draft = noteText({
    title: '标题',
    body: '![X](asset/img)文字 [资料](file://mydocs) [[同学姓名]]',
    tags: '私密',
  })
  expect(draft).toEqual({ title: '标题', body: '文字 资料' })
})
it('keeps community queries inside the learning home', () => {
  const url = link('all', '', 'note', '复习 & CET #6', 2)
  expect(url.startsWith('#community?')).toBe(true)
  expect(route(url)).toMatchObject({ view: 'all', kind: 'note', q: '复习 & CET #6', page: 2 })
  expect(new URLSearchParams(route(link('edit', 'key')).query).get('view')).toBe('thread')
})
it('shows a preview before submission and clears consent after editing', () => {
  const submit = vi.fn()
  render(<Editor initial="note" submit={submit} busy={false} />)
  expect(screen.queryByText('回收站内容')).toBeNull()
  expect(screen.getByLabelText('正文')).toHaveProperty('value', '正文')
  fireEvent.click(screen.getByText('预览发布'))
  expect(screen.getByText('确认发布')).toHaveProperty('disabled', true)
  expect(submit).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByText('继续编辑'))
  fireEvent.change(screen.getByLabelText('正文'), { target: { value: '只分享摘要' } })
  fireEvent.click(screen.getByText('预览发布'))
  expect(screen.getByRole('checkbox')).toHaveProperty('checked', false)
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByText('确认发布'))
  const body = submit.mock.calls[0][0]
  expect(body).toMatchObject({
    op: 'publish',
    kind: 'note',
    title: '极限',
    body: '只分享摘要',
    confirm: true,
  })
  expect(JSON.stringify(body)).not.toMatch(/private|image-id|私人|历史|私有|trash/)
})
