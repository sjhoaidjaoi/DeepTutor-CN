'use client'
import { Tooltip } from '@/shared/ui/Tooltip'
import { useState } from 'react'
import {
  ArrowRight,
  ArrowUpRight,
  BookOpenText,
  CalendarDays,
  ChevronRight,
  Database,
  GraduationCap,
  MessagesSquare,
  NotebookPen,
  PenLine,
  PanelsTopLeft,
  Plus,
  Sparkles,
  Target,
  Users,
  CalendarClock,
  ClipboardList,
  Trophy,
  AudioLines,
  LibraryBig,
} from 'lucide-react'
import { useCourseLauncher } from '@/components/learning/practice/courseBridge'
import { scopedUrl } from '@/lib/workspace-scope'
import { useFeed, useStudentTime } from './shared'
import { Cover } from './contests/Cover'
import { type Contest, deadlineLabel } from './contests/model'
import { type Question } from './exams/domain'
import { catalog } from './exams/catalog'
import { Today } from './Schedule'

const links = [
  [MessagesSquare, '自由对话', '/chat'],
  [Database, '我的资料', process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' ? '/learning/practice#resources' : '/knowledge-bases'],
  [BookOpenText, '沉浸阅读', '/learning/reading'],
  [Target, '掌握路径', '/learning/mastery'],
  [LibraryBig, '书架', '/learning/books'],
  [PenLine, '协作写作', '/co-writer'],
  [PanelsTopLeft, '任务看板', '/kanban'],
  [CalendarDays, '日历', '/calendar'],
  [Users, '伙伴', '/partners'],
] as const
const prompts = ['解释一个概念', '出一组练习', '安排考前复习']
function Ask() {
  const [question, type] = useState('')
  const open = useCourseLauncher()
  return (
    <section className="sv-welcome">
      <div className="sh-kicker">
        <GraduationCap size={19} /> 课程助教
      </div>
      <h1>今天想学点什么？</h1>
      <form
        onSubmit={e => {
          e.preventDefault()
          open?.({ question: question.trim() })
        }}
      >
        <textarea
          aria-label="向课程助教提问"
          placeholder="写下问题，带上课程资料一起学…"
          value={question}
          maxLength={500}
          rows={2}
          onChange={e => type(e.target.value)}
          onKeyDown={e => {
            if (!e.nativeEvent.isComposing && e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              e.currentTarget.form?.requestSubmit()
            }
          }}
        />
        <div>
          <a href={scopedUrl('/learning/practice')}>
            <Plus size={16} />
            课程与资料
          </a>
          {open ? (
            <button type="submit">
              进入课程对话 <ArrowRight size={16} />
            </button>
          ) : (
            <a href={scopedUrl('/learning/practice')}>
              打开课程对话 <ArrowRight size={16} />
            </a>
          )}
        </div>
      </form>
      <div className="sh-prompts">
        <Sparkles size={15} />
        {prompts.map((p, i) => (
          <button
            key={p}
            onClick={() => {
              const text = [
                '请结合课程资料，举例解释',
                '请根据课程资料出一组练习，重点考查',
                '帮我安排考前复习，剩余时间是',
              ][i]
              type(text)
              document.querySelector<HTMLTextAreaElement>('.sv-welcome textarea')?.focus()
            }}
          >
            {p}
          </button>
        ))}
      </div>
    </section>
  )
}
function Agenda({ date }: { date: Date }) {
  const index = (date.getDay() + 6) % 7
  return (
    <aside className="sh-agenda">
      <div className="sh-title">
        <h2>
          <CalendarClock size={20} />
          {date.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' })}
        </h2>
        <a href="#schedule">
          我的课表 <ChevronRight size={15} />
        </a>
      </div>
      <div className="sh-week">
        {Array.from('一二三四五六日', (s, i) => (
          <span key={s} aria-current={i === index ? 'date' : undefined}>
            {s}
            <b>
              {new Date(date.getFullYear(), date.getMonth(), date.getDate() + i - index).getDate()}
            </b>
          </span>
        ))}
      </div>
      <Today />
      <div className="sh-add">
        <a href="#schedule">
          <Plus size={15} />
          添加日程
        </a>
        <a href="#notes">
          <NotebookPen size={15} />
          记笔记
        </a>
      </div>
    </aside>
  )
}
function Papers() {
  const feed = useFeed<Question>('exams')
  const all = catalog(feed.items, feed.catalog || [], [])
  return (
    <section className="sh-papers">
      <div className="sh-title">
        <h2>
          <ClipboardList size={20} />
          四六级真题
        </h2>
        <a href="#exams">
          全部试卷 <ChevronRight size={15} />
        </a>
      </div>
      {['英语四级', '英语六级'].map((level, i) => {
        const latest = all.filter(a => a.subject === level).slice(0, 3)
        return (
          <div key={level} className={'sh-level sh-level-' + i}>
            <div className="sh-paper-title">
              <span>{i ? <AudioLines size={26} /> : <BookOpenText size={26} />}</span>
              <div>
                <h3>大学{level}</h3>
                <small>
                  {latest[0]?.year
                    ? latest[0].year +
                      ' 年 ' +
                      latest[0].month +
                      ' 月 · ' +
                      (latest[0].external ? '公开原卷' : '整卷练习')
                    : '原创练习'}
                </small>
              </div>
              <a href={'#exams?paper=sample-' + level + '-0'}>
                综合练习 <ArrowUpRight size={14} />
              </a>
            </div>
            <div className="sh-sets">
              {latest.map(a => (
                <Tooltip inlineAnchor label={a.title} key={a.id}>
                  <a aria-label={a.title} href={'#exams?paper=' + a.id}>
                    {a.year
                      ? (a.month !== latest[0].month || a.year !== latest[0].year
                          ? a.year + '.' + a.month + ' '
                          : '') +
                        '第 ' +
                        a.paper +
                        ' 套'
                      : a.title.replace('大学' + level, '')}
                    <ChevronRight size={14} />
                  </a>
                </Tooltip>
              ))}
            </div>
          </div>
        )
      })}
      {feed.error && <p role="status">{feed.error}</p>}
    </section>
  )
}
function Events({ now }: { now: number }) {
  const { items, error } = useFeed<Contest>('contests')
  const rows = items
  return (
    <section>
      <div className="sh-title">
        <h2>
          <Trophy size={20} />
          竞赛发现
        </h2>
        <a href="#contests">
          全部竞赛 <ChevronRight size={15} />
        </a>
      </div>
      {rows.slice(0, 3).map(c => (
        <a key={c.id} className="sh-contest" href={'#contests?item=' + encodeURIComponent(c.id)}>
          <div>
            <Cover contest={c} />
          </div>
          <div>
            <h3>{c.title}</h3>
            <p>{c.location || c.organizer || c.tags.join(' · ')}</p>
          </div>
          <small>{deadlineLabel(c, now)}</small>
        </a>
      ))}
      {error && <p role="status">{error}</p>}
    </section>
  )
}

export default function Home() {
  const now = useStudentTime()
  return (
    <div className="sh">
      <div className="sh-hero">
        <Ask />
        <Agenda date={new Date(now)} />
      </div>
      <nav aria-label="常用工具" className="sh-links">
        {links.map(([Icon, title, path]) => (
          <a key={path} href={scopedUrl(path)}>
            <Icon size={21} strokeWidth={1.7} />
            {title}
          </a>
        ))}
      </nav>
      <div className="sh-discover">
        <Papers />
        <Events now={now} />
      </div>
      <footer>
        <a href={scopedUrl('/space')}>资源总览</a> ·{' '}
        <a href={scopedUrl('/notebooks')}>原版笔记本</a> ·{' '}
        <a href={scopedUrl('/personalization')}>个性化设置</a> ·{' '}
        <a href={scopedUrl('/learning/watching')}>视频学习</a> ·{' '}
        <a href={scopedUrl('/learning')}>全部学习记录</a>
      </footer>
    </div>
  )
}
