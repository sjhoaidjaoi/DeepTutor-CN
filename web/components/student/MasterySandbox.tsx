'use client'

import { useMemo, useState } from 'react'
import { useSection, useStudentTime } from './shared'
import { initialCards, type CardsState } from './cards/model'
import { initial as initialExams } from './exams/domain'
import { emptyAgenda, MAX_AGENDA_ROWS, propose, type EventRow } from './agenda'
import { initialGrowth, type Entry } from './growth-data'
import {
  collectKnowledgeNodes,
  layoutKnowledgeGraph,
  masteryMeta,
  solveC2Plan,
  type KnowledgeNode,
  type MasteryState,
} from './mastery-solver'

type ExtendedGrowth = { entries: Entry[]; target: number; masteryNodes?: KnowledgeNode[] }

const QUICK_BUDGETS = [6, 10, 15, 20, 30]

function shortText(text: string, max: number) {
  return text.length > max ? text.slice(0, max - 1) + '…' : text
}

export function MasteryHeatmap() {
  const [cards] = useSection<CardsState>('cards', initialCards)
  const [exams] = useSection('exams', initialExams)
  const [agenda] = useSection('schedule', emptyAgenda)
  const [growth, setGrowth] = useSection<ExtendedGrowth>('growth', initialGrowth)
  const now = useStudentTime()

  const [view, setView] = useState<'graph' | 'grid'>('graph')
  const [filter, setFilter] = useState<'all' | MasteryState>('all')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [title, setTitle] = useState('')
  const [course, setCourse] = useState('')
  const [minutes, setMinutes] = useState(8)
  const [state, setState] = useState<MasteryState>('false_mastery')
  const [prereqId, setPrereqId] = useState('')

  const customNodes = growth.masteryNodes ?? []
  const nodes = useMemo(
    () => collectKnowledgeNodes(cards.items, exams.records, agenda.rows, customNodes, now),
    [cards.items, exams.records, agenda.rows, customNodes, now]
  )

  const counts = useMemo(() => {
    const map: Record<MasteryState, number> = { false_mastery: 0, due: 0, learning: 0, verified: 0 }
    nodes.forEach(n => {
      map[n.state] += 1
    })
    return map
  }, [nodes])

  const shown = filter === 'all' ? nodes : nodes.filter(n => n.state === filter)
  const layout = useMemo(() => layoutKnowledgeGraph(shown), [shown])
  const selectedNode = shown.find(n => n.id === selectedId) ?? null
  const byId = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes])

  const relatedEdges = useMemo(() => {
    const set = new Set<string>()
    if (!selectedId) return set
    layout.edges.forEach(e => {
      if (e.from === selectedId || e.to === selectedId) set.add(e.id)
    })
    return set
  }, [layout.edges, selectedId])

  return (
    <section className="sv-card" aria-label="知识掌握度热力图">
      <div className="sv-row" style={{ justifyContent: 'space-between' }}>
        <h2>知识掌握度图谱与热力图</h2>
        <div className="sv-row">
          <div className="sv-row" role="group" aria-label="图谱视图切换" style={{ gap: 6 }}>
            <button
              type="button"
              className={view === 'graph' ? 'sv-primary' : ''}
              aria-pressed={view === 'graph'}
              onClick={() => setView('graph')}
            >
              拓扑图谱
            </button>
            <button
              type="button"
              className={view === 'grid' ? 'sv-primary' : ''}
              aria-pressed={view === 'grid'}
              onClick={() => setView('grid')}
            >
              状态网格
            </button>
          </div>
          <a href="#cards">去合卷复测 →</a>
          <a href="#planning">去限时沙盘排程 →</a>
        </div>
      </div>
      <p className="sv-muted">
        自动聚合全局记忆卡、四六级错题与课程知识点，支持配置先修关系并直观区分「假会（高把握误判）」与「真会（隔日无提示复测通过）」。
      </p>

      <div className="sv-metrics sv-mastery-filters" role="group" aria-label="按掌握状态筛选">
        {(Object.entries(masteryMeta) as [MasteryState, (typeof masteryMeta)[MasteryState]][]).map(
          ([key, meta]) => (
            <button
              key={key}
              type="button"
              aria-pressed={filter === key}
              onClick={() => setFilter(filter === key ? 'all' : key)}
              style={{
                textAlign: 'left',
                border: `1px solid ${filter === key ? meta.color : meta.border}`,
                background: meta.bg,
                color: meta.color,
                borderRadius: 12,
                padding: '10px 12px',
                cursor: 'pointer',
              }}
            >
              <span style={{ display: 'block', fontSize: 12 }}>{meta.label}</span>
              <span><strong style={{ fontSize: 22 }}>{counts[key]}</strong> 项</span>
            </button>
          )
        )}
      </div>

      {!shown.length ? (
        <p className="sv-blank">
          当前筛选下暂无知识点节点。可在「记忆卡片」中录入要点，或在下方手动添加课程知识点。
        </p>
      ) : view === 'graph' ? (
        <div className="sv-stack" style={{ gap: 10 }}>
          <div
            style={{
              overflowX: 'auto',
              border: '1px solid var(--border)',
              borderRadius: 14,
              background: '#fcfdff',
              padding: 8,
            }}
          >
            <svg
              role="img"
              aria-label="知识掌握度拓扑图谱"
              viewBox={`0 0 ${layout.width} ${layout.height}`}
              style={{ width: '100%', minWidth: Math.min(layout.width, 460), height: 'auto', display: 'block' }}
            >
              <defs>
                <marker
                  id="kg-arrow"
                  viewBox="0 0 10 10"
                  refX="8"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
                </marker>
                <marker
                  id="kg-arrow-active"
                  viewBox="0 0 10 10"
                  refX="8"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 10 5 L 0 9 z" fill="#225fb3" />
                </marker>
              </defs>

              {layout.edges.map(edge => {
                const dx = Math.max(36, Math.abs(edge.x2 - edge.x1) * 0.5)
                const active = relatedEdges.has(edge.id)
                const c1x = edge.x1 <= edge.x2 ? edge.x1 + dx : edge.x1 - dx
                const c2x = edge.x1 <= edge.x2 ? edge.x2 - dx : edge.x2 + dx
                return (
                  <path
                    key={edge.id}
                    data-edge={edge.id}
                    d={`M ${edge.x1} ${edge.y1} C ${c1x} ${edge.y1}, ${c2x} ${edge.y2}, ${edge.x2} ${edge.y2}`}
                    fill="none"
                    stroke={active ? '#225fb3' : '#94a3b8'}
                    strokeWidth={active ? 2.5 : 1.6}
                    markerEnd={active ? 'url(#kg-arrow-active)' : 'url(#kg-arrow)'}
                  />
                )
              })}

              {layout.nodes.map(pos => {
                const meta = masteryMeta[pos.node.state]
                const isSelected = pos.node.id === selectedId
                return (
                  <g
                    key={pos.node.id}
                    role="button"
                    tabIndex={0}
                    aria-label={`${pos.node.title}，${meta.label}`}
                    style={{ cursor: 'pointer' }}
                    onClick={() => setSelectedId(isSelected ? null : pos.node.id)}
                    onKeyDown={e => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        setSelectedId(isSelected ? null : pos.node.id)
                      }
                    }}
                  >
                    <rect
                      x={pos.x}
                      y={pos.y}
                      width={pos.width}
                      height={pos.height}
                      rx={12}
                      fill={meta.bg}
                      stroke={isSelected ? '#225fb3' : meta.border}
                      strokeWidth={isSelected ? 2.4 : 1.4}
                    />
                    <text x={pos.x + 12} y={pos.y + 20} fontSize={11} fontWeight={600} fill={meta.color}>
                      {shortText(meta.label, 12)}
                    </text>
                    <text
                      x={pos.x + pos.width - 12}
                      y={pos.y + 20}
                      fontSize={10}
                      textAnchor="end"
                      fill="#64748b"
                    >
                      {pos.node.minutes} 分钟
                    </text>
                    <text x={pos.x + 12} y={pos.y + 42} fontSize={13} fontWeight={600} fill="#0f172a">
                      {shortText(pos.node.title, 13)}
                    </text>
                    <text x={pos.x + 12} y={pos.y + 60} fontSize={11} fill="#64748b">
                      {shortText(pos.node.course, 16)}
                    </text>
                  </g>
                )
              })}
            </svg>
          </div>

          {selectedNode && (
            <div
              aria-label="选中知识点详情"
              style={{
                border: '1px solid #bfdbfe',
                background: '#f8fbff',
                borderRadius: 12,
                padding: '10px 14px',
                fontSize: 13,
              }}
            >
              <div className="sv-row" style={{ justifyContent: 'space-between' }}>
                <strong>
                  {selectedNode.title} · {masteryMeta[selectedNode.state].label}
                </strong>
                <div className="sv-row">
                  {selectedNode.source === 'custom' && selectedNode.id.startsWith('custom:') && (
                    <button
                      type="button"
                      onClick={() => {
                        setGrowth(prev => ({
                          ...prev,
                          masteryNodes: (prev.masteryNodes ?? [])
                            .filter(x => x.id !== selectedNode.id)
                            .map(x => ({
                              ...x,
                              requires: x.requires.filter(r => r !== selectedNode.id),
                            })),
                        }))
                        setSelectedId(null)
                      }}
                    >
                      移除节点
                    </button>
                  )}
                  <button type="button" onClick={() => setSelectedId(null)}>
                    关闭
                  </button>
                </div>
              </div>
              <p className="sv-muted" style={{ marginTop: 4 }}>
                课程：{selectedNode.course} · 预计 {selectedNode.minutes} 分钟
                {selectedNode.requires.length > 0
                  ? ' · 前置先修：' +
                    selectedNode.requires.map(r => byId.get(r)?.title ?? r).join('、')
                  : ' · 无前置先修'}
              </p>
            </div>
          )}
        </div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 220px), 1fr))',
            gap: 10,
          }}
        >
          {shown.map(node => {
            const meta = masteryMeta[node.state]
            return (
              <div
                key={node.id}
                style={{
                  border: `1px solid ${meta.border}`,
                  background: meta.bg,
                  borderRadius: 12,
                  padding: '10px 12px',
                  display: 'grid',
                  gap: 4,
                }}
              >
                <div className="sv-row" style={{ justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontSize: 11, fontWeight: 600, color: meta.color }}>
                    {meta.label}
                  </span>
                  <span style={{ fontSize: 11, color: 'var(--muted-foreground)' }}>
                    {node.minutes} 分钟
                  </span>
                </div>
                <strong style={{ fontSize: 13 }}>{node.title}</strong>
                {node.requires.length > 0 && (
                  <span style={{ fontSize: 11, color: 'var(--muted-foreground)' }}>
                    先修：{node.requires.map(r => byId.get(r)?.title ?? r).join('、')}
                  </span>
                )}
                <div className="sv-row" style={{ justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontSize: 12, color: 'var(--muted-foreground)' }}>
                    {node.course}
                  </span>
                  {node.source === 'custom' && node.id.startsWith('custom:') && (
                    <button
                      type="button"
                      style={{ fontSize: 11 }}
                      onClick={() =>
                        setGrowth(prev => ({
                          ...prev,
                          masteryNodes: (prev.masteryNodes ?? [])
                            .filter(x => x.id !== node.id)
                            .map(x => ({
                              ...x,
                              requires: x.requires.filter(r => r !== node.id),
                            })),
                        }))
                      }
                    >
                      移除
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}

      <form
        className="sv-row"
        onSubmit={e => {
          e.preventDefault()
          if (!title.trim()) return
          const id = 'custom:' + Date.now()
          const item: KnowledgeNode = {
            id,
            title: title.trim(),
            course: course.trim() || '课程重点',
            minutes: Math.max(2, Math.min(60, Number(minutes) || 8)),
            state,
            requires: prereqId && byId.has(prereqId) ? [prereqId] : [],
            source: 'custom',
          }
          setGrowth(prev => ({
            ...prev,
            masteryNodes: [item, ...(prev.masteryNodes ?? [])].slice(0, 60),
          }))
          setTitle('')
          setCourse('')
          setPrereqId('')
        }}
      >
        <input
          aria-label="新增知识点名称"
          placeholder="手动添加课程知识点"
          value={title}
          onChange={e => setTitle(e.target.value)}
          maxLength={42}
        />
        <input
          aria-label="所属课程"
          placeholder="所属课程"
          value={course}
          onChange={e => setCourse(e.target.value)}
          maxLength={24}
        />
        <input
          aria-label="预计复习分钟"
          type="number"
          min={2}
          max={60}
          value={minutes}
          onChange={e => setMinutes(Number(e.target.value))}
          style={{ width: 84 }}
        />
        <select
          aria-label="初始掌握状态"
          value={state}
          onChange={e => setState(e.target.value as MasteryState)}
        >
          <option value="false_mastery">假会 · 高把握误判</option>
          <option value="due">即将遗忘 / 待复测</option>
          <option value="learning">巩固中</option>
          <option value="verified">真会 · 独立通过</option>
        </select>
        <select
          aria-label="前置先修知识点"
          value={prereqId}
          onChange={e => setPrereqId(e.target.value)}
        >
          <option value="">无前置先修</option>
          {nodes.map(n => (
            <option key={n.id} value={n.id}>
              先修：{n.title}
            </option>
          ))}
        </select>
        <button type="submit" className="sv-primary">
          添加节点
        </button>
      </form>
    </section>
  )
}

export function C2TimeSandbox() {
  const [cards] = useSection<CardsState>('cards', initialCards)
  const [exams] = useSection('exams', initialExams)
  const [agenda, setAgenda] = useSection('schedule', emptyAgenda)
  const [growth] = useSection<ExtendedGrowth>('growth', initialGrowth)
  const now = useStudentTime()

  const [budget, setBudget] = useState(15)
  const [notice, setNotice] = useState('')

  const nodes = useMemo(
    () =>
      collectKnowledgeNodes(
        cards.items,
        exams.records,
        agenda.rows,
        growth.masteryNodes ?? [],
        now
      ),
    [cards.items, exams.records, agenda.rows, growth.masteryNodes, now]
  )

  const plan = useMemo(() => solveC2Plan(nodes, budget), [nodes, budget])

  function writeToSchedule() {
    if (!plan.chosen.length) return
    const end = new Date(now)
    end.setHours(23, 59, 0, 0)
    const rows: EventRow[] = propose(
      agenda.rows,
      {
        id: '',
        name: `C2 限时复习（${plan.chosen.length} 项）`,
        kind: '考试',
        at: new Date(+end - end.getTimezoneOffset() * 60000).toISOString().slice(0, 16),
        minutes: 1,
        weeks: 1,
        place: '',
      },
      Math.max(5, plan.usedMinutes),
      8,
      23,
      now
    )
    if (!rows.length) {
      setNotice('今日剩余空闲时段不足，未能写入课表。')
      return
    }
    setAgenda(prev => {
      if (prev.rows.length + rows.length > MAX_AGENDA_ROWS) return prev
      return { ...prev, rows: [...prev.rows, ...rows] }
    })
    setNotice(`已按课表空闲写入 ${rows.length} 段复习计划（共 ${plan.usedMinutes} 分钟）。`)
  }

  return (
    <section className="sv-card" aria-label="C2 限时排程交互沙盘">
      <div className="sv-row" style={{ justifyContent: 'space-between' }}>
        <h2>C2 限时排程交互沙盘</h2>
        <span className="sv-muted">
          已排入 {plan.usedMinutes} / {budget} 分钟 · 收益权重 {plan.totalGain}
        </span>
      </div>
      <p className="sv-muted">
        拖动时间滑块，实时观察系统如何按「假会误判 +3 / 未掌握 +2 / 到期 +1」与先修关系重排任务并解释暂缓原因。
      </p>

      <div className="sv-row">
        <label style={{ display: 'flex', alignItems: 'center', gap: 10, flex: 1, minWidth: 220 }}>
          <span>可用时间</span>
          <input
            type="range"
            aria-label="可用复习分钟滑块"
            min={5}
            max={60}
            step={1}
            value={budget}
            onChange={e => setBudget(Number(e.target.value))}
            style={{ flex: 1 }}
          />
          <strong>{budget} 分钟</strong>
        </label>
        <div className="sv-row" style={{ gap: 6 }}>
          {QUICK_BUDGETS.map(m => (
            <button
              key={m}
              type="button"
              className={budget === m ? 'sv-primary' : ''}
              onClick={() => setBudget(m)}
            >
              {m} 分钟
            </button>
          ))}
        </div>
      </div>

      {!nodes.length ? (
        <p className="sv-blank">
          暂无可排程知识点。请先在「记忆卡片」或「成绩与复盘 → 知识掌握度热力图」中添加任务。
        </p>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 280px), 1fr))',
            gap: 14,
          }}
        >
          <div style={{ border: '1px solid #bfdbfe', background: '#f8fbff', borderRadius: 12, padding: 12 }}>
            <strong style={{ color: '#225fb3' }}>本轮优先排入（{plan.chosen.length} 项）</strong>
            {!plan.chosen.length ? (
              <p className="sv-muted" style={{ marginTop: 8 }}>
                当前 {budget} 分钟内无法完整容纳任何待复习项，请适当增加时长。
              </p>
            ) : (
              <ol style={{ marginTop: 8, paddingLeft: 18, display: 'grid', gap: 8 }}>
                {plan.chosen.map(item => (
                  <li key={item.node.id} style={{ fontSize: 13 }}>
                    <strong>{item.node.title}</strong> · {item.node.minutes} 分钟
                    <div style={{ fontSize: 12, color: 'var(--muted-foreground)' }}>{item.reason}</div>
                  </li>
                ))}
              </ol>
            )}
          </div>

          <div style={{ border: '1px solid var(--border)', borderRadius: 12, padding: 12 }}>
            <strong>本轮暂缓（{plan.deferred.length} 项）</strong>
            {!plan.deferred.length ? (
              <p className="sv-muted" style={{ marginTop: 8 }}>
                全部待复习任务均已排入当前预算。
              </p>
            ) : (
              <ul style={{ marginTop: 8, paddingLeft: 18, display: 'grid', gap: 8 }}>
                {plan.deferred.map(item => (
                  <li key={item.node.id} style={{ fontSize: 13 }}>
                    <strong>{item.node.title}</strong> · {item.node.minutes} 分钟
                    <div style={{ fontSize: 12, color: 'var(--muted-foreground)' }}>{item.reason}</div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      <div className="sv-row">
        <button
          type="button"
          className="sv-primary"
          disabled={!plan.chosen.length}
          onClick={writeToSchedule}
        >
          按课表空闲写入今日计划
        </button>
        <a href="#schedule">查看课表 →</a>
        {notice && <span role="status" className="sv-muted">{notice}</span>}
      </div>
    </section>
  )
}
