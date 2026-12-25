'use client'

import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, BookOpenCheck, LoaderCircle } from 'lucide-react'
import { useStudentRequest } from '../shared'
import { type Edition } from './catalog'
import type { Question, Extraction } from './domain'
import { LocalTrack } from './Loop'
import { Listening } from './Listening'

type Document = Extraction & { questions: Question[] }
export function OpenExam({
  item,
  ready,
  back,
}: {
  item: Edition
  ready: (doc: Document) => string
  back: () => void
}) {
  const request = useStudentRequest()
  const [retry, setRetry] = useState(0)
  const [error, warn] = useState('')
  const handle = useRef(ready)
  useEffect(() => {
    handle.current = ready
  }, [ready])
  useEffect(() => {
    let active = true
    request<Document>('/cet/' + item.id)
      .then(doc => {
        if (active) warn(handle.current(doc))
      })
      .catch(err => {
        if (active)
          warn(
            err.message === '422'
              ? '这份原卷暂时无法可靠分题，可能是无文字层的扫描件或多套合卷。'
              : '试卷来源暂时无法访问，请检查网络后重试。'
          )
      })
    return () => {
      active = false
    }
  }, [request, item.id, retry])
  return (
    <div className="ex-wrap">
      <div>
        <button onClick={back}>
          <ArrowLeft size={16} />
          返回试卷库
        </button>
      </div>
      <div className="cet-opening" role="status">
        {error ? <BookOpenCheck size={32} /> : <LoaderCircle className="animate-spin" size={28} />}
        <h3>{item.title}</h3>
        <p>{error || '正在读取试卷，匹配题号、录音和参考答案…'}</p>
        {error && (
          <div className="sv-row">
            <button
              onClick={() => {
                warn('')
                setRetry(v => v + 1)
              }}
            >
              重新读取
            </button>
            <a href={item.external?.url} rel="noreferrer" target="_blank">
              查看来源
            </a>
          </div>
        )}
      </div>
    </div>
  )
}

export function ExamAudio({
  tracks,
  question,
  marks,
}: {
  tracks: Extraction['tracks']
  question: Question
  marks?: {
    numbers: number[]
    byTrack: Record<string, Record<number, number>>
    save: (track: string, points: Record<number,number>) => void
  }
}) {
  const [choice, select] = useState(0)
  const [file, choose] = useState('')
  useEffect(
    () => () => {
      if (file) URL.revokeObjectURL(file)
    },
    [file]
  )
  return (
    <div>
      {tracks.length > 1 && (
        <select
          aria-label="切换录音来源"
          value={choice}
          onChange={e => {
            select(+e.target.value)
            choose('')
          }}
        >
          {tracks.map((track, i) => (
            <option key={track.url} value={i}>
              {track.name}
            </option>
          ))}
        </select>
      )}
      {file ? (
        <LocalTrack key={file} file={file} numbers={marks?.numbers} />
      ) : tracks[choice] ? (
        <Listening key={tracks[choice].url} q={{ ...question, audio: tracks[choice].url }}
          cues={marks && {
            numbers: marks.numbers,
            points: marks.byTrack[tracks[choice].url] ?? {},
            save: points => marks.save(tracks[choice].url, points),
          }} />
      ) : (
        <p role="status">暂无与本套题号对应的在线录音，可选择本机音频。</p>
      )}
      <details className="sv-muted">
        <summary>使用本机录音</summary>
        <input
          aria-label="选择本机听力"
          type="file"
          accept="audio/*"
          onChange={e => {
            const f = e.target.files?.[0]
            if (f) choose(URL.createObjectURL(f))
          }}
        />
        {file && <button onClick={() => choose('')}>切回在线录音</button>}
      </details>
    </div>
  )
}
