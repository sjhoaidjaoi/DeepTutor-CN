'use client'

import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { FilePlus2 } from 'lucide-react'
import { ClassroomEntry } from '../classroom/ClassroomBridge'
import { study } from '@/lib/course-library'
import { courseBooks } from '../practice/TextbookMenu'
import type { CourseActions } from '../practice/materialActions'

function subscribe(change: () => void) {
  window.addEventListener('hashchange', change)
  return () => window.removeEventListener('hashchange', change)
}
function selectedBook() {
  return new URLSearchParams(location.hash.split('?')[1]).get('book') || ''
}

// Each local single-user launcher has its own IndexedDB origin. Never share
// this browser profile with another DeepTutor host or a community account.
function localOrigin() {
  if (location.origin === 'http://127.0.0.1:19066') return 'http://127.0.0.1:19067'
  if (location.origin === 'http://127.0.0.1:19064') return 'http://127.0.0.1:19068'
  return ''
}

export default function CloseBookPanel({
  port,
  active,
}: {
  port: CourseActions | null
  active: boolean
}) {
  const origin = localOrigin()
  const frame = useRef<HTMLIFrameElement>(null)
  const [attempt, retry] = useState(0)
  const [status, setStatus] = useState<'starting' | 'ready' | 'error'>('starting')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const id = useSyncExternalStore(subscribe, selectedBook, () => '')
  const course = port?.current
  const book = course && courseBooks(course).find(b => b.id === id)
  const scope = JSON.stringify([port?.workspace, course?.id, id, active])
  const [previousScope, setPreviousScope] = useState(scope)
  const pending = useRef('')

  if (previousScope !== scope) {
    setPreviousScope(scope)
    setMessage('')
    setBusy(false)
  }
  useEffect(() => {
    return () => {
      pending.current = ''
    }
  }, [scope])

  useEffect(() => {
    if (!origin) return
    const timer = window.setTimeout(() => setStatus('error'), 20000)
    function receive(e: MessageEvent) {
      if (e.origin !== origin || e.source !== frame.current?.contentWindow) return
      if (e.data?.type === 'forklearn.ready') {
        clearTimeout(timer)
        setStatus('ready')
      }
      if (
        e.data?.type === 'forklearn.imported' &&
        pending.current &&
        e.data.request === pending.current
      ) {
        pending.current = ''
        setBusy(false)
        setMessage(e.data.ok ? '已打开课程资料' : '导入未完成，请检查文件或稍后重试。')
      }
    }
    window.addEventListener('message', receive)
    frame.current?.contentWindow?.postMessage({ type: 'deeptutor.ping' }, origin)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('message', receive)
    }
  }, [origin, attempt])

  async function transfer() {
    if (!book || !course || !port || busy || pending.current || port.locked || port.busy) return
    const request = crypto.randomUUID()
    pending.current = request
    setBusy(true)
    setMessage('正在读取课程资料…')
    try {
      const file = await study<{ name: string; content: string; digest: string }>(
        port.workspace,
        'courses/' + course.id + '/lecture-file',
        { book: id }
      )
      if (pending.current !== request) return
      const bytes = Uint8Array.from(atob(file.content), ch => ch.charCodeAt(0))
      setMessage('正在导入…')
      frame.current?.contentWindow?.postMessage(
        {
          type: 'deeptutor.file',
          request,
          file: new File([bytes], file.name),
          digest: file.digest,
        },
        origin
      )
      window.setTimeout(() => {
        if (pending.current !== request) return
        pending.current = ''
        setMessage('请在学习主题里检查导入进度。')
        setBusy(false)
      }, 90000)
    } catch {
      if (pending.current !== request) return
      pending.current = ''
      setMessage('暂时无法复制，请确认资料可用且没有进行中的测验。')
      setBusy(false)
    }
  }

  if (
    !origin ||
    process.env.NEXT_PUBLIC_AUTH_ENABLED === 'true' ||
    process.env.NEXT_PUBLIC_CN_COMMUNITY === '1'
  )
    return <p role="status">请通过本机「启动课件精讲」打开独立的个人学习空间。</p>

  return (
    <section
      hidden={!active}
      aria-label="课件精讲"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-white text-slate-800"
    >
      {(id || status === 'starting') && (
        <div className="flex min-h-10 flex-wrap items-center gap-3 border-b px-4 py-1 text-sm">
          {id && book && (
            <button
              onClick={transfer}
              title="将当前文件复制到本机 ForkLearn 学习主题"
              disabled={busy || status !== 'ready' || port?.locked || port?.busy}
              className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-lg bg-blue-50 px-3 py-1 text-blue-800 disabled:opacity-50"
            >
              <FilePlus2 size={15} />{' '}
              <span className="max-w-[48vw] truncate">导入「{book.name}」</span>
            </button>
          )}
          {course && book && <ClassroomEntry course={course} entry={{book: book.id}} disabled={busy} />}
          {message && <span role="status">{message}</span>}
          {status === 'starting' && <span role="status">正在打开 ForkLearn…</span>}
          {id && (
            <a className="ml-auto text-slate-600 hover:text-blue-700" href="#resources">
              {course && !book ? '重新选择课程资料' : '我的资料'}
            </a>
          )}
        </div>
      )}
      {status === 'error' ? (
        <div role="alert" className="m-auto text-center">
          <p>未连接到本机 ForkLearn。请先运行「启动课件精讲」。</p>
          <button
            className="mt-3 text-blue-700"
            onClick={() => {
              setStatus('starting')
              retry(n => n + 1)
            }}
          >
            重新连接
          </button>
        </div>
      ) : (
        <iframe
          ref={frame}
          key={attempt}
          title="ForkLearn"
          src={origin + '/'}
          referrerPolicy="no-referrer"
          className="block min-h-0 w-full min-w-0 flex-1 border-0"
          sandbox="allow-scripts allow-same-origin allow-downloads allow-modals allow-forms allow-popups"
        />
      )}
    </section>
  )
}
