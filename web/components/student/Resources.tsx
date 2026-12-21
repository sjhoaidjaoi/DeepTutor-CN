'use client'
import { useContext, useState } from 'react'
import { download, useSection } from './shared'
import { CurrentCourse } from '@/components/learning/practice/materialActions'
import { HomeSurface } from '@/components/learning/practice/toolNavigation'
import { MaterialTabs } from '@/components/learning/practice/MaterialTabs'
import { CourseShelf, AddSaved } from './CourseShelf'
import './materials.css'

type Resource = {
  id: string
  name: string
  course: string
  link: string
  bytes?: string
  filename?: string
}
export type ResourceData = { list: Resource[]; completed: string[] }
function safe(value: string) {
  try {
    return new URL(value).protocol === 'https:'
  } catch {
    return false
  }
}
export default function Resources() {
  const inline = useContext(HomeSurface)
  return inline ? (
    <>
      <MaterialTabs active="resources" />
      <CourseShelf />
    </>
  ) : (
    <SavedResources />
  )
}

export function SavedResources() {
  const course = useContext(CurrentCourse)
  const inline = useContext(HomeSurface)
  const [state, set] = useSection<ResourceData>('resources', {
    list: [] as Resource[],
    completed: [] as string[],
  })
  const [q, filter] = useState(''),
    [msg, say] = useState('')
  return (
    <div className="sv-stack saved-materials">
      <MaterialTabs active="saved" />
      <section className="sv-card">
        <h2>我的收藏</h2>
        <p className="sv-muted">
          按课程保存 HTTPS 链接或小文件，单个文件最大 3 MB，最多 150
          项。需要问答时，将支持的文档加入课程教材。
        </p>
        <form
          className="sv-row"
          onSubmit={async e => {
            e.preventDefault()
            const el = e.currentTarget,
              data = new FormData(el),
              file = data.get('file') as File
            const link = String(data.get('link')).trim(),
              course = String(data.get('course')).trim(),
              name = String(data.get('name')).trim() || file.name
            if (!course || !name || (!safe(link) && !file.size) || !!(file.size && link))
              return say('请填写课程和名称，链接和文件二选一')
            if (file.size > 3000000 || state.list.length >= 150)
              return say('单个文件最大 3 MB，最多 150 项')
            const bytes = file.size
              ? await new Promise<string>(resolve => {
                  const reader = new FileReader()
                  reader.onload = () => resolve(String(reader.result).split(',')[1])
                  reader.onerror = () => resolve('')
                  reader.readAsDataURL(file)
                })
              : ''
            if (
              (file.size && !bytes) ||
              bytes.length + JSON.stringify(state.list).length > 10800000
            )
              return say('文件读取失败或资源空间不足，请转存知识库')
            set({
              ...state,
              list: [
                {
                  id: crypto.randomUUID(),
                  name,
                  course,
                  link,
                  bytes,
                  ...(file.size ? { filename: file.name } : {}),
                },
                ...state.list,
              ],
            })
            el.reset()
            say('已收藏到当前工作区')
          }}
        >
          <label>
            课程
            <input name="course" required maxLength={60} />
          </label>
          <label>
            资料名称
            <input name="name" maxLength={100} />
          </label>
          <label>
            资源链接
            <input name="link" type="url" placeholder="https://" maxLength={500} />
          </label>
          <label>
            或选择文件
            <input name="file" type="file" accept=".pdf,.docx,.pptx,.md,.txt,.xlsx,.png,.jpg" />
          </label>
          <button className="sv-primary">保存资源</button>
        </form>
        <p role="status">{msg}</p>
        <input placeholder="按课程或名称检索" value={q} onChange={e => filter(e.target.value)} />
        {state.list
          .filter(x => (x.course + x.name).includes(q))
          .map(x => (
            <div className="sv-item" key={x.id}>
              <span>{x.course}</span>
              {x.bytes ? (
                <button
                  onClick={() =>
                    download(
                      x.filename || x.name,
                      new Blob([Uint8Array.from(atob(x.bytes!), s => s.charCodeAt(0))], {
                        type: 'application/octet-stream',
                      })
                    )
                  }
                >
                  下载 {x.name}
                </button>
              ) : (
                safe(x.link) && (
                  <a href={x.link} target="_blank" rel="noreferrer">
                    {x.name}
                  </a>
                )
              )}
              {inline && x.bytes && course && (
                <AddSaved data={x.bytes} name={x.filename || x.name} />
              )}
              <button
                onClick={() => {
                  if (confirm('移除这份资料？'))
                    set({ ...state, list: state.list.filter(r => r.id !== x.id) })
                }}
              >
                移除
              </button>
            </div>
          ))}
      </section>
    </div>
  )
}
