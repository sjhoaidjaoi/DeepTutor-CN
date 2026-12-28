'use client'

import ReviewPlanner from './ReviewPlanner'
import { C2TimeSandbox } from './MasterySandbox'
import { useContext, useState } from 'react'
import { ArrowRight, BookOpen, CalendarClock } from 'lucide-react'
import { Assistant, useSection } from './shared'
import { CurrentCourse } from '@/components/learning/practice/materialActions'
import { HomeSurface } from '@/components/learning/practice/toolNavigation'
import { scopedUrl } from '@/lib/workspace-scope'
import type { ResourceData } from './Resources'
import './materials.css'

const routes = [
  [
    '计算机科学',
    '编程基础与调试',
    '数据结构与算法',
    '计算机组成与操作系统',
    '网络与数据库',
    '团队开发与测试',
  ],
  [
    '数学建模',
    '微积分与线性代数',
    '概率与统计',
    '数据清洗与可视化',
    '优化建模',
    '敏感性分析与论文写作',
  ],
  [
    '大学英语',
    '高频词汇与发音',
    '听力精听与复述',
    '阅读定位与长难句',
    '翻译与写作',
    '计时套题与订正',
  ],
  [
    '经济管理',
    '微观与宏观经济学',
    '会计基础',
    '统计与计量经济学',
    '案例研究与数据分析',
    '商业方案汇报',
  ],
]
export default function LearningPlan() {
  const [state, set] = useSection<ResourceData>('resources', { list: [], completed: [] })
  const [choice, route] = useState(0)
  const course = useContext(CurrentCourse)
  const inline = useContext(HomeSurface)
  const steps = routes[choice].slice(1)
  const done = steps.filter(item => state.completed.includes(item)).length
  return (
    <div className="sv-stack learning-path">
      <C2TimeSandbox />
      <ReviewPlanner/>
      <section className="sv-card plan-course">
        <div>
          <h2>
            <CalendarClock size={20} /> 课程复习
          </h2>
          <p>{course?.current?.course || '当前课程'} · 选择资料和可用时间，安排练习与复测。</p>
        </div>
        <div className="sv-row">
          <a
            className="material-action"
            href={inline ? '#resources' : scopedUrl('/learning/practice#resources')}
          >
            <BookOpen size={16} /> 从资料开始
          </a>
          {course && (
            <button
              className="sv-primary"
              disabled={!course.current || course.busy || !!course.current.archived}
              onClick={() => course.open('training')}
            >
              {course.locked ? '继续练习' : '限时复习'} <ArrowRight size={16} />
            </button>
          )}
        </div>
      </section>
      <section className="sv-card route-list">
        <h2>学习路线</h2>
        <select aria-label="学习方向" value={choice} onChange={e => route(+e.target.value)}>
          {routes.map((r, i) => (
            <option key={r[0]} value={i}>
              {r[0]}
            </option>
          ))}
        </select>
        <div className="route-count">
          <progress max={steps.length} value={done} aria-label="学习路线进度" />
          已完成 {done} / {steps.length}
        </div>
        {steps.map((s, i) => (
          <label key={s} className="sv-row route-step">
            <input
              type="checkbox"
              checked={state.completed.includes(s)}
              onChange={e =>
                set({
                  ...state,
                  completed: e.target.checked
                    ? [...state.completed, s]
                    : state.completed.filter(v => v !== s),
                })
              }
            />
            {i + 1}. {s}
          </label>
        ))}
        <Assistant task="resources" context={routes[choice].join(' → ')} />
      </section>
    </div>
  )
}
