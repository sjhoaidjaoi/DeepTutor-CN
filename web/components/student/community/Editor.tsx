import { useState } from 'react'
import { ArrowLeft, BookOpen, Eye, LockKeyhole, Send } from 'lucide-react'
import { useSection } from '../shared'
import { INITIAL, nameOf, type Library } from '../notes/model'
import {
  isKind,
  link,
  noteText,
  types,
  type Submit,
  type Member,
  type Entry,
  type Kind,
} from './model'

export function Editor({
  entry,
  initial,
  submit,
  busy,
}: {
  entry?: Entry
  initial: string
  submit: Submit
  busy: boolean
}) {
  const [library] = useSection<Library>('notes', INITIAL)
  const pages = library.pages.filter(p => !p.trash)
  const kind = entry?.kind ?? initial
  const [type, choose] = useState<Kind>(isKind(kind) ? kind : 'experience')
  const [source, select] = useState(
    type === 'note' && !entry ? (pages.find(p => p.id === library.current)?.id ?? '') : ''
  )
  const [draft, set] = useState(() =>
    entry ? { title: entry.title, body: entry.body } : noteText(pages.find(p => p.id === source))
  )
  const [course, setCourse] = useState(entry?.course ?? '')
  const [tags, setTags] = useState(entry?.tags ?? '')
  const [preview, show] = useState(false)
  const [nonce] = useState(() => crypto.randomUUID())
  const tooLong = draft.body.length > 24000 || draft.title.length > 90
  const ready = draft.title.trim() && draft.body.trim() && !tooLong
  const [consent, agree] = useState(false)
  function publish() {
    if (!consent || !preview || !ready) return
    void submit(
      {
        op: entry ? 'edit' : 'publish',
        target: entry?.id ?? '',
        revision: entry?.revision ?? 0,
        kind: type,
        ...draft,
        course,
        tags,
        confirm: true,
        nonce,
      },
      id => {
        location.hash = link('thread', id)
      }
    )
  }
  const back = () => {
    agree(false)
    show(false)
  }
  return (
    <section className="co-editor">
      <h2>
        {preview
          ? '发布预览'
          : entry
            ? '编辑内容'
            : type === 'question'
              ? '向同学提问'
              : type === 'note'
                ? '分享笔记'
                : '写学习心得'}
      </h2>
      {preview ? (
        <>
          <div className="co-preview">
            <small>
              {types[type]} · {course || '未指定课程'} {tags}
            </small>
            <h3>{draft.title}</h3>
            <div className="co-text">{draft.body}</div>
          </div>
          <p className="co-hint">只发布上方文字。请先去掉姓名、学号、联系方式和未获授权的内容。</p>
          <label className="co-check">
            <input type="checkbox" checked={consent} onChange={e => agree(e.target.checked)} />
            我有权分享这些内容，同意本机社区所有登录成员查看。
          </label>
          <footer>
            <button onClick={back} disabled={busy}>
              <ArrowLeft />
              继续编辑
            </button>
            <button className="co-primary" onClick={publish} disabled={!consent || busy}>
              <Send />
              {busy ? '提交中…' : entry ? '确认更新' : '确认发布'}
            </button>
          </footer>
        </>
      ) : (
        <>
          {!entry && (
            <div className="co-choices">
              {(Object.keys(types) as Kind[]).map(k => (
                <button key={k} aria-pressed={k === type} onClick={() => choose(k)}>
                  {types[k]}
                </button>
              ))}
            </div>
          )}
          {type === 'note' && !entry && (
            <>
              <label>
                从我的笔记选取文字
                <select
                  value={source}
                  onChange={e => {
                    const id = e.target.value
                    const prev = noteText(pages.find(p => p.id === source))
                    if (
                      (prev.body !== draft.body || prev.title !== draft.title) &&
                      !confirm('选取笔记会替换当前标题和正文，继续吗？')
                    )
                      return
                    select(id)
                    set(noteText(pages.find(p => p.id === id)))
                  }}
                >
                  <option value="">手动编写</option>
                  {pages.map(p => (
                    <option value={p.id} key={p.id}>
                      {nameOf(p)}
                    </option>
                  ))}
                </select>
              </label>
              <p className="co-hint">
                <BookOpen />
                仅复制本次文字，图片、笔记关联、版本和原稿保持私有。
              </p>
            </>
          )}
          <label>
            标题
            <input
              placeholder={type === 'question' ? '用一句话说明你的疑问' : '给同学一个清晰的标题'}
              maxLength={90}
              value={draft.title}
              onChange={e => set({ ...draft, title: e.target.value })}
            />
          </label>
          <label>
            正文
            <textarea
              aria-label="正文"
              rows={10}
              maxLength={24000}
              placeholder={
                type === 'question'
                  ? '写下题目、试过的方法和卡住的步骤…'
                  : '记录你的方法、例子和收获…'
              }
              value={draft.body}
              onChange={e => set({ ...draft, body: e.target.value })}
            />
          </label>
          {tooLong && <p role="alert">标题最多 90 字，正文最多 24000 字，请精简内容。</p>}
          <div className="co-pair">
            <label>
              课程
              <input
                placeholder="选填，如高等数学"
                value={course}
                maxLength={40}
                onChange={e => setCourse(e.target.value)}
              />
            </label>
            <label>
              标签
              <input
                placeholder="用空格分隔"
                maxLength={60}
                value={tags}
                onChange={e => setTags(e.target.value)}
              />
            </label>
          </div>
          <footer>
            <span>
              <LockKeyhole />
              确认发布前仅自己可见
            </span>
            <button
              className="co-primary"
              disabled={!ready}
              onClick={() => {
                show(true)
                document.querySelector('.sv-body[data-area=community]')?.scrollTo(0, 0)
              }}
            >
              <Eye />
              预览发布
            </button>
          </footer>
        </>
      )}
    </section>
  )
}

export function Settings({ me, submit, busy }: { me: Member; submit: Submit; busy: boolean }) {
  const [form, set] = useState(() => ({
    nickname: me.nickname,
    major: me.major,
    bio: me.bio,
    interests: me.interests,
    revision: me.revision,
  }))
  return (
    <form
      className="co-editor"
      onSubmit={e => {
        e.preventDefault()
        void submit({ op: 'profile', ...form }, () => {
          location.hash = link('profile')
        })
      }}
    >
      <h2>编辑个人主页</h2>
      <p>下列信息对社区成员可见。建议使用昵称，专业和简介均为选填。</p>
      {(
        [
          ['nickname', '社区昵称', 24],
          ['major', '专业', 40],
          ['interests', '擅长或感兴趣的方向', 70],
          ['bio', '个人简介', 180],
        ] as const
      ).map(([key, label, maxLength]) => {
        const Field = key === 'bio' ? 'textarea' : 'input'
        return (
          <label key={key}>
            {label}
            <Field
              maxLength={maxLength}
              required={key === 'nickname'}
              value={form[key]}
              onChange={e => set({ ...form, [key]: e.target.value })}
            />
          </label>
        )
      })}
      <footer>
        <a href={link('profile')}>取消</a>
        <button
          className="co-primary"
          disabled={busy || !form.nickname.trim() || form.nickname.includes('@')}
        >
          保存资料
        </button>
      </footer>
    </form>
  )
}
