'use client'
import { useEffect, useState } from 'react'
import Link from 'next/link'
import { GraduationCap } from 'lucide-react'
import { apiFetch } from '@/lib/api'
export function StudentEntry({ notes = false }: { notes?: boolean }) {
  const [allowed, set] = useState(false)
  useEffect(() => {
    let active = true
    apiFetch('/api/question-notebook/practice/cn/v1/desk', { cache: 'no-store' })
      .then(async r => r.ok && (await r.json()).enabled)
      .then(value => {
        if (active) set(!!value)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [])
  return allowed ? (
    <Link
      href={'/learning/student' + (notes ? '#notes' : '')}
      className="inline-flex items-center gap-2 text-sm font-medium text-primary hover:underline"
    >
      <GraduationCap size={17} />
      {notes ? '写 Markdown 笔记' : '学生中心'}
    </Link>
  ) : null
}
