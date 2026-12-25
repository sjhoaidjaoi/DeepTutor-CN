import { createRef, useState } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { initial, finish, type Question } from '@/components/student/exams/domain'
import { prepPlan, startPrep, Prep } from '@/components/student/exams/Prep'
import { Loop } from '@/components/student/exams/Loop'
import { INITIAL, type Contest } from '@/components/student/contests/model'
import { RacePlan, prepDates, rankContest } from '@/components/student/contests/RacePlan'

const base: Question = { id:'one', subject:'英语四级', chapter:'阅读', kind:'单选', stem:'Pick an answer.', options:['one','two'], answer:'A', source:'原创', difficulty:'基础', explanation:'例题' }
const stats = { attempts:2, misses:1, wrong:true }
const bank = { ...initial, records:{one: stats,two:{...stats,misses:2}, other:stats, audio:stats, missing:stats} }
const all: Question[] = [base, {...base,id:'two'}, {...base,id:'other',subject:'英语六级'},
  {...base,id:'audio',kind:'听力'}, {...base,id:'missing',answer:''}]

it('prioritizes repeated errors within budget and excludes unusable or ungraded questions', () => {
  const plan = prepPlan(bank, all, '英语四级', '', '', 2)
  expect(plan.map(q => q.id)).toEqual(['two'])
  const run = startPrep(bank, plan, 100)
  expect(run.run?.questions[0].id).toBe('two')
  const submitted = finish({...run, run:{...run.run!,answers:['A']}}, 200)
  expect(prepPlan(submitted, all,'英语四级','','',10).map(q=>q.id)).toEqual(['one'])
  expect(prepPlan(bank, all,'英语四级','','审题偏差',10)).toHaveLength(0)
  expect(startPrep(run, plan, 300)).toBe(run)
})

it('filters a real error set by recorded cause', () => {
  const save = vi.fn()
  const before = {...bank, causes:{one:'审题偏差'}}
  render(<Prep all={all} bank={before} setBank={save} />)
  fireEvent.click(screen.getByText('错题专项备考'))
  fireEvent.change(screen.getByLabelText('筛选错因'),{ target:{value:'审题偏差'} })
  fireEvent.click(screen.getByText('开始专项训练'))
  expect(save.mock.calls[0][0](bank)).toBe(bank)
  expect(save.mock.calls[0][0](before).run.questions.map((q: Question)=>q.id)).toEqual(['one'])
})

it('rewinds only the chosen interval and stops after clearing it', () => {
  const ref = createRef<HTMLAudioElement>()
  render(<><audio ref={ref} /><Loop audio={ref} /></>)
  const el = ref.current!
  Object.defineProperty(el,'duration',{value:12})
  fireEvent.loadedMetadata(el)
  el.currentTime = 2
  fireEvent.click(screen.getByText('标记起点'))
  el.currentTime = 2.1
  fireEvent.click(screen.getByText('标记终点'))
  expect(screen.getByText(/至少/)).toBeTruthy()
  el.currentTime = 6
  fireEvent.click(screen.getByText('标记终点'))
  el.currentTime = 6.2
  fireEvent.timeUpdate(el)
  expect(el.currentTime).toBe(2)
  fireEvent.click(screen.getByText('清除区间'))
  el.currentTime = 7
  fireEvent.timeUpdate(el)
  expect(el.currentTime).toBe(7)
})

const now = Date.parse('2027-02-01T12:00:00+08:00')
const entry: Contest = { id:'race1', title:'算法赛', url:'https://example.org', tags:['算法'], majors:['计算机'], summary:'校内', deadline:'2027-02-11', date:'2027-02-21' }
it('recommends relevant live events first and splits registration and competition dates', () => {
  const prefs = {...INITIAL, major:'计算机',interests:['算法']}
  const rank = (c: Contest)=>rankContest(c,prefs,now)
  expect(rank(entry)).toBeLessThan(rank({...entry,registrationStatus:'withdrawn'}))
  expect(rank(entry)).toBeLessThan(rank({...entry,deadline:'2026-01-01'}))
  expect(rank(entry)).toBeLessThan(rank({...entry,majors:[],tags:[]}))
  expect(prepDates(entry,now).map(x=>x.day)).toEqual(['2027-02-04','2027-02-10','2027-02-14','2027-02-20'])
  expect(prepDates({...entry,deadline:undefined,date:undefined},now).every(x=>!x.day)).toBe(true)
})

it('stores personal progress separately from official status and preserves it on withdrawal', () => {
  function Test() {
    const [state,set] = useState(INITIAL)
    const [closed,close] = useState(false)
    return <><button onClick={()=>close(true)}>撤回</button>
      <RacePlan c={closed ? {...entry, registrationStatus:'withdrawn'}:entry} state={state} set={set} now={now} />
    </>
  }
  render(<Test/>)
  fireEvent.click(screen.getByText('开始跟进'))
  fireEvent.change(screen.getByLabelText('个人报名进度'),{target:{value:'已报名'}})
  fireEvent.click(screen.getByRole('checkbox',{name:/核对资格/}))
  fireEvent.click(screen.getByText('撤回'))
  expect(screen.getByText(/请先核对公告/)).toBeTruthy()
  expect(screen.getByDisplayValue('已报名')).toBeTruthy()
  expect((screen.getByRole('checkbox',{name:/核对资格/}) as HTMLInputElement).checked).toBe(true)
})

it('preserves real question numbers, clears a loop when seeking and removes marks', () => {
  const ref = createRef<HTMLAudioElement>()
  function Player() {
    const [points,save] = useState<Record<number,number>>({})
    return <><audio ref={ref} /><Loop audio={ref} cues={{points,save,numbers:[2,17]}} /></>
  }
  render(<Player />)
  const el=ref.current!
  Object.defineProperty(el,'duration',{value:120})
  fireEvent.loadedMetadata(el)
  fireEvent.change(screen.getByLabelText('听力题号'),{target:{value:'17'}})
  el.currentTime=30
  fireEvent.click(screen.getByText('记录当前时间'))
  fireEvent.change(screen.getByLabelText('听力题号'),{target:{value:'2'}})
  expect((screen.getByText('定位这道题') as HTMLButtonElement).disabled).toBe(true)
  el.currentTime=5
  fireEvent.click(screen.getByText('标记起点'))
  el.currentTime=7
  fireEvent.click(screen.getByText('标记终点'))
  fireEvent.change(screen.getByLabelText('听力题号'),{target:{value:'17'}})
  fireEvent.click(screen.getByText('定位这道题'))
  fireEvent.timeUpdate(el)
  expect(el.currentTime).toBe(30)
  expect(screen.queryByText('清除区间')).toBeNull()
  fireEvent.click(screen.getByText('移除定位'))
  expect((screen.getByText('定位这道题') as HTMLButtonElement).disabled).toBe(true)
})
