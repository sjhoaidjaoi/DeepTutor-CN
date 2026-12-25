// Retain bookmarks from the previous tool in this slot.
export function lectureUrl(book?: string) {
  return '#closebook' + (book ? '?book=' + encodeURIComponent(book) : '')
}
