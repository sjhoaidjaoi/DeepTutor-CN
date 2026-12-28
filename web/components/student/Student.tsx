'use client'
import dynamic from 'next/dynamic'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { activeWorkspaceId, workspaceIdOf } from '@/lib/workspace-scope'
import {
  FlaskConical,
  Layers,
  NotebookPen,
  ClipboardList,
  Trophy,
  CalendarDays,
  Library,
  CalendarClock,
  FileOutput,
  Shapes,
  ChartNoAxesCombined,
  Settings,
  MessagesSquare,
} from 'lucide-react'
import Image from 'next/image'
import { scopedUrl } from '@/lib/workspace-scope'
import Home from './Home'
import { StudentProvider } from './shared'
import { ContestWatch } from './contests'
import { Today } from './Schedule'
import './student.css'
import './home.css'
import './desk.css'

const loading = () => (
  <p className="sv-loading" role="status">
    正在打开…
  </p>
)
const Classroom = dynamic(() => import('../learning/classroom/Classroom'), { ssr: false, loading })
const areas = [
  {
    key: 'research',
    name: '科研工作台',
    Icon: FlaskConical,
    Page: dynamic(() => import('./research'), { ssr: false, loading }),
  },
  {
    key: 'cards',
    name: '记忆卡片',
    Icon: Layers,
    Page: dynamic(() => import('./cards'), { ssr: false, loading }),
  },
  {
    key: 'notes',
    name: '笔记',
    Icon: NotebookPen,
    Page: dynamic(() => import('./notes'), { ssr: false, loading }),
  },
  {
    key: 'exams',
    name: '四六级真题',
    Icon: ClipboardList,
    Page: dynamic(() => import('./exams'), { ssr: false, loading }),
  },
  {
    key: 'contests',
    name: '竞赛',
    Icon: Trophy,
    Page: dynamic(() => import('./contests'), { ssr: false, loading }),
  },
  {
    key: 'schedule',
    name: '课表',
    Icon: CalendarDays,
    Page: dynamic(() => import('./Schedule'), { ssr: false, loading }),
  },
  {
    key: 'resources',
    name: '我的资料',
    Icon: Library,
    Page: dynamic(() => import('./Resources'), { ssr: false, loading }),
  },
  {
    key: 'planning',
    name: '学习规划',
    Icon: CalendarClock,
    Page: dynamic(() => import('./LearningPlan'), { ssr: false, loading }),
  },
  {
    key:'documents', name:'PDF 与文档', Icon:FileOutput,
    Page:dynamic(()=>import('./Tools').then(m=>m.Documents),{ssr:false,loading}),
  },{
    key: 'tools',
    name: '学习工具',
    Icon: Shapes,
    Page: dynamic(() => import('./Tools'), { ssr: false, loading }),
  },
  {
    key: 'growth',
    name: '成绩与复盘',
    Icon: ChartNoAxesCombined,
    Page: dynamic(() => import('./Growth'), { ssr: false, loading }),
  },
]
const Community = dynamic(() => import('./community'), { ssr: false, loading })
const Saved = dynamic(() => import('./Resources').then(m => m.SavedResources), { ssr: false, loading })

function Desk({ inlineArea }: { inlineArea?: string }) {
  const [legacyArea, select] = useState('')
  const embedded = inlineArea !== undefined
  const area = inlineArea ?? legacyArea
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (embedded) {
      if (top.current) top.current.scrollTop = 0
      return
    }
    const update = () => {
      select(location.hash.slice(1).split('?')[0])
      if (top.current) top.current.scrollTop = 0
    }
    update()
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [embedded, inlineArea])
  if (embedded && !area) return null
  if (embedded && area === 'classroom') return <div className="sv-body" data-area="classroom"><Classroom /></div>
  const active = areas.find((a) => a.key === area)
  const Page = area === 'community' && process.env.NEXT_PUBLIC_CN_COMMUNITY === '1'
    ? Community
    : area === 'saved' ? Saved : active?.Page
  const intro: Record<string, string> = {
    research: '论文精读与原页溯源、跨文献对比矩阵、草稿防幻觉核验',
    cards: '汇聚对话、论文与笔记中的要点，按把握度与间隔重复完成主动回忆',
    notes: '整理课堂笔记，回看重点',
    resources: '按课程整理教材、文件和链接',
    planning: '按学习路线打卡，安排课程复习',
    tools: '使用模板和网站，处理文档、计算绩点、整理引用和复习单词',
    schedule: '查看近期安排，添加课程与考试',
    growth: '记录学习经历，跟踪学时与成绩',
  }
  return (
    <div className="sv-body" data-area={area} ref={top}>
      {!embedded && (
        <header className="sv-head">
          <a
            href={
              process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' ? scopedUrl('/learning/practice') : '#home'
            }
            className="sv-brand"
            aria-current={!Page ? 'page' : undefined}
            aria-label="知翎 学生首页"
          >
            <Image src="/brand/zhiling-logo.svg" width={32} height={32} alt="" priority />
            知翎
          </a>
          <nav aria-label="学习工具">
            <a href={scopedUrl('/learning/practice')}>
              <MessagesSquare size={16} />
              课程对话
            </a>
            {areas.map(({ key, name, Icon }) => (
              <a key={key} href={'#' + key} aria-current={area === key ? 'page' : undefined}>
                <Icon size={16} />
                {name}
              </a>
            ))}
          </nav>
          <DeskActions area={area} />
        </header>
      )}
      {!embedded && active && intro[area] && (
        <div className="sv-intro">
          <active.Icon size={25} strokeWidth={1.7} aria-hidden="true" />
          <h1>{active.name}</h1>
          <p>{intro[area]}</p>
        </div>
      )}
      {Page && area !== 'schedule' && area !== 'community' && <Today compact />}
      {Page ? <Page /> : <Home />}
    </div>
  )
}
function DeskActions({ area }: { area: string }) {
  return (
    <div className="sv-actions">
      {area !== 'contests' && (
        <ContestWatch
          open={() => {
            location.hash = 'contests'
          }}
        />
      )}
      <a href={scopedUrl('/settings')} aria-label="设置">
        <Settings size={18} />
      </a>
    </div>
  )
}

export default function Student({ inlineArea }: { inlineArea?: string } = {}) {
  const search = useSearchParams()
  const scope = workspaceIdOf(new URLSearchParams(search.toString())) ?? activeWorkspaceId()
  if (inlineArea !== undefined) {
    return (
      <section className="sv sv-inline" aria-label="学习工具区" hidden={!inlineArea}>
        <StudentProvider key={scope}>
          {inlineArea && <DeskActions area={inlineArea} />}
          <Desk inlineArea={inlineArea} />
        </StudentProvider>
      </section>
    )
  }
  return (
    <main className="sv" aria-label="学生中心">
      <StudentProvider key={scope}>
        <Desk />
      </StudentProvider>
    </main>
  )
}
