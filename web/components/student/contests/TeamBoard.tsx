'use client'

import { useEffect, useRef, useState } from 'react'
import { Users } from 'lucide-react'
import { useStudentRequest } from '../shared'
import type { Contest } from './model'

type Post = {
  id: string
  contest: string
  title: string
  contact: string
  mine: boolean
  created: string
}

export function TeamBoard({ contest }: { contest?: Contest }) {
  const request = useStudentRequest()
  const [posts, setPosts] = useState<Post[]>([])
  const [hint, setHint] = useState('')
  const [loading, setLoading] = useState(false)
  const [writing, setWriting] = useState(false)
  const [removing, remove] = useState('')
  const version = useRef(0)
  useEffect(
    () => () => {
      version.current++
    },
    []
  )
  async function update(body?: {
    contest: string
    title: string
    contact: string
    id?: string
    consent?: boolean
  }) {
    const id = ++version.current
    setLoading(true)
    setHint('')
    try {
      const data = await request<Post[]>('/teams', body)
      if (id !== version.current) return
      const relevant = data.filter(p => (contest ? p.contest === contest.id : p.mine))
      setPosts(relevant)
      if (body) {
        setWriting(false)
        remove('')
        setHint(body.id ? '已撤下招募' : '已发布。可随时撤下。')
      } else if (relevant.length === 0)
        setHint(contest ? '还没有招募，可先写下你需要的分工。' : '当前没有我发布的招募。')
    } catch (error) {
      if (id === version.current)
        setHint(
          String(error).includes('429')
            ? '招募已达 15 条上限，请先撤下旧招募。'
            : '暂时无法更新组队信息，请刷新后再试。'
        )
    } finally {
      if (id === version.current) setLoading(false)
    }
  }
  return (
    <details
      className="border-t border-border pt-3"
      onToggle={e => {
        if (e.currentTarget.open) void update()
      }}
    >
      <summary className="cursor-pointer font-medium">
        <Users size={16} className="mr-2 inline" />
        {contest ? '寻找队友' : '管理我的招募'}
      </summary>
      <div className="mt-3 space-y-3">
        <p className="sv-muted">
          招募和联系代号对本服务同一工作区内能查看组队信息的用户公开，展示 60
          天。请勿填写真名、手机号或证件信息。
        </p>
        <div className="sv-row">
          <button type="button" disabled={loading} onClick={() => void update()}>
            刷新招募
          </button>
          {contest && (
            <button type="button" disabled={loading} onClick={() => setWriting(!writing)}>
              {writing ? '取消发布' : '发起组队'}
            </button>
          )}
        </div>
        {contest && writing && (
          <form
            className="space-y-3"
            onSubmit={e => {
              e.preventDefault()
              if (loading) return
              const form = new FormData(e.currentTarget)
              if (!form.has('consent')) {
                setHint('请先确认公开范围。')
                return
              }
              const title = String(form.get('title')).trim(),
                contact = String(form.get('contact')).trim()
              if (!title || !contact) {
                setHint('请填写招募内容和联系代号。')
                return
              }
              void update({ contest: contest.id, title, contact, consent: true })
            }}
          >
            <label className="block">
              招募内容
              <input
                className="mt-1 w-full"
                required
                maxLength={80}
                name="title"
                placeholder="例如：寻找擅长数据分析的队友，线上协作"
              />
            </label>
            <label className="block">
              公开联系代号
              <input
                className="mt-1 w-full"
                required
                name="contact"
                placeholder="使用校内论坛昵称等非敏感代号"
                maxLength={60}
              />
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" name="consent" required />
              我同意公开以上内容
            </label>
            <button type="submit" className="sv-primary" disabled={loading}>
              确认公开发布
            </button>
          </form>
        )}
        <p role="status" className="sv-muted">
          {loading ? '正在同步组队信息…' : hint}
        </p>
        {posts.map(post => (
          <div
            key={post.id}
            className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-muted p-3"
          >
            <div>
              <strong>{post.title}</strong>
              <p className="sv-muted">
                联系代号 · {post.contact}　{post.created.slice(0, 10)}
              </p>
            </div>
            {post.mine &&
              (removing === post.id ? (
                <div className="sv-row">
                  <button type="button" onClick={() => remove('')}>
                    取消
                  </button>
                  <button
                    disabled={loading}
                    type="button"
                    onClick={() =>
                      void update({
                        id: post.id,
                        contest: post.contest,
                        title: post.title,
                        contact: post.contact,
                      })
                    }
                  >
                    确认撤下
                  </button>
                </div>
              ) : (
                <button type="button" onClick={() => remove(post.id)}>
                  撤下招募
                </button>
              ))}
          </div>
        ))}
      </div>
    </details>
  )
}
