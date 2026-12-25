'use client'

import { BookOpen, Database, Bookmark } from 'lucide-react'
import { useContext } from 'react'
import { scopedUrl } from '@/lib/workspace-scope'
import { HomeSurface, homePath } from './toolNavigation'
import '@/components/student/materials.css'

const tabs = [
  ['resources', '课程教材', BookOpen],
  ['knowledge', '知识库', Database],
  ['saved', '收藏', Bookmark],
] as const

export function MaterialTabs({ active }: { active: (typeof tabs)[number][0] }) {
  const inline = useContext(HomeSurface)
  return (
    <nav className="material-tabs" aria-label="我的资料">
      {tabs.map(([id, title, Icon]) => (
        <a
          key={id}
          aria-current={active === id ? 'page' : undefined}
          href={inline ? '#' + id : id === 'saved' ? '#resources' : scopedUrl(homePath + '#' + id)}
        >
          <Icon size={16} />
          {title}
        </a>
      ))}
    </nav>
  )
}
