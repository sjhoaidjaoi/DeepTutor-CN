import { useRef, useState } from 'react'
import {
  Bookmark,
  CheckCheck,
  Flag,
  MessageCircle,
  PenLine,
  Send,
  ThumbsUp,
  Trash2,
  UserPlus,
  ShieldBan,
} from 'lucide-react'
import { link, types, when, isKind, type Entry, type Feed, type Submit, type Member } from './model'
export type Actions = { data: Feed; submit: Submit; busy: boolean }
export function Author({ user }: { user: Member }) {
  return (
    <a className="co-author" href={link('profile', user.id)}>
      <span className="co-avatar" aria-hidden>
        {Array.from(user.nickname)[0]}
      </span>
      <b>{user.nickname}</b>
    </a>
  )
}
export function Profile({ data, submit, busy }: Actions) {
  const person = data.profile!
  const self = person.id === data.me.id
  return (
    <section className="co-profile">
      <div className="co-line">
        <Author user={person} />
        <div className="co-actions">
          {self ? (
            <a className="co-soft" href={link('settings')}>
              <PenLine />
              编辑主页
            </a>
          ) : (
            <>
              <button
                className="co-primary"
                disabled={busy}
                onClick={() =>
                  submit({ op: 'follow', target: person.id, enabled: !person.following })
                }
              >
                <UserPlus />
                {person.following ? '取消关注' : '关注'}
              </button>
              <button
                disabled={busy}
                onClick={() => {
                  if (confirm('屏蔽后双方将看不到彼此的内容，并解除相互关注。继续吗？'))
                    void submit({ op: 'block', target: person.id, enabled: true }, () => {
                      location.hash = link()
                    })
                }}
              >
                <ShieldBan />
                屏蔽
              </button>
            </>
          )}
        </div>
      </div>
      {person.bio && <p className="co-text">{person.bio}</p>}
      {(person.major || person.interests) && (
        <p>{[person.major, person.interests].filter(Boolean).join(' · ')}</p>
      )}
      <div className="co-stats">
        <a href={link('profile', person.id)}>发布 {data.stats?.posts}</a>
        <a href={link('answers', person.id)}>回答 {data.stats?.answers}</a>
        {data.stats && <span>关注者 {data.stats.followers}</span>}
      </div>
    </section>
  )
}

function ActionsRow({
  item,
  full,
  reply,
  data,
  busy,
  submit,
}: Actions & { item: Entry; full: boolean; reply?: (entry: Entry) => void }) {
  const own = item.author.id === data.me.id
  const top = isKind(item.kind)
  const post = data.post
  const picked = post?.accepted === item.id
  const [report, setReport] = useState(false)
  const [reason, setReason] = useState('')
  const change = (op: string, enabled: boolean) => submit({ op, enabled, target: item.id })
  return (
    <>
      <div className="co-actions">
        {own ? (
          <span>
            <ThumbsUp />
            {item.votes} 有帮助
          </span>
        ) : (
          <button
            disabled={busy}
            aria-pressed={item.helpful}
            onClick={() => change('helpful', !item.helpful)}
          >
            <ThumbsUp />
            有帮助{item.votes ? ' ' + item.votes : ''}
          </button>
        )}
        {top ? (
          <>
            <a
              href={
                full
                  ? '#community?view=thread&target=' + item.id + '&reply=1'
                  : link('thread', item.id)
              }
              onClick={e => {
                if (full) {
                  e.preventDefault()
                  reply?.(item)
                }
              }}
            >
              <MessageCircle />
              {item.replies} {item.kind === 'question' ? '讨论' : '评论'}
            </a>
            <button
              aria-pressed={item.saved}
              disabled={busy}
              onClick={() => change('save', !item.saved)}
            >
              <Bookmark />
              {item.saved ? '已收藏' : '收藏'}
            </button>
          </>
        ) : (
          <button onClick={() => reply?.(item)}>
            <MessageCircle />
            回复
          </button>
        )}
        {item.kind === 'answer' && post?.author.id === data.me.id && (
          <button
            className="co-soft"
            disabled={busy}
            onClick={() =>
              submit({
                op: 'accept',
                target: post.id,
                parent: item.id,
                revision: post.revision,
                enabled: !picked,
              })
            }
          >
            <CheckCheck />
            {picked ? '取消采纳' : '采纳回答'}
          </button>
        )}
        {full &&
          (own ? (
            <>
              {top && (
                <a href={link('edit', item.id)}>
                  <PenLine />
                  编辑
                </a>
              )}
              <button
                disabled={busy}
                onClick={() => {
                  if (
                    confirm(
                      top
                        ? '撤回后将一并移除全部回复，私人原稿不受影响。确定撤回？'
                        : '确定撤回这条回复？'
                    )
                  )
                    void submit({ op: 'remove', target: item.id, revision: item.revision }, () => {
                      if (top) location.hash = link()
                    })
                }}
              >
                <Trash2 />
                撤回
              </button>
            </>
          ) : (
            <button aria-expanded={report} onClick={() => setReport(!report)}>
              <Flag />
              举报
            </button>
          ))}
      </div>
      {report && (
        <form
          className="co-report"
          onSubmit={e => {
            e.preventDefault()
            void submit({ op: 'report', target: item.id, body: reason }, () => {
              setReport(false)
              setReason('')
            })
          }}
        >
          <input
            aria-label="举报原因"
            placeholder="说明原因，仅管理员可见"
            value={reason}
            onChange={e => setReason(e.target.value)}
            maxLength={300}
          />
          <button disabled={busy || !reason.trim()}>提交举报</button>
        </form>
      )}
    </>
  )
}

export function Post({
  item,
  full = false,
  reply,
  ...actions
}: Actions & { item: Entry; full?: boolean; reply?: (item: Entry) => void }) {
  const picked = actions.data.post?.accepted === item.id
  const top = isKind(item.kind)
  return (
    <article className="co-post" data-picked={picked || undefined}>
      <div className="co-meta">
        <Author user={item.author} />
        <time>{when(item.created)}</time>
        {isKind(item.kind) && (
          <span className="co-label" data-kind={item.kind}>
            {types[item.kind]}
          </span>
        )}
        {item.kind === 'answer' && !picked && <span>回答</span>}
        {(picked || item.accepted) && (
          <strong>
            <CheckCheck />
            已采纳
          </strong>
        )}
      </div>
      {top && <h3>{full ? item.title : <a href={link('thread', item.id)}>{item.title}</a>}</h3>}
      {full ? (
        <div className="co-text">
          {item.parent && <b>回复 {item.reply_to || '不可见的成员'} · </b>}
          {item.body}
        </div>
      ) : (
        <a className="co-excerpt" href={link('thread', item.id)}>
          {item.body}
        </a>
      )}
      {(item.course || item.tags) && (
        <div className="co-tags">
          {item.course && <a href={link('all', '', '', item.course)}>{item.course}</a>}
          {item.tags
            .split(/[ ,，、#]+/)
            .filter(Boolean)
            .map((t, i) => (
              <a key={i} href={link('all', '', '', t)}>
                #{t}
              </a>
            ))}
        </div>
      )}
      <ActionsRow item={item} full={full} reply={reply} {...actions} />
    </article>
  )
}

export function Thread(actions: Actions) {
  const { data, submit, busy } = actions
  const post = data.post!
  const [text, input] = useState('')
  const [parent, replyTo] = useState<Entry>()
  const [nonce, renew] = useState(() => crypto.randomUUID())
  const field = useRef<HTMLTextAreaElement>(null)
  function reply(item: Entry) {
    replyTo(item.id === post.id ? undefined : item)
    field.current?.focus()
    field.current?.scrollIntoView({ block: 'center' })
  }
  const action = parent
    ? '回复'
    : post.kind === 'question' && data.me.id !== post.author.id
      ? '回答'
      : '评论'
  return (
    <>
      <Post item={post} full reply={reply} {...actions} />
      <form
        className="co-answer"
        onSubmit={e => {
          e.preventDefault()
          if (text.trim())
            void submit(
              { op: 'reply', target: post.id, parent: parent?.id ?? '', body: text, nonce },
              () => {
                input('')
                replyTo(undefined)
                renew(crypto.randomUUID())
              }
            )
        }}
      >
        {parent && (
          <div className="co-line">
            回复 {parent.author.nickname}
            <button type="button" onClick={() => replyTo(undefined)}>
              取消回复
            </button>
          </div>
        )}
        <textarea
          ref={field}
          aria-label="回复内容"
          value={text}
          onChange={e => input(e.target.value)}
          rows={3}
          placeholder={action === '回答' ? '写下你的思路和关键步骤…' : '写下你的想法…'}
          maxLength={3000}
        />
        <footer>
          <small>本机社区登录成员可见</small>
          <button className="co-primary" disabled={!text.trim() || busy}>
            <Send />
            发布{action}
          </button>
        </footer>
      </form>
      <h3 className="co-section">全部讨论 · {post.replies}</h3>
      {data.posts.map(item => (
        <Post item={item} key={item.id} full reply={reply} {...actions} />
      ))}
    </>
  )
}
