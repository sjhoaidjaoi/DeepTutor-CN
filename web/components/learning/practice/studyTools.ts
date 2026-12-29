import {
  BookOpenText,
  CalendarClock,
  CalendarDays,
  ChartNoAxesCombined,
  Clapperboard,
  ClipboardList,
  FileOutput,
  FlaskConical,
  FolderOpen,
  GitFork,
  Layers,
  Library,
  LibraryBig,
  MessagesSquare,
  NotebookPen,
  NotebookTabs,
  PanelsTopLeft,
  PenLine,
  Presentation,
  Settings2,
  Shapes,
  Target,
  Trophy,
  Users,
  ListChecks,
  History,
  BookMarked,
  type LucideIcon,
} from 'lucide-react'
import { navVisibleUnderPolicy } from '@/components/sidebar/nav-entries'

export const homePath = '/learning/practice'
export const studentPath = '/learning/student'

function entry(label: string, icon: LucideIcon, aliases = '', detail = '') {
  return { label, icon, aliases, detail }
}

export const studentTools = {
  research: entry('科研工作台', FlaskConical, '论文 文献 研究'),
  community: entry('学习社区', Users, '社区 讨论'),
  exams: entry('四六级真题', ClipboardList, '大学英语 CET4 CET6 四级 六级'),
  contests: entry('竞赛发现', Trophy, '比赛'),
  notes: entry('笔记', NotebookPen, '课程笔记 记录'),
  cards: entry('记忆卡片', Layers, '闪卡 复习卡 flashcards'),
  schedule: entry('课表', CalendarDays, '课程表 上课时间'),
  resources: entry('我的资料', Library, '教材 文件'),
  planning: entry('学习规划', CalendarClock, '排程 复习计划 学习计划', '排程沙盘'),
  documents: entry('PDF 与文档', FileOutput, 'PDF 文档处理'),
  growth: entry('成绩与复盘', ChartNoAxesCombined, '成长档案 学分 成绩单'),
  tools: entry('学习工具', Shapes, '工具箱 网站 模板 单词 计算器', '工具箱'),
}
export const embeddedTools = {
  closebook: entry('课件精讲', GitFork, 'ForkLearn 精读'),
  classroom: entry('AI 互动课堂', Presentation, 'OpenMAIC AI课堂 互动课 随堂练习'),
  ...studentTools,
}
export const coursePanels = {
  training: entry('独立复测与复习', ListChecks, '复习规划 限时复习 限时训练 单题练习', '复习规划'),
  review: entry('题库与今日复习', BookMarked, '错题 题库 每日复习'),
  materials: entry('课程资料', Library, '关联讲义 课程教材'),
  progress: entry('学习进度', History, '课程进度'),
}
const standalone: [string, string, LucideIcon, string?][] = [
  ['/learning/reading', '沉浸阅读', BookOpenText, 'reading'],
  ['/learning/watching', '视频学习', Clapperboard, 'watching'],
  ['/learning/mastery', '掌握路径', Target, 'chat'],
  ['/learning/books', '书架', LibraryBig, 'books'],
  ['/co-writer', '协作写作', PenLine],
  ['/kanban', '任务看板', PanelsTopLeft],
  ['/calendar', '日历', CalendarDays],
  ['/partners', '伙伴', Users],
  ['/space', '资源总览', FolderOpen],
  ['/notebooks', '原版笔记本', NotebookTabs],
  ['/personalization', '个性化', Settings2],
]
export type ToolGroup = '学习空间' | '课程与复习' | '常用工具' | '更多工具'
export type StudyTool = ReturnType<typeof entry> & {
  id: string
  path: string
  group: ToolGroup
}

type Access = {
  surfaces: readonly string[] | null
  local: boolean
  available: (route: string) => boolean
}
export function studyTools({ surfaces, local, available }: Access) {
  const result: StudyTool[] = []
  const home = process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1'
  const community = process.env.NEXT_PUBLIC_CN_COMMUNITY === '1'
  const chat = !surfaces || surfaces.includes('chat')
  const practice = chat && available(homePath)
  const student = chat && available(studentPath)
  if (practice)
    result.push({
      ...entry('课程对话', MessagesSquare, '课程首页 提问'),
      id: 'dialog',
      group: '学习空间',
      path: homePath,
    })
  if (student && (!home || practice)) {
    for (const [id, info] of Object.entries(embeddedTools)) {
      if (
        id === 'classroom' &&
        (!home || !local || community || process.env.NEXT_PUBLIC_AUTH_ENABLED === 'true')
      )
        continue
      if (id === 'closebook' && !home) continue
      if (id === 'community' && !community) continue
      const group = [
        'closebook',
        'classroom',
        'research',
        'community',
        'exams',
        'contests',
      ].includes(id)
        ? '学习空间'
        : '常用工具'
      result.push({ ...info, id, group, path: (home ? homePath : studentPath) + '#' + id })
    }
  }
  if (home && practice) {
    for (const [id, info] of Object.entries(coursePanels)) {
      result.push({ ...info, id, group: '课程与复习', path: homePath + '#dialog?panel=' + id })
    }
  }
  const free = process.env.NEXT_PUBLIC_CN_DIALOG === '1' ? homePath : '/chat'
  if (chat && available(free))
    result.push({ ...entry('自由对话', MessagesSquare), id: 'free', group: '更多工具', path: free })
  for (const [path, label, icon, surface] of standalone) {
    if (!available(path)) continue
    if (surface ? surfaces && !surfaces.includes(surface) : !navVisibleUnderPolicy(path, surfaces))
      continue
    result.push({ ...entry(label, icon), id: path, group: '更多工具', path })
  }
  return result
}

const normalize = (text: string) =>
  text
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\s·_-]/g, '')
export function matchStudyTools(tools: StudyTool[], query: string) {
  const term = normalize(query)
  if (!term) return []
  const rank = (tool: StudyTool) => {
    const label = normalize(tool.label)
    if (label === term) return 0
    if (label.includes(term)) return 1
    if ([tool.id, tool.detail, ...tool.aliases.split(' ')].some(v => normalize(v).includes(term)))
      return 2
    return 3
  }
  return tools.filter(t => rank(t) < 3).sort((a, b) => rank(a) - rank(b))
}

// On the course page only change the fragment. Keep the mounted form and workspace query.
export function studyHref(tool: StudyTool, pathname: string | null) {
  if (process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' && pathname === homePath) {
    if (tool.path === homePath) return '#dialog'
    if (tool.path.startsWith(homePath + '#')) return tool.path.slice(homePath.length)
  }
  return tool.path
}
