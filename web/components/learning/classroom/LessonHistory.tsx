import { ArrowRight, RotateCw } from 'lucide-react'
import { labels, type Job } from './job'

type Props = { jobs: Job[]; enter: (id: string) => void; busy: boolean }
const playable = (job: Job) => job.stage && job.status === 'succeeded'

export function ContinueLesson({ jobs, enter, busy }: Props) {
  const last = jobs.find(j => playable(j) && j.opened_ms && j.opened_ms > 0)
  if (!last?.opened_ms) return null
  return (
    <section className="maic-row maic-resume" aria-label="继续学习">
      <div className="maic-heading">
        <strong>{last.topic}</strong>
        <small>上次打开 · {new Date(last.opened_ms).toLocaleString('zh-CN')}</small>
      </div>
      <button
        type="button"
        className="maic-create"
        disabled={busy}
        onClick={() => enter(last.request)}
      >
        继续上次课堂 <ArrowRight size={16} />
      </button>
    </section>
  )
}

export function LessonHistory({
  jobs,
  enter,
  busy,
  message,
  offline,
  pending,
  send,
}: Props & {
  message: string
  offline: boolean
  pending?: Job
  send: (action: string, params?: { request: string }) => void
}) {
  const recent = !offline && jobs.find(playable)
  return (
    <>
      <div className="maic-row">
        <h2>我的课堂</h2>
        <button disabled={busy} onClick={() => void send('list')}>
          <RotateCw size={14} /> 刷新记录
        </button>
      </div>
      {!jobs.length && !busy && !message && <p>这门课还没有课堂。可按主题生成课堂或用教材练习。</p>}
      {jobs.map(j => (
        <article key={j.request}>
          <div>
            <strong>{j.topic}</strong>
            {j === recent && <span className="maic-recent">最近创建的可进入课堂</span>}
            <small>
              {new Date(j.created * 1000).toLocaleString('zh-CN')} · {labels[j.status]}
              {j.book && ' · 教材第 ' + j.page + ' 页'}
            </small>
            {j.status === 'running' && (
              <span>
                {' '}
                {j.progress}%{' '}
                <progress aria-label={j.topic + '生成进度'} value={j.progress} max={100} />
              </span>
            )}
          </div>
          {['running', 'queued'].includes(j.status) &&
            pending?.request !== j.request &&
            !offline && (
              <button disabled={busy} onClick={() => void send('refresh', { request: j.request })}>
                查询进度
              </button>
            )}
          {j.stage && !offline && (
            <button disabled={busy && !pending} onClick={() => enter(j.request)}>
              {j.status === 'succeeded' ? '进入课堂' : '预览已生成内容'} <ArrowRight size={16} />
            </button>
          )}
        </article>
      ))}
    </>
  )
}
