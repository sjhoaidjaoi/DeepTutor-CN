'use client'

import { useState } from 'react'
import { ExternalLink, FileDown } from 'lucide-react'
import { word, convert, download } from './shared'
import './materials.css'
import { scopedUrl } from '@/lib/workspace-scope'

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
export default function StudyTemplates() {
  const [msg, say] = useState('')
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
    <section className="sv-card study-templates">
      <h2>常用模板</h2>
      <div className="sv-row">
        {templates.map(t => (
          <button key={t[0]} onClick={() => template(t)}>
            <FileDown size={15} />
            {t[0]}
          </button>
        ))}
      </div>
      <p role="status">{msg}</p>
      <h2>网站导航</h2>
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
          <a
            key={label}
            href={url.startsWith('/') ? scopedUrl(url) : url}
            target="_blank"
            rel="noreferrer"
          >
            {label} <ExternalLink size={13} />
          </a>
        ))}
      </div>
    </section>
  )
}
