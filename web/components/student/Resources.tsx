'use client'
import { useState } from 'react'
import { Assistant, word, convert, download, useSection } from './shared'

type Resource = { id: string; name: string; course: string; link: string; bytes?: string }
const templates = [
  [
    '实验报告',
    '实验目的与原理',
    '环境、材料与步骤',
    '数据记录与图表',
    '误差分析和结论',
    '参考文献',
  ],
  [
    '课程论文',
    '摘要与关键词',
    '研究问题与相关工作',
    '方法和数据来源',
    '结果及局限',
    '结论',
    '参考文献',
  ],
  ['期末复习提纲', '考试范围与时间', '章节要点', '易混概念对照', '典型错题', '复测结果'],
  ['项目答辩 PPT'],
]
const routes = [
  [
    '计算机科学',
    '编程基础与调试',
    '数据结构与算法',
    '计算机组成与操作系统',
    '网络与数据库',
    '团队开发与测试',
  ],
  [
    '数学建模',
    '微积分与线性代数',
    '概率与统计',
    '数据清洗与可视化',
    '优化建模',
    '敏感性分析与论文写作',
  ],
  [
    '大学英语',
    '高频词汇与发音',
    '听力精听与复述',
    '阅读定位与长难句',
    '翻译与写作',
    '计时套题与订正',
  ],
  [
    '经济管理',
    '微观与宏观经济学',
    '会计基础',
    '统计与计量经济学',
    '案例研究与数据分析',
    '商业方案汇报',
  ],
]
function safe(value: string) {
  try {
    return new URL(value).protocol === 'https:'
  } catch {
    return false
  }
}
export default function Resources() {
  const [state, set] = useSection('resources', {
    list: [] as Resource[],
    completed: [] as string[],
  })
  const [q, filter] = useState(''),
    [msg, say] = useState(''),
    [choice, route] = useState(0)
  async function template([title, ...sections]: string[]) {
    try {
      if (!sections.length) download(title + '.pptx', await (await convert('pptx', [])).blob())
      else
        await word(
          title,
          '# ' +
            title +
            '\n\n姓名 ______ 课程 ______ 日期 ______\n\n' +
            sections.map((s, i) => '## ' + (i + 1) + ' ' + s + '\n\n在此填写。').join('\n\n')
        )
      say('已生成模板，请按学校要求调整格式。')
    } catch {
      say('无法生成模板，请检查文档转换依赖。')
    }
  }
  return (
    <div className="sv-stack">
      <section className="sv-card">
        <h2>我的学习资源</h2>
        <p className="sv-muted">按课程保存 HTTPS 链接或小文件。更大的教材可以存入原有知识库。</p>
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
              list: [{ id: crypto.randomUUID(), name, course, link, bytes }, ...state.list],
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
                      x.name,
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
      <section className="sv-card">
        <h2>常用模板</h2>
        <div className="sv-row">
          {templates.map(t => (
            <button key={t[0]} onClick={() => template(t)}>
              {t[0]}
            </button>
          ))}
        </div>
        <div className="sv-row">
          {[
            ['课程学习', '/learning/practice'],
            ['学习空间', '/space'],
            ['中国大学 MOOC', 'https://www.icourse163.org/'],
            ['国家高等教育智慧教育平台', 'https://higher.smartedu.cn/'],
            ['四六级官网', 'https://cet.neea.edu.cn/'],
            ['研招网', 'https://yz.chsi.com.cn/'],
            ['arXiv', 'https://arxiv.org/'],
          ].map(([label, url]) => (
            <a key={label} href={url} target="_blank" rel="noreferrer">
              {label} ↗
            </a>
          ))}
        </div>
      </section>
      <section className="sv-card">
        <h2>学习路线</h2>
        <select aria-label="学习方向" value={choice} onChange={e => route(+e.target.value)}>
          {routes.map((r, i) => (
            <option key={r[0]} value={i}>
              {r[0]}
            </option>
          ))}
        </select>
        {routes[choice].slice(1).map((s, i) => (
          <label key={s} className="sv-row">
            <input
              type="checkbox"
              checked={state.completed.includes(s)}
              onChange={e =>
                set({
                  ...state,
                  completed: e.target.checked
                    ? [...state.completed, s]
                    : state.completed.filter(v => v !== s),
                })
              }
            />
            {i + 1}. {s}
          </label>
        ))}
        <Assistant task="resources" context={routes[choice].join(' → ')} />
      </section>
    </div>
  )
}
