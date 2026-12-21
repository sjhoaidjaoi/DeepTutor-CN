'use client'

import { useEffect, useRef, useState } from 'react'
import { Play, Pause, Square } from 'lucide-react'
import { Loop, type Cues } from './Loop'
import type { Question } from './domain'

const clock = (s: number) =>
  String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(Math.floor(s % 60)).padStart(2, '0')
const started = 'cet-audio-start'

function audioHost(value?: string) {
  if (!value?.startsWith('https://')) return ''
  try {
    return new URL(value).hostname
  } catch {
    return ''
  }
}

export function Listening({ q, cues }: { q: Question; cues?: Cues }) {
  const audio = useRef<HTMLAudioElement>(null)
  const speech = useRef<SpeechSynthesisUtterance | null>(null)
  const [playing, play] = useState(false)
  const [elapsed, seek] = useState(0)
  const [length, duration] = useState(0)
  const [speed, rate] = useState(1)
  const [error, warn] = useState('')
  const [local, read] = useState(false)
  const url = audioHost(q.audio) && !local ? q.audio : ''
  const text = q.transcript || ''
  useEffect(() => {
    const a = audio.current
    window.speechSynthesis?.getVoices()
    function stop() {
      if (!a?.paused) a?.pause()
      if (speech.current) {
        speech.current = null
        window.speechSynthesis?.cancel()
      }
    }
    function interrupt() {
      stop()
      play(false)
    }
    window.addEventListener(started, interrupt)
    return () => {
      window.removeEventListener(started, interrupt)
      stop()
    }
  }, [])
  function toggle() {
    const a = audio.current!
    if (playing) {
      if (url) a.pause()
      else {
        speech.current = null
        window.speechSynthesis?.cancel()
        seek(0)
      }
      play(false)
      return
    }
    window.dispatchEvent(new Event(started))
    warn('')
    if (url) {
      // Set the remote URL only after this specific listening track has been requested.
      if (error || !a.hasAttribute('src')) a.src = url
      a.playbackRate = speed
      void a.play().catch((err: unknown) => {
        // Pausing before buffering completes cancels play(). Reloading would erase the loop.
        if (err instanceof DOMException && err.name === 'AbortError') return
        warn(
          text
            ? '录音加载失败，请检查网络或使用本地朗读。'
            : '录音加载失败，请切换来源或使用本机录音。'
        )
        play(false)
      })
      return
    }
    const tts = window.speechSynthesis
    const voice = tts?.getVoices().find(v => v.localService && /^en(-|_)/i.test(v.lang))
    if (!voice || !text) {
      warn('未检测到本地英语语音。请安装英语语音包，或使用下方听力原文。')
      return
    }
    const sentence = new SpeechSynthesisUtterance(text)
    speech.current = sentence
    sentence.voice = voice
    sentence.lang = voice.lang
    sentence.rate = speed
    seek(0)
    play(true)
    sentence.onboundary = e => {
      if (speech.current === sentence) seek(e.charIndex)
    }
    sentence.onend = () => {
      if (speech.current === sentence) {
        speech.current = null
        play(false)
        seek(text.length)
      }
    }
    sentence.onerror = () => {
      if (speech.current === sentence) {
        speech.current = null
        play(false)
        warn('本地朗读中断，请重试。')
      }
    }
    tts.speak(sentence)
  }
  const Action = playing ? (url ? Pause : Square) : Play
  return (
    <>
      <div className="cet-audio">
        <audio
          ref={audio}
          preload="none"
          onError={() => {
            if (!url) return
            play(false)
            warn('录音播放中断，请重试或切换音频来源。')
          }}
          onPlay={() => play(true)}
          onPause={() => play(false)}
          onEnded={() => play(false)}
          onLoadedMetadata={e => {
            duration(Number.isFinite(e.currentTarget.duration) ? e.currentTarget.duration : 0)
            e.currentTarget.playbackRate = speed
          }}
          onTimeUpdate={e => {
            if (url) seek(e.currentTarget.currentTime)
          }}
        />
        <button
          aria-label={playing ? (url ? '暂停听力' : '停止朗读') : url ? '播放原音' : '播放听力'}
          onClick={toggle}
        >
          <Action size={17} fill="currentColor" />
        </button>
        {url ? (
          <>
            <button
              aria-label="回听十秒"
              disabled={!elapsed}
              onClick={() => {
                const a = audio.current!
                a.currentTime = Math.max(0, a.currentTime - 10)
                seek(a.currentTime)
              }}
            >
              −10s
            </button>
            <span>{clock(elapsed)}</span>
            <input
              type="range"
              min={0}
              max={length || 1}
              disabled={!length}
              step={0.1}
              value={elapsed}
              onChange={e => {
                audio.current!.currentTime = Number(e.target.value)
              }}
              aria-label="听力进度"
            />
            <span>{clock(length)}</span>
          </>
        ) : (
          <>
            <span>本地朗读</span>
            <progress value={elapsed} max={Math.max(text.length, 1)} aria-label="朗读进度" />
          </>
        )}
        <select
          aria-label="听力倍速"
          value={speed}
          disabled={!url && playing}
          onChange={e => {
            const v = Number(e.target.value)
            rate(v)
            audio.current!.playbackRate = v
          }}
        >
          {[0.5, 0.75, 1, 1.25, 1.5, 2].map(r => (
            <option key={r} value={r}>
              {r}×
            </option>
          ))}
        </select>
      </div>
      {url && <Loop key={url} audio={audio} cues={cues} />}
      {url && <p className="sv-muted">播放时将从 {audioHost(url)} 加载录音。</p>}
      {error && (
        <div className="sv-muted" role="status">
          {error}
          {url && <button onClick={toggle}>重试播放</button>}
          {url && text ? (
            <button
              onClick={() => {
                read(true)
                warn('')
                seek(0)
              }}
            >
              使用本地朗读
            </button>
          ) : (
            text && (
              <details>
                <summary>查看听力原文</summary>
                {text}
              </details>
            )
          )}
        </div>
      )}
    </>
  )
}
