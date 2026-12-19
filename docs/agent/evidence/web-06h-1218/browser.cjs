// Four browser-submitted documents. No credentials or provider responses enter the Node process.
const { chromium } = require('../../../../web/node_modules/playwright')
const assert=require('node:assert/strict')
const path=require('node:path'), fs=require('node:fs')
const out=process.env.DEEPTUTOR_HOME
const cases=JSON.parse(fs.readFileSync(path.join(out,'materials.json'),'utf8'))
const live=process.argv[3]==='live'
const url=process.argv[2]
assert.equal(url,'http://127.0.0.1:18912/learning/practice')
async function main(){
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
 const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1360,height:1560}})
 await ctx.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
 const page=await ctx.newPage()
 const errors=[]
 const results=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.setDefaultTimeout(20000)
 const panel=page.getByRole('region',{name:'教材问答与自测'})
 const button=name=>panel.getByRole('button',{name,exact:true})
 const open=async()=>{
   await page.goto(url,{waitUntil:'domcontentloaded'})
   await page.getByRole('button',{name:'课程资料与复习',exact:true}).click()
   await panel.waitFor()
 }
 const save=()=>fs.writeFileSync(path.join(out,'browser.json'),JSON.stringify(results,null,2))
 const send=async()=>{
   const waiting=page.waitForResponse(async res=>{
     if(!res.url().includes('/lesson')||res.request().method()!=='POST')return false
     if(!res.ok())return true
     return (await res.json()).state!=='running'
   },{timeout:125000})
   await button('开始学习').click()
   const response=await waiting
   assert.equal(response.status(),200)
   return await response.json()
 }
 try{
   await open()
   for(const [name,question,text] of cases){
     const fname=name+'.md'
     await panel.locator('input[type=file]').setInputFiles({name:fname,mimeType:'text/markdown',buffer:Buffer.from(text)})
     const select=panel.getByLabel('检索范围')
     const option=select.locator('option').filter({hasText:fname})
     await option.waitFor({state:'attached'})
     const ref=await option.getAttribute('value')
     await select.selectOption(ref)
     await panel.getByLabel('向课程提问').fill(question)
     await panel.getByLabel('可用分钟').fill('12')
     const start=Date.now()
     const ready=await send()
     const entry={name,state:ready.state,vector:ready.vector,model:ready.model,elapsed:Date.now()-start,
                  grounded:ready.quote===text.split('\n')[1],ref:ref===ready.ref,steps:ready.log.length,
                  fallback:ready.fallback,quote:ready.quote,lesson:ready.lesson}
     results.push(entry);save()
     console.log('CASE',name,ready.state,entry.grounded,entry.model,entry.vector,entry.steps,entry.elapsed)
     if(ready.state==='missing'&&live)continue
     assert.equal(ready.state,'ready')
     assert.equal(ready.log.length,5)
     assert.equal(ready.ref,ref)
     assert.ok(text.includes(ready.quote))
     assert.equal(ready.plan.reduce((a,r)=>a+r.minutes,0),12)
     if(!live){
       assert.equal(await panel.count(),1)
       assert.equal(ready.intent,['方法','概念','概念','概念'][results.length-1])
       assert.ok(ready.plan[1].title.includes('复述「'))
     }
     if(!live)assert.ok(!entry.model&&!entry.vector&&entry.grounded)
     await panel.getByText(ready.lesson,{exact:true}).waitFor()
     if(name==='空栈'){
       await panel.screenshot({path:path.join(out,'stack.png')})
       await button('带入独立复测与限时规划').click()
       assert.equal(await page.locator('select').filter({has:page.locator('option[value=stack]')}).first().inputValue(),'stack')
       await open()
       await panel.getByText(ready.lesson,{exact:true}).waitFor()
       console.log('PASS C1/C2 handoff and reload')
     }
     if(name==='数学'){
       await page.setViewportSize({width:390,height:1450})
       await panel.screenshot({path:path.join(out,'math.png')})
       assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth+1))
       await page.setViewportSize({width:1360,height:1560})
     }
     const answerPromise=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().includes('/lesson'))
     await button('合上讲义，自测一道').click()
     const hidden=await (await answerPromise).json()
     assert.equal(hidden.state,'answer')
     assert.ok(!hidden.answer&&!hidden.quote&&!hidden.lesson)
     assert.ok(hidden.blank.includes('____'))
     const a=hidden.blank.split('____')
     const word=ready.quote.slice(a[0].length, a[0].length+(ready.quote.length-a.join('').length)/(a.length-1))
     const correct=name!=='经济'
     await panel.getByLabel('填写原文中的词').fill(correct?word:'答错')
     await button('核对答案').click()
     await panel.getByText(correct?/与原文一致/:/建议再看一次原文/).waitFor()
     if(!correct){
       await panel.getByText(/并重新作答/).waitFor()
       await panel.screenshot({path:path.join(out,'replan.png')})
     }
     entry.submitted=true;save()
   }
   await panel.getByLabel('向课程提问').fill('水星的大气成分是什么？')
   await panel.getByLabel('检索范围').selectOption('')
   const miss=await send()
   assert.equal(miss.state,'missing')
   if(!live){
     // Lose the first transition after task creation. Refresh from SQLite,
     // continue without resubmitting the question, then close the ready task.
     let interrupted=false
     await page.route(url=>url.pathname.endsWith('/lesson'),r=>{
       if(!interrupted && r.request().method()==='POST' && r.request().postDataJSON().action==='advance'){
         interrupted=true
         return r.abort()
       }
       return r.fallback()
     })
     await panel.getByLabel('向课程提问').fill('导数的几何含义是什么？')
     await button('开始学习').click()
     await panel.getByRole('alert').waitFor()
     assert.ok(interrupted)
     await open()
     await button('继续处理').click()
     await button('合上讲义，自测一道').waitFor()
     await panel.getByText(cases[1][2].split('\n')[1],{exact:true}).waitFor()
     await button('结束本次学习').click()
     await button('开始学习').waitFor()
     console.log('PASS new free question across all sources, interrupted step, refresh, resume and cancel')
   }
   assert.deepEqual(errors,[])
   console.log('PASS uploads, unauthorized question stayed local, irrelevant query refused, no page errors')
 }catch(e){
   console.log(String(e).slice(0,530))
   console.log((await panel.innerText({timeout:2000}).catch(()=>'' )).slice(0,900))
   await page.screenshot({path:path.join(out,'error.png')})
   process.exitCode=1
 }finally{await browser.close()}
}
main()
