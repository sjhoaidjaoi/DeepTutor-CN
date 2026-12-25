// Run from web/. The offline deliverable contains only the exercise and its local dependencies.
import { build } from 'vite'
import { readFile, writeFile, mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
const result = await build({
  configFile: false,
  publicDir: false,
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  oxc: { jsx: { runtime: 'automatic' } },
  build: {
    write: false,
    lib: {
      entry: resolve(
        'components/learning/closebook/',
        process.argv.includes('--studio') ? 'studio.tsx' : 'standalone.tsx'
      ),
      formats: ['iife'],
      name: 'HeJuan',
    },
    cssCodeSplit: false,
    minify: 'oxc',
    target: 'es2020',
  },
})
const files = (Array.isArray(result) ? result[0] : result).output
const js = files.find(f => f.type === 'chunk').code
const css = files.find(f => f.fileName.endsWith('.css')).source
if (!js || !css || files.length !== 2) throw Error('Unexpected external asset')
const notices = await Promise.all(
  ['react', 'react-dom', 'scheduler', 'lucide-react'].map(
    async lib => lib + '\n' + (await readFile(resolve('node_modules', lib, 'LICENSE'), 'utf8'))
  )
)
const out = resolve(process.argv[2] || '../.pytest_tmp/closebook')
await mkdir(out, { recursive: true })
await writeFile(
  resolve(out, 'index.html'),
  '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="default-src \'none\';style-src \'unsafe-inline\';script-src \'unsafe-inline\';img-src data:"><title>合卷 · 概率论自测 | DeepTutor-CN</title><link rel="icon" href="data:,"><style>body{margin:0}#app>.hj{min-height:100vh;min-height:100dvh}#app>.hj>.hj-shell{min-height:100vh;min-height:100dvh}' +
    css +
    '</style></head><body><div id="app"></div><script>' +
    js.replaceAll('</script', '<\\/script') +
    '</script><!-- DeepTutor-CN · 团队产品体验 · Codex 辅助开发\n' +
    notices.join('\n').replaceAll('--', '–') +
    '--></body></html>'
)
console.log('Written', resolve(out, 'index.html'))
