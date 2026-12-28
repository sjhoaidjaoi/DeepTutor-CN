import type { Course } from '@/lib/course-library'

export function referencePages(course: Course, book: string) {
  const anchor = course.links.find(link => link.id === book && !link.unavailable)
  if (!anchor) return []
  return course.links
    .filter(
      link =>
        !link.unavailable &&
        link.kb === anchor.kb &&
        link.filename === anchor.filename &&
        link.digest === anchor.digest
    )
    .sort((a, b) => a.page - b.page)
}

export function exactReference(course: Course, book: string, page: number) {
  const matches = referencePages(course, book).filter(link => link.page === page)
  return matches.length === 1 ? matches[0] : undefined
}
