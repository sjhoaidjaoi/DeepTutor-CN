'use client'

import { useState, type Dispatch, type SetStateAction } from 'react'
import { link, REMINDERS, timeAt, type Contest, type Preferences } from './model'
import styles from './contests.module.css'

export type Save = Dispatch<SetStateAction<Preferences>>
const split = (text: string) =>
  [
    ...new Set(
      text
        .split(/[、,，;；\n]+/)
        .map(v => v.trim())
        .filter(Boolean)
    ),
  ].slice(0, 16)
const toggle = <T,>(items: T[], item: T) =>
  items.includes(item) ? items.filter(x => x !== item) : [...items, item]

export function Settings({
  value,
  set,
  close,
}: {
  value: Preferences
  set: Save
  close: () => void
}) {
  const [profile, change] = useState(() => ({
    major: value.major,
    school: value.school,
    grade: value.grade,
    degree: value.degree,
    interests: value.interests.join('、'),
    reminders: value.reminders,
  }))
  const [message, show] = useState('')
  const [busy, wait] = useState(false)
  async function permission() {
    if (value.browser) {
      set(prev => ({ ...prev, browser: false }))
      show('浏览器提醒已关闭，站内消息保留。')
      return
    }
    if (!('Notification' in window)) {
      show('此浏览器不支持系统通知，可查看站内消息。')
      return
    }
    wait(true)
    try {
      if ((await Notification.requestPermission()) === 'granted') {
        set(prev => ({ ...prev, browser: true }))
        show('提醒已开启。请保持学生中心打开。')
      } else show('未获得通知权限。可以在浏览器站点设置中开启。')
    } catch {
      show('通知权限申请失败，可查看站内消息。')
    } finally {
      wait(false)
    }
  }
  return (
    <section className="sv-card space-y-4">
      <form
        className="space-y-3"
        onSubmit={e => {
          e.preventDefault()
          set(prev => ({
            ...prev,
            ...profile,
            major: profile.major.trim(),
            school: profile.school.trim(),
            interests: split(profile.interests),
          }))
          close()
        }}
      >
        <h3>竞赛偏好</h3>
        <p className="sv-muted">
          均为选填。专业与兴趣用于推荐，学校、年级和学历仅供自查报名条件。不会自动发送给 AI
          或公开到组队区。
        </p>
        <div className={styles.grid}>
          {(
            [
              ['major', '专业', '计算机科学与技术'],
              ['school', '学校', '学校名称'],
              ['grade', '年级', '大二'],
              ['degree', '学历', '本科'],
            ] as const
          ).map(([id, label, example]) => (
            <label key={id}>
              {label}
              <input
                value={profile[id]}
                maxLength={60}
                placeholder={example}
                onChange={e => change({ ...profile, [id]: e.target.value })}
              />
            </label>
          ))}
        </div>
        <label className="block">
          感兴趣的方向
          <input
            className="mt-1 w-full"
            maxLength={160}
            value={profile.interests}
            onChange={e => change({ ...profile, interests: e.target.value })}
            placeholder="多个方向用顿号分开，例如 数学建模、人工智能"
          />
        </label>
        <div className="sv-row">
          {['程序设计', '数学建模', '人工智能', '英语', '电子设计', '创新创业'].map(tag => (
            <button
              key={tag}
              type="button"
              aria-pressed={split(profile.interests).includes(tag)}
              onClick={() =>
                change({ ...profile, interests: toggle(split(profile.interests), tag).join('、') })
              }
            >
              {tag}
            </button>
          ))}
        </div>
        <fieldset>
          <legend className="mb-1 font-medium">站内提醒</legend>
          <p className="sv-muted mb-2">
            接收推荐、收藏和自己添加的竞赛动态。重新打开时补查近期变化。学校与主办方的报名要求以当届公告为准。
          </p>
          <div className="flex flex-wrap gap-x-5 gap-y-3">
            {REMINDERS.map(([id, name]) => (
              <label className="flex items-center gap-2" key={id}>
                <input
                  type="checkbox"
                  checked={profile.reminders.includes(id)}
                  onChange={() => change({ ...profile, reminders: toggle(profile.reminders, id) })}
                />
                {name}
              </label>
            ))}
          </div>
        </fieldset>
        <div className="sv-row">
          <button className="sv-primary" type="submit">
            保存偏好
          </button>
          <button type="button" onClick={close}>
            取消
          </button>
        </div>
      </form>
      <div className="space-y-2 border-t border-border pt-3">
        <h3>浏览器提醒</h3>
        <p className="sv-muted">
          仅当此设备允许通知且学生中心打开时生效。关闭页面后请使用日历文件。此开关立即生效。
        </p>
        <button disabled={busy} type="button" onClick={permission}>
          {value.browser ? '关闭浏览器通知' : '开启浏览器通知'}
        </button>
        <span role="status" className="sv-muted ml-2">
          {message}
        </span>
      </div>
    </section>
  )
}

export function Personal({
  current,
  save,
  close,
}: {
  current?: Contest
  save: (c: Contest) => void
  close: () => void
}) {
  const [error, warn] = useState('')
  return (
    <form
      className="sv-card space-y-3"
      onSubmit={e => {
        e.preventDefault()
        const form = new FormData(e.currentTarget)
        const read = (name: string) => String(form.get(name) ?? '').trim()
        const title = read('title'),
          url = read('url'),
          open = read('open'),
          deadline = read('deadline'),
          date = read('date')
        if (!title) return warn('请填写竞赛名称。')
        if (url && !link(url)) return warn('请填写 HTTPS 公告地址。')
        if (timeAt(deadline) === null) return warn('请填写有效的报名截止日期。')
        if (open && open > deadline) return warn('开放报名日期不能晚于截止日期。')
        if (date && date < deadline) return warn('比赛日期不能早于报名截止日期。')
        save({
          id: current?.id || 'private-' + crypto.randomUUID(),
          personal: true,
          title,
          url,
          open,
          deadline,
          date,
          tags: split(read('tags')),
          majors: [],
          summary: read('summary'),
          organizer: read('organizer'),
          location: read('location'),
        })
      }}
    >
      <h3>{current ? '编辑个人竞赛' : '添加个人竞赛'}</h3>
      <p className="sv-muted">
        仅在自己的工作区保存，按填写的日期提醒。手动录入的公告不会自动更新。
      </p>
      <div className={styles.grid}>
        <label>
          竞赛名称
          <input required name="title" maxLength={100} defaultValue={current?.title} />
        </label>
        <label>
          公告链接（选填）
          <input
            type="url"
            name="url"
            placeholder="https://"
            maxLength={1000}
            defaultValue={current?.url}
          />
        </label>
        <label>
          开放报名（选填）
          <input type="date" name="open" defaultValue={current?.open} />
        </label>
        <label>
          报名截止日期
          <input required type="date" name="deadline" defaultValue={current?.deadline} />
        </label>
        <label>
          比赛日期（选填）
          <input type="date" name="date" defaultValue={current?.date} />
        </label>
        <label>
          主办方（选填）
          <input name="organizer" maxLength={80} defaultValue={current?.organizer} />
        </label>
        <label>
          地点或线上方式（选填）
          <input name="location" maxLength={100} defaultValue={current?.location} />
        </label>
        <label>
          方向（选填）
          <input
            name="tags"
            maxLength={120}
            defaultValue={current?.tags.join('、')}
            placeholder="算法、工程"
          />
        </label>
      </div>
      <label className="block">
        备赛笔记（选填）
        <textarea
          name="summary"
          defaultValue={current?.summary}
          className="mt-1 w-full"
          rows={3}
          maxLength={2000}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="sv-row">
        <button className="sv-primary" type="submit">
          保存竞赛
        </button>
        <button type="button" onClick={close}>
          取消
        </button>
      </div>
    </form>
  )
}
