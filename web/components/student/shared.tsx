'use client'
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type Dispatch,
  type SetStateAction,
} from 'react'
import { apiFetch } from '@/lib/api'
import { scopedUrl, activeWorkspaceId } from '@/lib/workspace-scope'
import { RECOVERY_PRINCIPAL_CHANGED, recoveryPrincipal } from '@/lib/recovery-principal'
import { CARDS_QUEUED_EVENT, drainCardDrafts } from './cards/bridge'
import { createCard, MAX_CARDS, type CardsState } from './cards/model'
import { Sparkles } from 'lucide-react'

const base = '/api/question-notebook/practice/cn/v1/student'
type Quota = { used: number; daily: number; tier: string; enabled: boolean; tasks: string[] }
type Row = { revision: number; data: unknown }
const Identity = createContext('')
const retired = 'student:reset'
type Snapshot = { identity: string; sections: Record<string, Row>; quota: Quota }
type RequestFn = <T>(path: string, body?: unknown) => Promise<T>

export function useStudentRequest(): RequestFn {
  const scope = activeWorkspaceId()
  const identity = useContext(Identity)
  return useCallback(
    async <T,>(path: string, body?: unknown) => {
      const res = await apiFetch(scopedUrl(base + path, scope), {
        cache: 'no-store',
        headers: {
          ...(identity && { 'X-Student-Identity': identity }),
          ...(body !== undefined && { 'Content-Type': 'application/json' }),
        },
        ...(body === undefined
          ? {}
          : {
              method: 'POST',
              body: JSON.stringify(body),
            }),
      })
      if (identity && (res.status === 412 || res.status === 401))
        window.dispatchEvent(new Event(retired))
      if (!res.ok) throw new Error(String(res.status))
      return (await res.json()) as T
    },
    [scope, identity]
  )
}

export function useStudentTime() {
  const [time, update] = useState(() => Date.now())
  useEffect(() => {
    const refresh = () => update(Date.now())
    const id = setInterval(refresh, 15000)
    window.addEventListener('focus', refresh)
    return () => {
      clearInterval(id)
      window.removeEventListener('focus', refresh)
    }
  }, [])
  return time
}

export function download(name: string, blob: Blob) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name.replace(/[\\/:*?"<>|]/g, '-')
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 60000)
}
export async function convert(mode: string, files: Blob[], pages = '', paper = 'A4') {
  const data = new FormData()
  data.set('mode', mode)
  data.set('pages', pages)
  data.set('paper', paper)
  files.forEach(file => data.append('files', file))
  const res = await apiFetch(scopedUrl(base + '/convert'), { method: 'POST', body: data })
  if (!res.ok)
    throw new Error(
      res.status === 413 ? '文件合计请控制在 16 MB 内' : '转换失败，请检查格式、页码或本机转换组件'
    )
  return res
}
export async function word(name: string, markdown: string, paper: 'A4' | 'A3' = 'A4') {
  const res = await convert('docx', [new Blob([markdown])], '', paper)
  download(name.replace(/\.docx$/i, '') + '.docx', await res.blob())
}
export async function extract(file: File): Promise<string> {
  const res = await convert('extract', [file])
  return (await res.json()).text
}

export type PublicPaper = {
  interactive?: boolean
  playable?: boolean
  subject: '英语四级' | '英语六级'
  year: number
  month: number
  paper: number
  url: string
  source: string
  answers?: string
  audio?: string
  tracks?: { name: string; url: string }[]
  combined?: string
}
type Feed<T> = {
  contestSync?: { checked: string; state: string; ok: number; total: number; refreshed?: string[] }
  items: T[]
  updated: string
  error: string
  sync?: { configured: boolean; state: string; added: number; checked: string }
  catalog?: PublicPaper[]
  catalogUpdated?: string
  catalogStatus?: string
}
export function useFeed<T>(area: 'exams' | 'contests') {
  const request = useStudentRequest()
  const [feed, setFeed] = useState<Feed<T>>({ items: [], updated: '', error: '' })
  useEffect(() => {
    let live = true,
      pending = false
    async function poll() {
      if (!live || pending) return
      pending = true
      try {
        const next = await request<Feed<T>>('/feed/' + area)
        if (live)
          setFeed(prev =>
            prev.updated === next.updated &&
            prev.contestSync?.checked === next.contestSync?.checked &&
            prev.catalogUpdated === next.catalogUpdated &&
            prev.catalogStatus === next.catalogStatus &&
            prev.sync?.checked === next.sync?.checked &&
            !prev.error
              ? prev
              : { ...next, error: '' }
          )
      } catch {
        if (live) setFeed(prev => ({ ...prev, error: '暂时无法刷新，保留上次内容' }))
      } finally {
        pending = false
      }
    }
    void poll()
    const id = setInterval(poll, 30000)
    window.addEventListener('focus', poll)
    return () => {
      live = false
      clearInterval(id)
      window.removeEventListener('focus', poll)
    }
  }, [area, request])
  return feed
}
type Ctx = {
  data: Record<string, unknown>
  change: (area: string, fn: (prev: unknown) => unknown) => void
  quota: Quota
  consume: () => void
}
const Context = createContext<Ctx | null>(null)
export function useSection<T>(area: string, initial: T): [T, Dispatch<SetStateAction<T>>] {
  const { data, change } = useContext(Context)!
  const first = useRef(initial)
  const set = useCallback<Dispatch<SetStateAction<T>>>(
    next =>
      change(area, prev =>
        typeof next === 'function' ? (next as (old: T) => T)((prev ?? first.current) as T) : next
      ),
    [area, change]
  )
  return [(data[area] ?? initial) as T, set]
}

export function StudentProvider({ children }: { children: ReactNode }) {
  const request = useStudentRequest()
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    let principal = recoveryPrincipal()
    const reset = () => {
      live = false
      setSnapshot(undefined)
      setFailed(true)
    }
    const check = () => {
      const current = recoveryPrincipal()
      if (principal !== null && principal !== current) reset()
      principal = current
    }
    window.addEventListener(RECOVERY_PRINCIPAL_CHANGED, check)
    window.addEventListener(retired, reset)
    request<Snapshot>('/desk')
      .then(res => {
        if (live) setSnapshot(res)
      })
      .catch(() => {
        if (live) setFailed(true)
      })
    return () => {
      live = false
      window.removeEventListener(RECOVERY_PRINCIPAL_CHANGED, check)
      window.removeEventListener(retired, reset)
    }
  }, [request])
  if (!snapshot)
    return (
      <div className="sv-card" role="status">
        {failed ? '学生中心暂不可用，请核对本机课程服务与登录状态。' : '正在读取学习空间…'}{' '}
        <a href="/learning">返回学习</a>
      </div>
    )
  return (
    <Identity.Provider value={snapshot.identity}>
      <Saved initial={snapshot}>{children}</Saved>
    </Identity.Provider>
  )
}

function Saved({ initial, children }: { initial: Snapshot; children: ReactNode }) {
  const request = useStudentRequest()
  const [quota, setQuota] = useState(initial.quota)
  const [data, setData] = useState(() =>
    Object.fromEntries(Object.entries(initial.sections).map(([k, v]) => [k, v.data]))
  )
  const current = useRef(data)
  const rev = useRef(
    Object.fromEntries(Object.entries(initial.sections).map(([k, v]) => [k, v.revision]))
  )
  const dirty = useRef(new Set<string>()),
    busy = useRef(false)
  const [status, setStatus] = useState('已同步')
  const [error, setError] = useState('')
  const change = useCallback((key: string, fn: (v: unknown) => unknown) => {
    const before = current.current[key],
      next = fn(before)
    if (before === next) return
    dirty.current.add(key)
    current.current = { ...current.current, [key]: next }
    setData(current.current)
    setStatus('保存中…')
  }, [])
  const blocked = useRef(new Map<string, string>())
  const flush = useCallback(async () => {
    if (busy.current || !dirty.current.size) return
    busy.current = true
    try {
      for (const area of dirty.current) {
        if (blocked.current.has(area)) continue
        const value = current.current[area]
        try {
          const res = await request<{ revision: number }>('/save', {
            area,
            revision: rev.current[area] ?? 0,
            data: value,
          })
          rev.current[area] = res.revision
          if (current.current[area] === value) dirty.current.delete(area)
        } catch (e) {
          const names: Record<string, string> = {
            notes: '笔记',
            exams: '刷题',
            contests: '竞赛',
            schedule: '课表',
            resources: '资源',
            tools: '工具箱',
            growth: '成长档案',
            research: '科研工作台',
            cards: '记忆卡片',
          }
          blocked.current.set(
            area,
            (names[area] ?? area) +
              ' · ' +
              (String(e).includes('409')
                ? '其他窗口已修改同一模块。请先备份当前草稿，再刷新页面。'
                : String(e).includes('413')
                  ? '内容超过 12 MB，请精简后重试。'
                  : '保存失败，请备份草稿并重试。')
          )
        }
      }
      setError([...blocked.current.values()].join(' '))
      setStatus(blocked.current.size ? '部分未保存' : dirty.current.size ? '保存中…' : '已同步')
    } finally {
      busy.current = false
    }
  }, [request])
  useEffect(() => {
    const mergeQueuedCards = () => {
      const drafts = drainCardDrafts()
      if (!drafts.length) return
      change('cards', prev => {
        const baseState = (prev as CardsState | undefined) ?? { items: [] }
        const nextItems = [...(baseState.items ?? [])]
        for (const draft of drafts) {
          if (nextItems.length >= MAX_CARDS) break
          const front = draft.front.trim()
          if (!front) continue
          if (nextItems.some(c => c.front === front && c.source.label === draft.source.label))
            continue
          nextItems.unshift(createCard(draft))
        }
        return nextItems.length === (baseState.items ?? []).length ? prev : { items: nextItems }
      })
    }
    mergeQueuedCards()
    window.addEventListener(CARDS_QUEUED_EVENT, mergeQueuedCards)
    return () => window.removeEventListener(CARDS_QUEUED_EVENT, mergeQueuedCards)
  }, [change])
  useEffect(() => {
    const id = setInterval(() => {
      if (dirty.current.size > blocked.current.size) void flush()
    }, 700)
    const before = (e: BeforeUnloadEvent) => {
      if (dirty.current.size) {
        e.preventDefault()
        e.returnValue = ''
      }
    }
    window.addEventListener('beforeunload', before)
    return () => {
      clearInterval(id)
      window.removeEventListener('beforeunload', before)
      void flush()
    }
  }, [flush])
  useEffect(() => {
    // Pull a clean snapshot only if nothing changed during the request.
    let live = true
    async function refresh() {
      if (busy.current || dirty.current.size || document.hidden) return
      const started = current.current
      try {
        const next = await request<Snapshot>('/desk')
        if (!live || started !== current.current || busy.current || dirty.current.size) return
        setQuota(next.quota)
        const pending = Object.entries(next.sections).filter(
          ([k, v]) => v.revision > (rev.current[k] ?? 0)
        )
        if (!pending.length) return
        const copy = { ...current.current }
        for (const [k, v] of pending) {
          copy[k] = v.data
          rev.current[k] = v.revision
        }
        current.current = copy
        setData(copy)
      } catch {
        /* Offline changes stay in memory until saved. */
      }
    }
    window.addEventListener('focus', refresh)
    return () => {
      live = false
      window.removeEventListener('focus', refresh)
    }
  }, [request])
  const consume = useCallback(() => setQuota(prev => ({ ...prev, used: prev.used + 1 })), [])
  return (
    <Context.Provider value={{ data, change, quota, consume }}>
      <div className="sv-sync">
        <span role="status">{status}</span> ·{' '}
        {quota.enabled
          ? quota.tier + ' · 今日 AI ' + quota.used + '/' + quota.daily
          : '本机模式'}
      </div>
      {error && (
        <div role="alert" className="sv-card">
          {error}{' '}
          <button onClick={() => download('学生中心备份.json', new Blob([JSON.stringify(data)]))}>
            备份草稿
          </button>{' '}
          <button
            onClick={() => {
              blocked.current.clear()
              void flush()
            }}
          >
            重试
          </button>
        </div>
      )}
      {children}
    </Context.Provider>
  )
}
const actions = {
  notes: [
    '解释选文',
    '补充知识点',
    '检查笔记错误',
    '总结本章',
    '生成 Mermaid 思维导图',
    '生成练习及答案',
    '生成复习卡片',
    '查找关联知识点',
  ],
  exams: ['按评分要点批改并给出改进建议', '根据薄弱项组卷并附解析', '分步讲解', '翻译并润色'],
  contests: [
    '分析要求并制定备赛计划',
    '推荐竞赛与学习资料',
    '分析历年赛题',
    '生成模拟训练',
    '核对 AI 使用限制',
  ],
  growth: ['生成简历草稿', '规划保研准备', '制定求职计划'],
  tools: ['识别并校正 LaTeX 公式', '讲解英文用法'],
  schedule: ['制定复习计划'],
  resources: ['梳理学习路线'],
}
export function Assistant({ task, context, customPreview = false }: {
  task: keyof typeof actions; context: string; customPreview?: boolean
}) {
  const [open, toggle] = useState(customPreview),
    [text, edit] = useState(customPreview ? context : ''),
    [answer, setAnswer] = useState(''),
    [busy, setBusy] = useState(false)
  const desk = useContext(Context)
  const quota = desk?.quota
  const consume = () => desk?.consume()
  const request = useStudentRequest()
  const limited = quota?.tier === '北京百炼'
  const tooLong = limited ? new TextEncoder().encode(text.trim()).length > 3200 : text.length > 8000
  const allowed = quota?.enabled && quota.tasks.includes(task) && quota.used < quota.daily
  async function submit() {
    setBusy(true)
    try {
      const reply = await request<{ answer: string }>('/assist', {
        task,
        text,
        id: crypto.randomUUID(),
      })
      consume()
      setAnswer(reply.answer)
    } catch (e) {
      if (String(e).includes('502')) consume()
      setAnswer('请求未完成，请检查额度和模型配置。已发送的请求仍占用当日次数。')
    } finally {
      setBusy(false)
    }
  }
  const fill = (action: string) => {
    edit((action + '\n\n' + context).slice(0, 8000))
    setAnswer('')
  }
  return (
    <div className="sv-assistant">
      {!customPreview && <button
        onClick={() => {
          if (!open) fill(actions[task][0])
          toggle(!open)
        }}
        type="button"
        aria-expanded={open}
      >
        <Sparkles size={15} /> 学习助手
      </button>}
      {open && (
        <section className="sv-card">
          {!customPreview && <div className="sv-row">
            {actions[task].map(a => (
              <button type="button" key={a} onClick={() => fill(a)}>
                {a}
              </button>
            ))}
          </div>}
          {customPreview && <p>请检查以下题目与订正稿，移除个人信息。批改意见只供参考。</p>}
          <textarea
            rows={5}
            aria-label="发送内容预览"
            value={text}
            maxLength={8000}
            disabled={busy}
            onChange={e => { edit(e.target.value); setAnswer('') }}
          />
          <small>
            {tooLong && '内容超过上限，请删减后再发送。'}
            {limited ? '北京百炼仅处理预览区内容，最多 3200 字节（约 1000 个汉字）。' : '仅处理预览区的内容，最多 8000 字。'}
            {allowed
              ? '确认发送后由平台模型处理，请移除个人信息。'
              : '模型未开放或额度不足，可复制提示词。'}
          </small>
          <div className="sv-row">
            <button
              type="button"
              onClick={() =>
                navigator.clipboard.writeText(text).catch(() => setAnswer('请手动复制文本'))
              }
            >
              复制提示词
            </button>
            <button type="button" disabled={!allowed || busy || !text.trim() || tooLong} onClick={submit}>
              {busy ? '正在生成…' : '确认发送 · 1 次'}
            </button>
          </div>
          {answer && <p role="status" className="whitespace-pre-wrap [overflow-wrap:anywhere]">{answer}</p>}
        </section>
      )}
    </div>
  )
}
