import {it,expect} from 'vitest'
import {tableText,recognize} from '@/components/student/schoolTable'
const start='2026-09-07'
it('reads school exports, including nonconsecutive weeks and odd weeks',()=>{
 const {rows}=recognize(tableText('课程名称,星期,节次,周次,上课地点\n英语,周三,1-2,1-6周(单),A101\n物理,5,3-4,"1-2,5-8",实验室'),start)
 expect(rows.map(r=>[r.at,r.weeks])).toEqual([['2026-09-09T08:00',1],['2026-09-23T08:00',1],['2026-10-07T08:00',1],['2026-09-11T10:00',2],['2026-10-09T10:00',4]])
})
it('reads pasted HTML and preserves columns across merged cells',()=>{
 const html='<table><tr><td>节次</td><td>星期一</td><td>星期二</td></tr><tr><td>1-2</td><td rowspan="2">英语<br>1-16周<br>东楼</td><td></td></tr><tr><td>3-4</td><td>数学<br>2-8周(双)<br>A101</td></tr></table>'
 const {rows}=recognize(tableText(html),start)
 expect(rows[1]).toMatchObject({name:'数学',place:'A101',at:'2026-09-15T10:00',minutes:100})
 expect(rows).toHaveLength(5)
})
it('rejects invalid weeks or missing term dates and preserves the dated template',()=>{
 const grid=tableText('节次\t周一\t周二\n1-2\t数学 1-60周\t')
 expect(()=>recognize(grid,'')).toThrow(/周一/)
 expect(recognize(grid,start).warnings[0]).toContain('跳过')
 expect(recognize(tableText('课程名,首次日期,开始时间,时长分钟,连续周数,地点\n英语,2026-09-07,09:00,90,16,A1'),'').rows[0].weeks).toBe(16)
})
