const { chromium } = require('../../../../web/node_modules/playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const home = process.env.DEEPTUTOR_HOME
const url = process.argv[2]
assert.equal(url,'http://127.0.0.1:18982/learning/practice')
assert.equal(process.env.CAMPUS_MODEL_STOP,'1')

async function main(){
  const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
  const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:1500}})
  await ctx.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
  const page=await ctx.newPage()
  const errors=[], calls=[]
  page.on('pageerror',err=>errors.push(err.message))
  page.on('request',r=>{if(r.method()==='POST')calls.push(new URL(r.url()).pathname)})
  page.setDefaultTimeout(17000)
  const click=async name=>page.getByRole('button',{name,exact:true}).first().click()
  const panel=page.getByRole('region',{name:'协作学习方案'})
  const input=panel.getByLabel('学习目标')
  const q='求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。对比二分查找和链式法则的课程资料，检查 Python 代码。'
  async function capture(name,token){
    await page.evaluate(()=>document.fonts.ready)
    if(token) {
      await page.waitForFunction(()=>[...document.querySelectorAll('textarea')].some(e=>e.value && parseFloat(getComputedStyle(e).textIndent)>40))
    }
    await page.screenshot({path:path.join(home,name+'.png'),animations:'disabled'})
  }
  async function run(){
    const pending=page.waitForResponse(r=>r.url().endsWith('/team')||r.url().includes('/team?'))
    await click('生成学习方案')
    const res=await pending
    assert.equal(res.status(),200)
    const out=await res.json()
    await panel.getByText(/复习分配/).waitFor()
    return out
  }
  try {
    await page.goto(url,{waitUntil:'domcontentloaded'})
    await click('课程资料与复习')
    await click('协作学习')
    await input.fill(q)
    await panel.getByLabel(/程序设计/).check()
    await panel.getByText(/检查 Python 代码（可选/).click()
    await panel.getByLabel('Python 代码',{exact:true}).fill('def square(x):\n    return x ^ 2')
    const result=await run()
    assert.deepEqual(result.branches.map(r=>r.status),['done','done','done'])
    assert.match(result.branches[0].text,/20/)
    assert.match(result.branches[1].text,/CIT-1-01/)
    assert.match(result.branches[2].text,/异或/)
    assert.equal(result.memory[0].attempts,1)
    assert.deepEqual(result.memory[0].weak,['链式法则'])
    assert.equal(result.plan.reduce((n,r)=>n+r.minutes,0),20)
    assert.equal(new Set(result.sources.map(s=>s.course_id)).size,2)
    await panel.getByText(/查看教材依据/).click()
    await panel.getByText(/分配依据/).click()
    await panel.screenshot({path:path.join(home,'team.png')})
    await click('带入本课限时规划')
    const minutes=result.plan.find(p=>p.course_id===result.memory[0].course_id).minutes
    assert.ok(await page.locator('input[type=number]').evaluateAll((els,n)=>els.some(e=>e.value===String(n)),minutes))
    await page.setViewportSize({width:390,height:1250})
    await panel.getByRole('spinbutton').fill('4')
    const short=await run()
    assert.equal(short.deferred.length,1)
    assert.equal(short.plan[0].minutes,4)
    assert.ok(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1))
    await panel.getByText(/时间不足，暂缓/).evaluate(e=>e.scrollIntoView({block:'end',behavior:'instant'}))
    await page.screenshot({path:path.join(home,'phone.png'),animations:'disabled'})
    await page.setViewportSize({width:1440,height:1100})
    await panel.getByLabel(/程序设计/).uncheck()
    await input.fill('对比深海热泉的研究文献')
    await panel.getByLabel('Python 代码',{exact:true}).fill('')
    const missing=await run()
    assert.equal(missing.branches[0].status,'missing')
    assert.equal(missing.sources.length,0)
    await input.fill('讲解链式法则，再出一道练习题')
    await page.route('**/team*',route=>route.fulfill({status:409,json:{detail:'protected'}}),{times:1})
    await click('生成学习方案')
    await panel.getByRole('alert').filter({hasText:'仍在作答'}).waitFor()
    const practice=await run()
    assert.deepEqual(practice.branches.map(b=>b.role),['teacher','practice'])
    assert.match(practice.branches[1].text,/____/)
    assert.equal(await panel.getByRole('alert').count(),0)
    await input.fill('求复合函数的导数，链式法则怎么用？')
    const replanned=await run()
    assert.deepEqual(replanned.branches.map(b=>b.status),['missing','done'])
    assert.equal(replanned.parallel,false)
    await panel.getByText(/先回到教材/).waitFor()
    await input.fill('求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。')
    const single=await run()
    assert.deepEqual(single.branches.map(r=>r.role),['solve'])
    await click('转到对话编辑 · 深度解题')
    await page.waitForURL('**/chat*')
    await click('带入课程任务')
    await page.waitForFunction(()=>[...document.querySelectorAll('textarea,[contenteditable=true]')].some(e=>(e.value||e.innerText||'').includes('独立检查结论')))
    await capture('draft',true)
    const transfers=['深度解题']
    for (const [question,label,expected] of [
      ['研究链式法则的课程依据','研究对照','给出检索方案'],
      ['检查 Python 代码','编程助教','return x ^ 2'],
      ['链式法则练习','随堂自测','请出一道同类练习']
    ]){
      await page.goto(url,{waitUntil:'domcontentloaded'})
      await click('课程资料与复习')
      await click('协作学习')
      await input.fill(question)
      if (label==='编程助教') {
        await panel.getByText(/检查 Python 代码（可选/).click()
        await panel.getByLabel('Python 代码',{exact:true}).fill('def square(x):\n    return x ^ 2')
      }
      const data=await run()
      assert.equal(data.branches[0].status,'done')
      await click('转到对话编辑 · '+label)
      await page.waitForURL('**/chat*')
      await click('带入课程任务')
      await page.waitForFunction(text=>[...document.querySelectorAll('textarea,[contenteditable=true]')].some(e=>(e.value||e.innerText||'').includes(text)),expected)
      transfers.push(label)
      await capture(data.branches[0].role,label!=='编程助教')
    }
    assert.ok(!calls.some(x=>/turns|completions|\/team\/send/.test(x)))
    assert.deepEqual(errors,[])
    fs.writeFileSync(path.join(home,'team.json'),JSON.stringify({result,short,missing,practice,replanned,single,transfers,simulatedConflictRecovered:true,calls},null,2))
    console.log('PASS Chrome collaboration, memory, timing, refusal, narrow screen, native draft')
  } catch(e) {
    console.error(String(e).slice(0,600),errors.slice(0,3), (await page.locator('body').innerText()).slice(-650))
    await page.screenshot({path:path.join(home,'diagnostic.png')})
    process.exitCode=1
  } finally {await browser.close()}
}
main()
