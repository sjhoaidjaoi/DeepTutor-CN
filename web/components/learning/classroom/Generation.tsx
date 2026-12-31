import { labels, type Job } from './job'

type Props = {
  job?: Job
  sending: boolean
  offline: boolean
  busy: boolean
  paused: boolean
  automatic: boolean
  enter: (request: string) => void
  check: () => void
  dismiss: () => void
}

export default function Generation({
  job,
  sending,
  offline,
  busy,
  paused,
  automatic,
  enter,
  check,
  dismiss,
}: Props) {
  const active = job && ['starting', 'running', 'queued'].includes(job.status)
  const manual = paused || offline || !job || job.status === 'unknown' || (active && !automatic)
  return (
    <section className="maic-generation" aria-label="本次课堂">
      <div>
        <strong>{job?.topic}</strong>
        <p role="status">
          {sending ? '正在提交…' : job ? labels[job.status] : '提交未确认，请先检查课堂记录。'}
        </p>
        {job?.status === 'running' && (
          <div className="maic-meter">
            <progress aria-label="本次生成进度" value={job.progress} max={100} /> {job.progress}%
          </div>
        )}
      </div>
      {!sending && (
        <>
          {manual && (
            <button type="button" disabled={busy} onClick={check}>
              检查本次记录
            </button>
          )}
          {job?.stage && !offline && (
            <button
              type="button"
              className="maic-create"
              disabled={busy}
              onClick={() => enter(job.request)}
            >
              {job.status === 'succeeded' ? '进入课堂' : '预览已生成内容'}
            </button>
          )}
          {(!active || !automatic) && (
            <button type="button" disabled={busy} onClick={dismiss}>
              返回创建
            </button>
          )}
        </>
      )}
    </section>
  )
}
