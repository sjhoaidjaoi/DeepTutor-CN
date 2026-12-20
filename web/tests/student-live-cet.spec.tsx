import { it, expect, vi } from 'vitest'
import { useEffect, useState } from 'react'
import { render, fireEvent, screen } from '@testing-library/react'
import { Sheet, feedback } from '@/components/student/exams/Sheet'
import {
  finish,
  newRun,
  initial,
  type Question,
  type Bank,
} from '@/components/student/exams/domain'
import { openEdition, suspend } from '@/components/student/exams/catalog'

vi.mock('@/components/student/shared', () => ({ Assistant: () => null }))

const q: Question = {
  subject: '英语四级',
  kind: '单选',
  chapter: '词汇',
  id: 'test-26',
  stem: '第 26 空',
  passage: 'An example goes here.',
  position: 26,
  options: ['one', 'two'],
  answer: 'B',
  explanation: 'test explanation',
  difficulty: '进阶',
  source: '合成材料',
}
const writing: Question = {
  ...q,
  kind: '写作',
  id: 'writing',
  explanation: 'sample rubric',
  position: 56,
  options: [],
  stem: 'Write at least 120 words but no more than 180 words.',
  answer: 'sample',
}
const questions = [
  q,
  { ...q, id: 'unknown', position: 27, answer: '', explanation: '待核对' },
  writing,
]
const item = {
  id: 'sample',
  title: 'test',
  subject: '英语四级',
  source: '公开目录' as const,
  questions,
}
const run = {
  ...newRun(questions, 'test', 0),
  folio: item.id,
  extracted: { graded: 1, missing: [1, 2, 3, 28], url: 'https://example.org', tracks: [] },
}

it('retains the extracted edition and controls across suspend and resume', () => {
  const state = suspend({ ...initial, run: { ...run, answers: ['B', '', 'draft'] } })
  const reopened = openEdition(state, { ...item, questions: [] }, 1000)
  expect(reopened.run?.questions).toEqual(questions)
  expect(reopened.run?.answers).toEqual(['B', '', 'draft'])
  expect(reopened.run?.extracted).toEqual(run.extracted)
})

it('does not count disputed items or subjective answers as misses', () => {
  const state = finish({ ...initial, run: { ...run, answers: ['A', 'B', 'writing'] } }, 1000)
  expect(state.recent[0]).toMatchObject({ objective: 1, correct: 0, total: 3 })
  expect(state.archived).toEqual([q])
  expect(Object.keys(state.records)).toEqual(['test-26'])
  expect(finish(state, 2000)).toBe(state)
})

it('keeps original numbers and reveals explanations only after submitting', () => {
  function Exercise() {
    const [state, setBank] = useState<Bank>({ ...initial, run })
    return (
      <Sheet run={state.run!} setBank={setBank} back={() => {}} star={() => {}} favorites={[]} />
    )
  }
  render(<Exercise />)
  expect(screen.getByText(/1–3、28/)).toBeTruthy()
  expect(screen.getByText('第 26 题')).toBeTruthy()
  expect(screen.queryByText(/test explanation/)).toBeNull()
  fireEvent.click(screen.getAllByRole('button', { name: 'B two' })[0])
  fireEvent.click(screen.getByRole('button', { name: '提交试卷' }))
  fireEvent.click(screen.getByRole('button', { name: '确认交卷' }))
  expect(screen.getByText(/test explanation/)).toBeTruthy()
  expect(screen.getByText(/待核题号 27/)).toBeTruthy()
  expect(screen.getByText('不计分')).toBeTruthy()
  expect(screen.getByText('客观题答对 1 / 1')).toBeTruthy()
})

it('limits local writing checks to observable details', () => {
  expect(feedback(writing, 'This this test')).toContain('120–180')
  expect(feedback(writing, 'This this test')).toContain('连续重复')
  expect(feedback({ ...writing, kind: '翻译', stem: '2020年' }, 'An example.')).toContain('2020')
})

it('retries a failed recording without fetching a real track', async () => {
  const { Listening } = await import('@/components/student/exams/Listening')
  const play = vi
    .spyOn(HTMLMediaElement.prototype, 'play')
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(undefined)
  render(<Listening q={{ ...q, kind: '听力', audio: 'https://example.invalid/mock.mp3' }} />)
  fireEvent.click(screen.getByRole('button', { name: '播放原音' }))
  fireEvent.click(await screen.findByText('重试播放'))
  expect(play).toHaveBeenCalledTimes(2)
  expect(screen.queryByText('重试播放')).toBeNull()
})

it.each(['英语四级', '英语六级'])(
  'resumes, grades and retries only confirmed mistakes in %s',
  async subject => {
    const disputed = subject === '英语四级'
    const paper = [
      {
        ...q,
        subject,
        kind: '听力' as const,
        position: 8,
        id: 'audio',
        explanation: '听力复盘 · 合成提示',
      },
      { ...q, subject, position: 26, id: 'reading' },
      ...(disputed ? [{ ...questions[1], subject }] : []),
      { ...writing, subject },
    ]
    let snapshot: Bank = initial
    function Exam() {
      const [state, setBank] = useState<Bank>({
        ...initial,
        run: {
          ...newRun(paper, subject, 1),
          folio: item.id,
          extracted: {
            ...run.extracted,
            graded: 2,
            missing: [],
            tracks: [{ name: '合成录音', url: 'https://example.invalid/mock.mp3' }],
          },
        },
      })
      useEffect(() => {
        snapshot = state
      }, [state])
      if (!state.run)
        return <button onClick={() => setBank(openEdition(state, item, 2))}>恢复</button>
      return (
        <Sheet
          run={state.run}
          setBank={setBank}
          back={() => setBank(suspend)}
          star={() => {}}
          favorites={[]}
        />
      )
    }
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    const { container } = render(<Exam />)
    const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
    click('播放原音')
    expect(play).toHaveBeenCalledOnce()
    const audio = container.querySelector('audio')!
    audio.currentTime = 14
    fireEvent.timeUpdate(audio)
    click('回听十秒')
    expect(audio.currentTime).toBe(4)
    fireEvent.error(audio)
    click('重试播放')
    expect(play).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getAllByRole('button', { name: 'A one' })[0])
    click('暂存')
    click('恢复')
    expect(snapshot.run?.answers[0]).toBe('A')
    fireEvent.click(screen.getAllByRole('button', { name: 'B two' })[1])
    fireEvent.change(screen.getByLabelText('第 56 题作答'), { target: { value: 'My draft' } })
    click('提交试卷')
    click('确认交卷')
    expect(screen.getByText('正确率 50%')).toBeTruthy()
    expect(screen.getByText('自动定位提示')).toBeTruthy()
    expect(screen.getByText('自评提示')).toBeTruthy()
    expect(Boolean(screen.queryByText('待核原因'))).toBe(disputed)
    expect(finish(snapshot, 5000)).toBe(snapshot)
    expect(Object.keys(snapshot.records)).toEqual(['audio', 'reading'])
    click('自评正确')
    click('查看错题 8')
    await vi.waitFor(() => expect(document.activeElement?.id).toBe('cet-q-0'))
    click('重练本卷客观错题（1）')
    expect(snapshot.run?.answers).toEqual([''])
    expect(screen.getByText('第 8 题')).toBeTruthy()
    expect(screen.queryByText('自动定位提示')).toBeNull()
    click('B two')
    click('提交试卷')
    click('确认交卷')
    expect(snapshot.records.audio).toEqual({ attempts: 2, misses: 1, wrong: false })
    expect(snapshot.recent).toHaveLength(2)
    expect(snapshot.recent[1]).toMatchObject({ correct: 1, objective: 2 })
    expect(screen.queryByText('错题定位')).toBeNull()
  }
)

it('omits percentage and retry when every objective item is pending', () => {
  const pending = newRun([questions[1], writing], '待复核', 1)
  const state = finish({ ...initial, run: pending }, 2)
  render(<Sheet run={state.run!} setBank={vi.fn()} back={vi.fn()} star={vi.fn()} favorites={[]} />)
  expect(screen.getByText('本卷暂无可计分客观题')).toBeTruthy()
  expect(screen.queryByText(/正确率.*%/)).toBeNull()
  expect(screen.queryByText(/重练本卷客观错题/)).toBeNull()
  expect(state.records).toEqual({})
})

it('jumps to the first unanswered question without submitting', async () => {
  render(
    <Sheet
      run={{ ...run, answers: ['A', '', ''] }}
      setBank={vi.fn()}
      back={vi.fn()}
      star={vi.fn()}
      favorites={[]}
    />
  )
  fireEvent.click(screen.getByRole('button', { name: '提交试卷' }))
  fireEvent.click(screen.getByText('定位首道未答题'))
  await vi.waitFor(() => expect(document.activeElement?.id).toBe('cet-q-1'))
  expect(screen.queryByText('确认交卷')).toBeNull()
  expect(screen.queryByText('参考解析')).toBeNull()
})

it('retires a stale archived answer when the same edition turns disputed', () => {
  const meta = { year: 2024, month: 12, paper: 2, position: 8 }
  const old = { ...q, ...meta, id: 'cet-4-2024-12-2-b-8' }
  const other = { ...old, paper: 1, id: 'cet-4-2024-12-1-b-8' }
  const blocked = { ...old, id: 'cet-4-2024-12-2-p-8', answer: '' }
  const previous = { attempts: 1, misses: 1, wrong: true }
  const state = finish(
    {
      ...initial,
      records: { [old.id]: previous },
      archived: [old, other],
      run: { ...run, questions: [blocked], answers: ['A'] },
    },
    1000
  )
  expect(state.archived).toEqual([other])
  expect(state.records[old.id]).toEqual(previous)
  expect(state.recent[0].objective).toBe(0)
})

it('keeps original sample numbers across repeated retries and draft recovery', () => {
  const sample = [q, { ...q, id: 'second' }, { ...q, id: 'third' }]
  const finished = finish(
    {
      ...initial,
      run: { ...newRun(sample, '综合练习', 1), folio: 'sample', answers: ['B', 'A', 'A'] },
    },
    2
  )
  let current = finished
  function Exercise() {
    const [state, setBank] = useState(finished)
    useEffect(() => {
      current = state
    }, [state])
    return (
      <Sheet run={state.run!} setBank={setBank} back={() => {}} star={() => {}} favorites={[]} />
    )
  }
  render(<Exercise />)
  fireEvent.click(screen.getByText('重练本卷客观错题（2）'))
  expect(current.run?.originalNumbers).toEqual([2, 3])
  fireEvent.click(screen.getAllByRole('button', { name: 'B two' })[0])
  const draft = suspend(current)
  expect(draft.drafts?.[0].originalNumbers).toEqual([2, 3])
  fireEvent.click(screen.getByText('提交试卷'))
  fireEvent.click(screen.getByText('确认交卷'))
  fireEvent.click(screen.getByText('重练本卷客观错题（1）'))
  expect(screen.getByText('第 3 题')).toBeTruthy()
  expect(current.run?.title).toBe('综合练习 · 错题重练')
})

it('retires an obsolete mistake after correction through the other transcription', () => {
  const old = { ...q, id: 'cet-4-2025-12-1-b-26' }
  const fresh = { ...q, id: 'cet-4-2025-12-1-p-26' }
  const other = { ...q, id: 'cet-4-2025-12-2-b-26' }
  const state = finish(
    {
      ...initial,
      archived: [old, other],
      records: { [old.id]: { attempts: 1, misses: 1, wrong: true } },
      run: { ...run, questions: [fresh], answers: ['B'] },
    },
    10
  )
  expect(state.archived).toEqual([other])
  expect(state.records[fresh.id].wrong).toBe(false)
  expect(state.records[old.id].attempts).toBe(1)
})

it('keeps a favorite linked to the active transcription after a source switch', () => {
  const saved = { ...q, id: 'cet-4-2025-12-1-b-26' }
  const latest = { ...q, id: 'cet-4-2025-12-1-p-26' }
  const state = finish(
    {
      ...initial,
      favorites: [saved.id, 'other'],
      archived: [saved],
      run: { ...run, questions: [latest], answers: ['B'] },
    },
    10
  )
  expect(state.favorites.sort()).toEqual([latest.id, 'other'])
  expect(state.archived).toEqual([latest])
})
