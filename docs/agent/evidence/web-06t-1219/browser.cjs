const { chromium } = require('../../../../web/node_modules/playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = process.env.DEEPTUTOR_HOME
const url = process.argv[2]
const five=false
const trial = false
assert.equal(process.argv[3],'offline')
const [first,second,code,os,econ] = JSON.parse(fs.readFileSync(path.join(root,'cases.json')))
assert.equal(url,'http://127.0.0.1:19032/learning/practice')
assert.equal(process.env.DEEPTUTOR_MODEL_RUNTIME_MODE,trial?'live_test':'offline_test')
const file = name => path.join(root,name)

async function main(){
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
  const ctx = await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:1500}})
  await ctx.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
  const page = await ctx.newPage()
  // Chromium discards the event-stream body when the application closes its reader.
  // Clone only these responses for offline evidence, with no second request.
  await page.addInitScript(()=>{
    const original=window.fetch
    window.fetch=async (...args)=>{
      const response=await original(...args)
      if (/\/team\/stream(\?|$)/.test(response.url)) window.teamFrames=response.clone().text()
      return response
    }
  })
  const errors=[], results=[]
  page.on('pageerror',err=>errors.push(err.message))
  page.setDefaultTimeout(30000)
  const panel=page.getByRole('region',{name:'协作学习方案'})
  const click=async name=>page.getByRole('button',{name,exact:true}).first().click()
  async function open(){
    await page.goto(url,{waitUntil:'domcontentloaded'})
    await click('课程资料与复习')
    await click('协作学习')
  }
  function save(){fs.writeFileSync(file('browser.json'),JSON.stringify({trial,results,errors},null,2))}
  try {
    await open()
    await panel.getByLabel(/程序设计/).check()
    await panel.getByText(/检查 Python 代码（可选/).click()
    for (const [i,question] of [first,second,first,os,econ,first,second,first].slice(0,five?5:8).entries()){
      const native=i===2 || i===7
      if(i===5){
        await panel.getByLabel(/经济学/).uncheck()
        await panel.getByLabel(/程序设计/).check()
      }
      if(i===3){
        await page.setViewportSize({width:1440,height:1500})
        await panel.getByLabel(/程序设计/).uncheck()
        await panel.getByLabel(/操作系统/).check()
      }
      if(i===4){
        await panel.getByLabel(/操作系统/).uncheck()
        await panel.getByLabel(/经济学/).check()
      }
      await panel.getByLabel('学习目标').fill(question)
      await panel.getByLabel('Python 代码',{exact:true}).fill(question===first?code:'')
      await panel.evaluate(el=>{
        window.teamFrames=null
        window.firstContent=0
        window.firstCheck=0
        window.lastObserver?.disconnect()
        const observer=new MutationObserver(()=>{
          if(!window.firstContent && el.querySelector('[data-testid="team-preview"]')?.innerText){
            window.firstContent=Date.now()
          }
          if(!window.firstCheck && el.querySelector('[data-testid="team-checked"]')){
            window.firstCheck=Date.now()
          }
        })
        window.lastObserver=observer
        observer.observe(el,{subtree:true,childList:true,characterData:true})
      })
      const pending = page.waitForResponse(r=>/\/team\/stream(\?|$)/.test(r.url()),{timeout:245000})
      const start = Date.now()
      await click(native?'原版深度执行':'生成学习方案')
      const response=await pending
      assert.equal(response.status(),200)
      await page.waitForFunction(()=>!!window.teamFrames)
      const frames=(await page.evaluate(()=>window.teamFrames)).split(/\r?\n\r?\n/).filter(s=>s.startsWith('data: ')).map(s=>JSON.parse(s.slice(6)))
      assert.equal(frames.at(-1).type,'final')
      const data=frames.at(-1).task
      await panel.getByText(/复习分配/).waitFor()
      const elapsed=Date.now()-start
      const firstContent=await page.evaluate(()=>window.firstContent)
      const firstCheck=await page.evaluate(()=>window.firstCheck)
      const deltas=frames.filter(f=>f.type==='delta').length
      const fragments=frames.filter(f=>f.task?.kind==='native_delta')
      results.push({...data,elapsed,firstCheckMs:firstCheck?firstCheck-start:null,firstContentMs:firstContent?firstContent-start:null,deltas,progressFrames:fragments.length,fragments:fragments.reduce((n,f)=>n+(f.task.fragments||1),0),
        receivedChars:fragments.reduce((n,f)=>n+f.task.chars,0)})
      save()
      if((i===3||i===4) && await panel.getByText('作答后核对参考答案').count()){
        await panel.getByText('作答后核对参考答案').click()
        await panel.getByText(data.branches.find(r=>r.role==='practice').answer,{exact:true}).waitFor()
      }
      if(i===0){
        await panel.getByText(/分配依据 · 近/).click()
        await panel.getByText(/最早可在/).first().waitFor()
        await panel.screenshot({path:file('cooldown.png'),animations:'disabled'})
        await panel.getByText(/分配依据 · 近/).click()
      }
      if(native){
        await page.setViewportSize({width:1440,height:2700})
        await panel.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}))
      }
      await panel.screenshot({path:file(['parallel.png','dependent.png','native.png','os.png','econ.png','repeat-parallel.png','repeat-dependent.png','repeat-native.png'][i]),animations:'disabled'})
    }
    await page.setViewportSize({width:390,height:1100})
    await open()
    await click('查看协作记录')
    const history=page.getByRole('region',{name:'近期协作记录'})
    await history.getByText(/复算结果 20/).first().waitFor()
    assert.equal(await history.locator('article').count(),five?5:6)
    assert.ok(await history.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    await history.evaluate(e=>e.scrollIntoView({block:'center',behavior:'instant'}))
    await page.screenshot({path:file('history.png'),animations:'disabled'})
    assert.deepEqual(errors,[])
    assert.equal(results[1].memory[0].sessions,1)
    for (const data of results) {
      assert.equal(data.coordination.mode,[results[2],results[7]].includes(data)?'native':'model')
      assert.ok(data.firstContentMs>0 && data.firstContentMs<data.elapsed)
      assert.ok(data.deltas>=1)
      assert.equal(data.plan.reduce((n,r)=>n+r.minutes,0),20)
      assert.ok(!JSON.stringify(data.branches).includes('999'))
    }
    const native=results[2]
    assert.equal(results.length,five?5:8)
    for(const round of (five?[results[2]]:[results[2],results[7]])){
      assert.ok(round.fragments>3 && round.deltas===4)
      assert.ok(round.branches.every(b=>b.native && b.verified))
      assert.ok(round.firstCheckMs>0 && round.firstCheckMs<round.elapsed)
    }
    assert.ok(native.fragments>3 && native.deltas===4)
    assert.equal(await history.getByText(/原版回传/).count(),five?3:6)
    assert.ok(native.branches.every(b=>b.native && b.verified))
    assert.ok(results[1].plan.find(r=>r.course==='程序设计').minutes>10)
    assert.ok(results[0].coordination.batched && results[1].coordination.batched)
    assert.ok(native.firstCheckMs>0 && native.firstCheckMs<native.elapsed)
    assert.ok(native.branches.find(b=>b.role==='research').native.concurrent)
    for (const item of results.slice(3,5)){
      assert.ok(item.branches.find(r=>r.role==='practice').answer)
      assert.match(item.branches.find(r=>r.role==='teacher').text,/前提/)
    }
    if (!trial){
      for(const row of results.slice(3,5)){
        assert.match(row.branches.find(b=>b.role==='teacher').steps.join(' '),/推理说明/)
      }
      assert.equal(native.coordination.retried,'code')
      assert.deepEqual(results[0].coordination.repaired,['solve','research','code'])
      const research=native.branches.find(b=>b.role==='research').native.text
      assert.match(research,/可导/)
      assert.match(research,/可能导致搜索失败/)
      assert.doesNotMatch(research,/前者针对连续可微函数/)
      assert.equal(results[0].coordination.retried,'solve')
      assert.match(results[1].branches.find(b=>b.role==='teacher').text,/无序数组/)
      assert.match(results[1].branches.find(b=>b.role==='teacher').text,/排除/)
      assert.ok(results[0].branches.every(b=>b.verified))
      assert.deepEqual(results[1].coordination.waves,[['teacher'],['practice']])
    }
    if(!trial){
      await page.setViewportSize({width:1440,height:1800})
      await open()
      await panel.getByLabel(/数值分析/).check()
      await panel.getByLabel('学习目标').fill('讲解链式法则')
      await click('生成学习方案')
      await panel.getByText(/换用本课例题/).first().waitFor()
      await panel.getByRole('region',{name:'跨课复习建议'}).waitFor()
      await panel.getByText(/分配依据 · 近/).click()
      await panel.screenshot({path:file('transfer.png'),animations:'disabled'})
    }
    await page.setViewportSize({width:1440,height:1700})
    await open()
    await panel.getByLabel(/程序设计/).check()
    await panel.getByLabel('学习目标').fill(first)
    await panel.getByText(/检查 Python 代码（可选/).click()
    await panel.getByLabel('Python 代码',{exact:true}).fill(code)
    await click('生成学习方案')
    const cards=panel.getByRole('region',{name:'逐课原文自测'}).first()
    const answerField=cards.getByLabel('填入原文关键词')
    const recall=[]
    async function command(button,expected){
      const req=page.waitForResponse(r=>r.url().includes('/team/recall')&&r.request().method()==='POST')
      await cards.getByRole('button',{name:button}).first().click()
      const res=await req
      assert.equal(res.status(),200)
      const body=await res.json()
      assert.equal(body.state,expected)
      recall.push([expected,body.revision,!!body.answer])
      return body
    }
    const initial=await command(/大学课程自习.*开始自测/,'ready')
    assert.ok(!initial.answer&&!initial.quote)
    await answerField.fill("模拟答卷不匹配")
    const correction=await command('提交核对','review')
    await cards.getByText('合上答案再试').waitFor()
    await cards.screenshot({path:file('feedback.png'),animations:'disabled'})
    await open()
    await click('查看协作记录')
    await cards.getByText(/已完成 0\/2/).waitFor()
    const retry=await command(/大学课程自习.*继续订正/,'review')
    assert.ok(!retry.answer&&!retry.quote)
    await answerField.fill(correction.answer)
    await command('提交核对','corrected')
    await command('继续下一门','ready')
    const shown=await command('先看原文','review')
    await command('合上答案再试','review')
    await answerField.fill(shown.answer)
    await command('提交核对','corrected')
    await cards.getByText('已完成 2/2').waitFor()
    await page.setViewportSize({width:390,height:1100})
    await open()
    await click('查看协作记录')
    await cards.getByText('已完成 2/2').waitFor()
    const carried=await command(/程序设计.*已订正/,'corrected')
    await cards.getByText(/按教材原文核对/).waitFor()
    assert.ok(await cards.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await cards.screenshot({path:file('resume.png'),animations:'disabled'})
    assert.equal(carried.goal,'binary')
    await cards.getByText('带入程序设计限时规划').click()
    await page.waitForFunction(({ref,minutes,goal})=>{
      const entry=Array.from(document.querySelectorAll('select')).find(s=>s.value===ref)
      const box=entry?.closest('fieldset')
      return box && Array.from(box.querySelectorAll('select')).some(s=>s.value===goal)
          && Array.from(box.querySelectorAll('input[type=number]')).some(s=>+s.value===minutes)
    },{ref:carried.ref,minutes:carried.minutes,goal:carried.goal})
    await page.setViewportSize({width:1440,height:1400})
    await page.locator('fieldset').filter({has:page.locator('option[value="binary"]')}).last().screenshot({path:file('handoff.png'),animations:'disabled'})
    assert.deepEqual(errors,[])
    fs.writeFileSync(file('journey.json'),JSON.stringify({recall,errors,handoff:{goal:carried.goal,minutes:carried.minutes,matchedSource:true},minutes:results.map(x=>x.plan.reduce((n,t)=>n+t.minutes,0))},null,2))
    console.log('PASS recall: two courses, correction, refresh, 390px')
    console.log('PASS Chrome: '+results.length+' tasks, reload, course history, cooldown, narrow screen, trial='+trial)
  } catch(e) {
    console.error(String(e).slice(0,420))
    await page.screenshot({path:file('diagnostic.png')})
    process.exitCode=1
  } finally {save(); await browser.close()}
}
main()
