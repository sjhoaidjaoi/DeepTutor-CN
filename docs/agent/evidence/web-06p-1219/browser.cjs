const { chromium } = require('../../../../web/node_modules/playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = process.env.DEEPTUTOR_HOME
const url = process.argv[2]
const trial = process.argv[3] === 'live'
const [first,second,code] = JSON.parse(fs.readFileSync(path.join(root,'cases.json')))
assert.equal(url,'http://127.0.0.1:18992/learning/practice')
assert.equal(process.env.DEEPTUTOR_MODEL_RUNTIME_MODE,trial?'live_test':'offline_test')
const file = name => path.join(root,name)

async function main(){
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
  const ctx = await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:1500}})
  await ctx.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
  const page = await ctx.newPage()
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
    for (const question of [first,second]){
      await panel.getByLabel('学习目标').fill(question)
      await panel.getByLabel('Python 代码',{exact:true}).fill(question===first?code:'')
      const pending = page.waitForResponse(r=>/\/team(\?|$)/.test(r.url()),{timeout:245000})
      const start = Date.now()
      await click('生成学习方案')
      const response=await pending
      assert.equal(response.status(),200)
      const data=await response.json()
      await panel.getByText(/复习分配/).waitFor()
      results.push({...data,elapsed:Date.now()-start})
      save()
      await panel.screenshot({path:file(question===first?'parallel.png':'dependent.png'),animations:'disabled'})
    }
    await page.setViewportSize({width:390,height:1100})
    await open()
    await click('查看协作记录')
    const history=page.getByRole('region',{name:'近期协作记录'})
    await history.getByText(/复算结果 20/).waitFor()
    assert.equal(await history.locator('article').count(),2)
    assert.ok(await history.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    await history.evaluate(e=>e.scrollIntoView({block:'center',behavior:'instant'}))
    await page.screenshot({path:file('history.png'),animations:'disabled'})
    assert.deepEqual(errors,[])
    assert.equal(results[1].memory[0].sessions,1)
    for (const data of results) {
      assert.equal(data.coordination.mode,'model')
      assert.equal(data.plan.reduce((n,r)=>n+r.minutes,0),20)
      assert.ok(!JSON.stringify(data.branches).includes('999'))
    }
    if (!trial){
      assert.equal(results[0].coordination.retried,'solve')
      assert.match(results[1].branches.find(b=>b.role==='teacher').text,/无序数组/)
      assert.match(results[1].branches.find(b=>b.role==='teacher').text,/排除/)
      assert.ok(results[0].branches.every(b=>b.verified))
      assert.deepEqual(results[1].coordination.waves,[['teacher'],['practice']])
    }
    console.log('PASS Chrome, two tasks, reload, course history, narrow screen')
  } catch(e) {
    console.error(String(e).slice(0,420))
    await page.screenshot({path:file('diagnostic.png')})
    process.exitCode=1
  } finally {save(); await browser.close()}
}
main()
