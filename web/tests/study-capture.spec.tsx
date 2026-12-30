import { render, screen, fireEvent } from '@testing-library/react'
import { expect, it, vi, afterEach } from 'vitest'
import { usePhotoQuestion } from '@/components/learning/practice/PhotoQuestion'
import { HomeSurface } from '@/components/learning/practice/toolNavigation'
import { StudyComposer } from '@/components/learning/practice/StudyChat'
import { askPhoto } from '@/lib/course-library'
vi.mock('@/lib/course-library', () => ({ askPhoto: vi.fn() }))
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
        action={photo.confirmed ? '确认并解答' : '提交'}
        locked={photo.invalid}
        send={photo.send}
        photo={photo.composer}
        upload={upload}
        tools={<button>自测设置</button>}
      />
    </HomeSurface.Provider>
  )
}
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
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

it('never uploads on select; accepts a correction before solving with the image and keeps failed requests editable', async () => {
  vi.stubGlobal(
    'Image',
    class {
      naturalWidth = 300
      naturalHeight = 200
      decode = async () => {}
    }
  )
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    fillRect: vi.fn(),
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D)
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/jpeg;base64,eA==')
  vi.stubGlobal(
    'URL',
    class extends URL {
      static createObjectURL = () => 'blob:file'
      static revokeObjectURL = vi.fn()
    }
  )
  vi.mocked(askPhoto)
    .mockResolvedValueOnce({ mode: 'transcript', recognized: '原题', answer: '', refs: [] })
    .mockRejectedValueOnce(new Error('503'))
  render(<Capture />)
  fireEvent.change(screen.getByLabelText('选择题目图片'), {
    target: { files: [new File(['x'], 'question.png', { type: 'image/png' })] },
  })
  const preview = await screen.findByText('先识别并核对题目')
  expect(askPhoto).not.toHaveBeenCalled()
  fireEvent.click(preview)
  const field = await screen.findByLabelText('核对题目')
  expect(vi.mocked(askPhoto).mock.calls[0][9]).toEqual({ transcribe: true })
  fireEvent.change(field, { target: { value: ' ' } })
  expect(screen.getByLabelText('确认并解答')).toBeDisabled()
  fireEvent.change(field, { target: { value: '修订题干' } })
  fireEvent.click(screen.getByLabelText('确认并解答'))
  expect(await screen.findByRole('alert')).toHaveTextContent('稍后重试')
  expect(screen.getByLabelText('核对题目')).toHaveValue('修订题干')
  expect(vi.mocked(askPhoto).mock.calls[1][9]).toEqual({ checked: '修订题干' })
  expect(vi.mocked(askPhoto).mock.calls[1][2]).toContain('data:image')
})
