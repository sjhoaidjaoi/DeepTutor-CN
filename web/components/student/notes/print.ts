// Print an isolated copy of the visible preview so no sidebar, history or user data is printed.
export async function printPreview(name: string, preview: HTMLElement) {
  const frame = document.createElement('iframe')
  frame.setAttribute('aria-hidden', 'true')
  frame.style.cssText = 'position:fixed;left:-10000px;top:0;width:800px;height:1000px;border:0'
  document.body.appendChild(frame)
  try {
    const doc = frame.contentDocument!
    doc.title = name
    for (const style of document.querySelectorAll('style,link[rel=stylesheet]')) {
      doc.head.appendChild(style.cloneNode(true))
    }
    const css = doc.createElement('style')
    css.textContent =
      '@page { size: A4; margin: 18mm; } html, body { height:auto!important; overflow:visible!important; color:#111!important; background:white!important; } .sv-n-render {height:auto!important; max-height:none!important;overflow:visible!important;} pre, code {white-space:pre-wrap!important;word-wrap:break-word!important;} th,td{border:1px solid #aaa!important;} table,img,svg{max-width:100%;break-inside:avoid} h1{font-size:24pt;font-weight:bold;margin-bottom:1em;}'
    doc.head.appendChild(css)
    const title = doc.createElement('h1')
    title.textContent = name
    doc.body.append(title, preview.cloneNode(true))
    await Promise.all(Array.from(doc.images).map(img => img.decode().catch(() => null)))
    await doc.fonts.ready
    frame.contentWindow!.focus()
    frame.contentWindow!.print()
  } finally {
    // Keep the frame alive for browsers with a non-blocking print dialog.
    window.setTimeout(() => frame.remove(), 30000)
  }
}
