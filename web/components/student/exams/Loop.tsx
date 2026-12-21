'use client'

import { useState, useEffect, useRef, type RefObject } from 'react'

function rewind(track: HTMLAudioElement, seconds: number) {
  track.currentTime = seconds
}

const stamp = (time: number) =>
  Math.floor(time / 60) + ':' + (time % 60).toFixed(1).padStart(4, '0')

export type Cues = {
  numbers: number[]
  points: Record<number, number>
  save: (points: Record<number, number>) => void
  temporary?: boolean
}

export function Loop({ audio, cues }: { audio: RefObject<HTMLAudioElement | null>; cues?: Cues }) {
  const [selected, select] = useState(0)
  const number = cues?.numbers.includes(selected) ? selected : cues?.numbers[0]
  const at = number && cues?.points[number]
  const [ready, enable] = useState(false)
  const [start, from] = useState<number>()
  const [end, to] = useState<number>()
  const [message, tell] = useState('')
  const [active, loop] = useState(false)
  useEffect(() => {
    const el = audio.current
    if (!el) return
    const load = () => enable(Number.isFinite(el.duration) && el.duration > 0)
    const reset = () => { enable(false); loop(false); from(undefined); to(undefined); tell('') }
    load()
    el.addEventListener('loadedmetadata',load)
    el.addEventListener('emptied',reset)
    return () => {
      el.removeEventListener('loadedmetadata',load)
      el.removeEventListener('emptied',reset)
    }
  },[audio])
  useEffect(() => {
    const el = audio.current
    if (!el || start === undefined || end === undefined || !active) return
    rewind(el, start)
    let timer: ReturnType<typeof setTimeout>
    const check = () => {
      clearTimeout(timer)
      if (el.ended) return
      if (el.currentTime >= end || el.currentTime < start - 0.05) rewind(el, start)
      if (!el.paused && el.playbackRate > 0) {
        timer = setTimeout(check, Math.max(20, (end - el.currentTime) * 1000 / el.playbackRate))
      }
    }
    const resume = () => {
      rewind(el, start)
      void el.play().catch(() => { loop(false); tell('请再次点击播放。') })
    }
    const events = ['timeupdate', 'play', 'pause', 'ratechange', 'seeked']
    events.forEach(name => el.addEventListener(name, check))
    check()
    el.addEventListener('ended',resume)
    return () => {
      clearTimeout(timer)
      events.forEach(name => el.removeEventListener(name, check))
      el.removeEventListener('ended',resume)
    }
  }, [audio,start,end,active])
  if (!ready) return null
  return (
    <div className="sv-row" role="group" aria-label="分段精听">
      <button type="button" onClick={() => {
        from(audio.current!.currentTime); to(undefined); tell(''); loop(false)
      }}>标记起点</button>
      <button type="button" disabled={start === undefined} onClick={() => {
        const el = audio.current!
        if (start === undefined || el.currentTime-start < 0.5) {
          tell('终点至少要比起点晚 0.5 秒。')
          return
        }
        to(el.currentTime); tell(''); loop(true)
      }}>标记终点</button>
      {start !== undefined && (
        <>
          <span>{stamp(start)} – {end === undefined ? '待标记' : stamp(end)}</span>
          {end !== undefined && <button type="button" aria-pressed={active} onClick={() => {
            loop(!active)
          }}>{active ? '暂停循环' : '恢复循环'}</button>}
          <button type="button" onClick={() => { from(undefined); to(undefined); loop(false); tell('') }}>清除区间</button>
        </>
      )}
      {cues && number && (
        <div className="sv-row w-full" role="group" aria-label="按题回听">
          <select aria-label="听力题号" value={number} onChange={e => select(Number(e.target.value))}>
            {cues.numbers.map(n => <option value={n} key={n}>
              第 {n} 题{Number.isFinite(cues.points[n]) ? ' · '+stamp(cues.points[n]) : ''}
            </option>)}
          </select>
          <button type="button" onClick={() => {
            const el = audio.current
            if (!el || !Number.isFinite(el.currentTime) || el.currentTime >= el.duration) return
            cues.save({...cues.points, [number]:el.currentTime})
            tell('已记录第 '+number+' 题的位置。')
          }}>{at === undefined ? '记录当前时间' : '更新定位'}</button>
          <button type="button" disabled={at === undefined || !Number.isFinite(at)} onClick={() => {
            const el = audio.current
            if (!el || at === undefined || at < 0 || at >= el.duration) return
            loop(false)
            from(undefined)
            to(undefined)
            rewind(el, at)
            tell('已定位第 '+number+' 题。暂停时请点击播放。')
          }}>定位这道题</button>
          {at !== undefined && <button type="button" onClick={() => {
            const next = {...cues.points}
            delete next[number]
            cues.save(next)
            tell('')
          }}>移除定位</button>}
          <small>{cues.temporary ? '手动标记，仅本次本机录音有效。' : '手动标记，随本卷暂存，切换音源独立记录。'}</small>
        </div>
      )}
      <small role="status">{message || (active ? '已设区间，播放时循环。' : '在播放进度条上选择两个位置。')}</small>
    </div>
  )
}

export function LocalTrack({ file, numbers }: { file: string; numbers?: number[] }) {
  const audio = useRef<HTMLAudioElement>(null)
  const [points, save] = useState<Record<number,number>>({})
  return <><audio ref={audio} className="w-full" controls src={file} />
    <Loop audio={audio} cues={numbers ? { numbers, points, save, temporary:true } : undefined} /></>
}
