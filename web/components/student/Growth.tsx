'use client'
import { useState } from 'react'
import { type Entry, types, initialGrowth, gpa } from './growth-data'
import { initial } from './exams/domain'
import { local, emptyAgenda } from './agenda'
import { useSection, Assistant, download } from './shared'
import { PracticeMetrics } from '../learning/practice/StudyActivity'
import { MasteryHeatmap } from './MasterySandbox'

export function Gpa() {
  const [growth, set] = useSection('growth', initialGrowth)
  const [more, setMore] = useState(12)
  const { credits, average, required } = gpa(growth.entries, growth.target, more)
  return (
    <section className="sv-card">
      <h2>GPA 计算与预测</h2>
      <p>
        已登记 {credits.toFixed(1)} 学分 · 当前加权绩点{' '}
        <strong>{average?.toFixed(2) ?? '待录入'}</strong>
      </p>
      <p className="sv-muted">
        按成长档案内全部学期成绩计算。示例采用百分制，60 分以下为 0，及格后按（分数 − 50）÷ 10
        计算，最高 4.0。学校正式算法可能不同。
      </p>
      <div className="sv-row">
        <label>
          目标绩点
          <input
            type="number"
            min={0}
            max={4}
            step=".1"
            value={growth.target}
            onChange={e =>
              set({ ...growth, target: Math.max(0, Math.min(4, Number(e.target.value))) })
            }
          />
        </label>
        <label>
          预计新增学分
          <input
            type="number"
            min={0}
            step=".5"
            value={more}
            onChange={e => setMore(+e.target.value)}
          />
        </label>
        {required !== null &&
          (required > 4.000001
            ? '当前新增学分不足以达标'
            : required <= 0
              ? '已满足目标'
              : '新增课程需平均达到 ' + required.toFixed(2))}
      </div>
      <button
        onClick={() => {
          const form = document.querySelector<HTMLElement>('#record-entry form')
          if (form) form.scrollIntoView({ block: 'center' })
          else location.hash = 'growth'
        }}
      >
        录入课程成绩
      </button>
    </section>
  )
}

export default function Growth() {
  const [data, set] = useSection('growth', initialGrowth)
  const [type, select] = useState<Entry['type']>('课程成绩'),
    [q, filter] = useState('')
  const [year, pick] = useState(''),
    [error, tell] = useState('')
  const course = type === '课程成绩',
    duration = type === '学习时长'
  const rows = data.entries
    .filter(x => x.date.startsWith(year) && (x.title + x.summary + x.type).includes(q))
    .sort((a, b) => b.date.localeCompare(a.date))
  const text = rows
    .map(
      x =>
        '## ' +
        x.date +
        ' · ' +
        x.type +
        ' · ' +
        x.title +
        '\n' +
        (x.type === '课程成绩'
          ? x.score + ' 分，' + x.credits + ' 学分'
          : x.type === '学习时长'
            ? x.score + ' 分钟'
            : '') +
        '\n' +
        x.summary
    )
    .join('\n\n')
  const [bank] = useSection('exams', initial)
  const [agenda] = useSection('schedule', emptyAgenda)
  const wrong = Object.values(bank.records).filter(r => r.wrong).length
  const revisions = bank.revisions?.filter(r => !r.done).length || 0
  const completed = agenda.rows.filter(r => r.done && r.kind === '复习')
  const minutes = rows.filter(x => x.type === '学习时长').reduce((n, x) => n + x.score, 0)
  return (
    <div className="sv-stack">
      <PracticeMetrics />
      <section className="sv-card">
        <h2>学习复盘</h2>
        <div className="sv-metrics">
          <div>
            <span>已完成复习</span>
            <strong>{completed.length}</strong> 项
          </div>
          <div>
            <span>四六级错题</span>
            <strong>{wrong}</strong> 道
          </div>
          <div>
            <span>写作与翻译待订正</span>
            <strong>{revisions}</strong> 篇
          </div>
        </div>
        {bank.recent.slice(0, 3).map((r, i) => (
          <div className="sv-item" key={i}>
            <strong>{r.title}</strong>
            {new Date(r.at).toLocaleDateString()} · 客观题答对 {r.correct} / {r.objective}
          </div>
        ))}
        <div className="sv-row">
          <a href="#exams">去练真题 →</a>
          {revisions > 0 && <a href="#exams?tab=revise">继续订正 →</a>}
          <a href="#planning">安排复习 →</a>
        </div>
      </section>
      <MasteryHeatmap />
      <Gpa />
      <section className="sv-card" id="record-entry">
        <div className="sv-metrics">
          <div>
            <span>当前筛选经历</span>
            <strong>{rows.length}</strong> 条
          </div>
          <div>
            <span>累计登记学习</span>
            <strong>{(minutes / 60).toFixed(1)}</strong> 小时
          </div>
        </div>
        <h2>添加经历</h2>
        <form
          className="sv-row"
          onSubmit={e => {
            e.preventDefault()
            const form = e.currentTarget,
              f = new FormData(form),
              title = String(f.get('title')).trim()
            if (!title || data.entries.length >= 2000) {
              tell('请填写名称，最多保留 2000 条记录')
              return
            }
            const entry = {
              id: crypto.randomUUID(),
              type,
              title,
              summary: String(f.get('summary')),
              date: String(f.get('date')),
              score: Number(f.get('score')),
              credits: Number(f.get('credits')),
            }
            set({ ...data, entries: [entry, ...data.entries] })
            filter('')
            pick('')
            tell('已记入成长档案')
            form.reset()
          }}
        >
          <label>
            记录类别
            <select value={type} onChange={e => select(e.target.value as Entry['type'])}>
              {types.map(t => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </label>
          <label>
            日期
            <input required name="date" type="date" defaultValue={local(new Date()).slice(0, 10)} />
          </label>
          <label>
            名称
            <input required name="title" placeholder="课程或经历名称" maxLength={80} />
          </label>
          {(course || duration) && (
            <label>
              {course ? '百分制成绩' : '学习分钟'}
              <input
                name="score"
                type="number"
                required
                min={course ? 0 : 1}
                step={course ? '.1' : 1}
                max={course ? 100 : 1440}
              />
            </label>
          )}
          {course && (
            <label>
              学分
              <input name="credits" type="number" required min=".1" step=".1" max={100} />
            </label>
          )}
          <label>
            备注
            <input name="summary" placeholder="学期、成果或证明" maxLength={800} />
          </label>
          <button className="sv-primary">保存记录</button>
        </form>
        <p role="status">{error}</p>
      </section>
      <section className="sv-card">
        <div className="sv-row">
          <select aria-label="年份" value={year} onChange={e => pick(e.target.value)}>
            <option value="">全部年份</option>
            {[...new Set(data.entries.map(x => x.date.slice(0, 4)))].map(x => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <input placeholder="查找记录" value={q} onChange={e => filter(e.target.value)} />
          <button
            disabled={!text}
            onClick={() => download('成长档案.md', new Blob(['# 成长档案\n\n' + text]))}
          >
            导出当前档案
          </button>
        </div>
        {!rows.length && <p className="sv-blank">当前筛选下暂无记录</p>}
        {rows.map(r => (
          <div className="sv-item" key={r.id}>
            <span>
              {r.date} · {r.type}
            </span>
            <strong>{r.title}</strong>
            <span>
              {r.type === '课程成绩'
                ? r.score + ' 分 · ' + r.credits + ' 学分'
                : r.type === '学习时长'
                  ? r.score + ' 分钟'
                  : ''}{' '}
              {r.summary}
            </span>
            <button
              onClick={() => {
                if (confirm('确定移除此项记录？'))
                  set({ ...data, entries: data.entries.filter(x => x.id !== r.id) })
              }}
            >
              移除
            </button>
          </div>
        ))}
        <Assistant task="growth" context={text} />
      </section>
    </div>
  )
}
