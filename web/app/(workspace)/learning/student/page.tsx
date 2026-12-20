import { Suspense } from 'react'
import Student from '@/components/student/Student'
export default function StudentPage() {
  return (
    <Suspense>
      <Student />
    </Suspense>
  )
}
