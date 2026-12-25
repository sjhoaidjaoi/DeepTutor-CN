import schools from './schools.json'
import { useState, useEffect, useRef } from 'react'
import { bells, readTable, recognize, tableText } from './schoolTable'
import { agendaTime, type EventRow } from './agenda'
import { download, useStudentRequest } from './shared'

export default function SchoolImport({
  save,
  week,
}: {
  save: (rows: EventRow[]) => void
  week: string
}) {
  const [text, setText] = useState('')
  const [grid, setGrid] = useState<string[][]>()
  const [error, say] = useState('')
  const [result, show] = useState<ReturnType<typeof recognize>>()
  const [loading, setLoading] = useState(false)
  function reset() {
    say('')
    show(undefined)
  }
  const form = useRef<HTMLFormElement>(null)
  const [online, mode] = useState(true)
  const [index, choose] = useState(0)
  const school = schools[index]
  const request = useStudentRequest()
  const [token, session] = useState('')
  const [opening, start] = useState(false)
  function preview(rows?: string[][]) {
    if (!form.current) return
    reset()
    const data = new FormData(form.current)
    try {
      show(
        recognize(
          rows || tableText(text),
          String(data.get('first')),
          String(data.get('times')),
          Number(data.get('duration')),
          String(data.get('weeks'))
        )
      )
    } catch (err) {
      say((err as Error).message)
    }
  }
  const latest = useRef(preview)
  latest.current = preview
  useEffect(() => {
    if (!token) return
    let live = true
    let timer: ReturnType<typeof setTimeout>
    async function check() {
      try {
        const res = await request<{ finished: boolean; rows?: string[][] }>('/campus', { token })
        if (!live) return
        if (!res.finished) {
          timer = setTimeout(check, 1500)
          return
        }
        session('')
        if (!res.rows) {
          say('未读取到课表，请检查校园网、浏览器及登录状态，或使用文件导入。')
          return
        }
        setGrid(res.rows)
        latest.current(res.rows)
      } catch {
        if (live) {
          session('')
          say('连接已中断，请重新打开教务系统。')
        }
      }
    }
    timer = setTimeout(check, 1500)
    return () => {
      live = false
      clearTimeout(timer)
      void request('/campus', { token, cancel: true }).catch(() => {})
    }
  }, [request, token])
  async function login() {
    const first = String(new FormData(form.current!).get('first'))
    if (new Date(first + 'T00:00').getDay() !== 1) {
      say('请先选择开学第一周的周一，便于将周次换算成日期。')
      return
    }
    reset()
    setGrid(undefined)
    start(true)
    try {
      const data = await request<{ token: string }>('/campus', { domain: school.domain })
      if (form.current) session(data.token)
      else void request('/campus', { token: data.token, cancel: true }).catch(() => {})
    } catch (err) {
      say(
        String(err).includes('409')
          ? '已有教务窗口，请先关闭或稍后重试。'
          : '请在本机 127.0.0.1:19066 打开平台，并安装 Chrome 或 Edge。'
      )
    } finally {
      start(false)
    }
  }
  return (
    <form
      ref={form}
      className="school-import"
      onChange={reset}
      onSubmit={e => {
        e.preventDefault()
        preview(grid)
      }}
    >
      <div className="sv-row">
        {['学校登录', '文件或粘贴'].map((v, i) => (
          <button
            key={v}
            type="button"
            disabled={!!token || opening || loading}
            aria-pressed={online === (i === 0)}
            onClick={() => {
              mode(i === 0)
              setGrid(undefined)
              setText('')
              reset()
            }}
          >
            {v}
          </button>
        ))}
      </div>
      {online ? (
        <>
          <div className="sv-row">
            <label>
              河北高校
              <select
                aria-label="选择学校"
                value={index}
                disabled={!!token || opening}
                onChange={e => {
                  choose(+e.target.value)
                  setGrid(undefined)
                }}
              >
                {schools.map((s, i) => (
                  <option key={s.name} value={i}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
            <a href={school.source} target="_blank" rel="noreferrer">
              学校入口说明 ↗
            </a>
          </div>
          <p>{school.tip} 请选择本学期的整学期课表。窗口会在识别后自动关闭。</p>
          <small>
            仅在 {new URL(school.url).hostname}{' '}
            或学校统一认证页面登录。平台不接收密码和验证码，仅读取课表。首次使用请核对学期和作息。
          </small>
        </>
      ) : (
        <>
          <p>
            在学校教务系统打开个人课表，复制含星期、节次的完整表格，或选择导出文件。文件在本机解析。
          </p>
          <div className="sv-row">
            <input
              aria-label="导入课表"
              type="file"
              accept=".xlsx,.csv,.tsv,.html,.htm,.txt"
              disabled={loading}
              onChange={async e => {
                const f = e.target.files?.[0]
                setGrid(undefined)
                if (!f) return
                setLoading(true)
                setText('')
                try {
                  setGrid(await readTable(f))
                } catch (err) {
                  say((err as Error).message)
                } finally {
                  setLoading(false)
                }
              }}
            />
            <button
              type="button"
              onClick={() =>
                download(
                  '课表.csv',
                  new Blob([
                    '\uFEFF课程名,首次日期,开始时间,时长分钟,连续周数,地点\n大学英语,' +
                      week +
                      ',09:00,90,16,教学楼 203',
                  ])
                )
              }
            >
              下载课表模板
            </button>
          </div>
          <textarea
            aria-label="粘贴教务课表"
            disabled={loading}
            placeholder="粘贴周课表，或含课程名称、星期、节次、周次、教室的明细表"
            value={text}
            onChange={e => {
              setGrid(undefined)
              setText(e.target.value)
              const input = e.target.form?.querySelector<HTMLInputElement>('input[type=file]')
              if (input) input.value = ''
            }}
            onPaste={e => {
              const html = e.clipboardData.getData('text/html')
              if (!/<table[\s>]/i.test(html)) return
              e.preventDefault()
              reset()
              setGrid(undefined)
              setText('')
              const input =
                e.currentTarget.form?.querySelector<HTMLInputElement>('input[type=file]')
              if (input) input.value = ''
              try {
                setGrid(tableText(html))
              } catch (err) {
                say((err as Error).message)
              }
            }}
          />
        </>
      )}
      {grid && (
        <small>
          已读取 {grid.length} 行 ·{' '}
          {grid
            .find(line => line.some(Boolean))
            ?.join('  ')
            .slice(0, 90)}
        </small>
      )}
      <div className="sv-row">
        <label>
          第一周周一
          <input type="date" name="first" />
        </label>
        <label>
          缺省周次
          <input name="weeks" defaultValue="1-16" />
        </label>
        <label>
          每节分钟
          <input type="number" name="duration" defaultValue="45" />
        </label>
      </div>
      <label>
        各节开始时间（按学校作息修改，使用空格分隔）
        <input style={{ width: '100%' }} name="times" defaultValue={bells} />
      </label>
      <div className="sv-row">
        {online && (
          <button
            type="button"
            className="sv-primary"
            disabled={opening}
            onClick={() => (token ? session('') : void login())}
          >
            {opening ? '正在打开…' : token ? '取消登录' : '登录学校并识别课表'}
          </button>
        )}
        {token && <span role="status">等待教务窗口显示课表 · 5 分钟内有效</span>}
        {(!online || grid) && (
          <button className="sv-primary" disabled={loading}>
            {loading ? '读取中…' : '识别并预览'}
          </button>
        )}
        {!online && <small>使用带日期的 CSV 模板可跳过学期设置</small>}
      </div>
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <div style={{ maxHeight: 270, overflow: 'auto' }}>
            {result.warnings.map((w, i) => (
              <p key={i} role="alert">
                {w}
              </p>
            ))}
            {result.rows.map(row => (
              <div key={row.id} className="sv-item">
                <strong>{row.name}</strong> {agendaTime(row.at)} · {row.minutes} 分钟 · 连续{' '}
                {row.weeks} 周　{row.place}
              </div>
            ))}
          </div>
          {!!result.rows.length && (
            <button type="button" className="sv-primary" onClick={() => save(result.rows)}>
              确认导入 {result.rows.length} 项
            </button>
          )}
        </>
      )}
    </form>
  )
}
