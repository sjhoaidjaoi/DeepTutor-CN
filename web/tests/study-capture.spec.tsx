import { render, screen, fireEvent } from '@testing-library/react'
import { expect, it, vi, afterEach } from 'vitest'
import { usePhotoQuestion } from '@/components/learning/practice/PhotoQuestion'
import { HomeSurface } from '@/components/learning/practice/toolNavigation'
import { StudyComposer } from '@/components/learning/practice/StudyChat'
import type { Course } from '@/lib/course-library'

const upload = vi.fn(),
  enter = vi.fn()
function Capture({ enabled = true, active = false }) {
  const photo = usePhotoQuestion(
    '',
    { id: 'test', links: [], photo_available: enabled } as unknown as Course,
    '',
    active,
    false,
    '',
    vi.fn(),
    enter
  )
  return (
    <HomeSurface.Provider value>
      <StudyComposer
        label="输入"
        value=""
        limit={500}
        change={vi.fn()}
        placeholder=""
        action="提交"
        send={vi.fn()}
        photo={photo.composer}
        upload={upload}
        tools={<button>自测设置</button>}
      />
    </HomeSurface.Provider>
  )
}
afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})
it('chooses camera on touch, file on desktop and keeps a separate album option', () => {
  const choose = vi.fn(),
    shoot = vi.fn()
  render(<Capture />)
  screen.getByLabelText('选择题目图片').onclick = choose
  const camera = screen.getByLabelText('拍摄题目照片')
  camera.onclick = shoot
  expect(camera).toHaveAttribute('capture', 'environment')
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  fireEvent.click(screen.getByLabelText('拍照答题'))
  expect(shoot).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByLabelText('从相册选择题目图片'))
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  fireEvent.click(screen.getByLabelText('拍照答题'))
  expect(choose).toHaveBeenCalledTimes(2)
  expect(enter).not.toHaveBeenCalled()
  fireEvent.click(screen.getByLabelText('上传课程资料'))
  expect(upload).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByLabelText('更多操作'))
  fireEvent.keyDown(screen.getByText('自测设置'), { key: 'Escape' })
  expect(screen.queryByText('自测设置')).toBeNull()
  expect(screen.getByLabelText('更多操作')).toHaveFocus()
})
it('only transfers selected files and preserves errors and feature gates', async () => {
  const { rerender } = render(<Capture />)
  fireEvent.paste(screen.getByLabelText('输入'), {
    clipboardData: { files: [new File(['x'], 'a.gif', { type: 'image/gif' })] },
  })
  expect(await screen.findByRole('alert')).toHaveTextContent('JPG')
  expect(enter).toHaveBeenCalledOnce()
  rerender(<Capture active />)
  expect(screen.queryByLabelText('拍照答题')).toBeNull()
  rerender(<Capture enabled={false} />)
  expect(screen.queryByLabelText('选择题目图片')).toBeNull()
})
