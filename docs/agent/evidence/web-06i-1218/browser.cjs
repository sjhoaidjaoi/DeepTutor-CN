// Run in a local Chrome profile with no browser access to the model or credentials.
const {chromium}=require('../../../../web/node_modules/playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const home=process.env.DEEPTUTOR_HOME
const {questions,files}=JSON.parse(fs.readFileSync(path.join(home,'questions.json'),'utf8'))
const live=process.argv[3]==='live', url=process.argv[2]
assert.equal(url,'http://127.0.0.1:18922/learning/practice')

async function main(){
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
 const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:1500}})
 await ctx.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
 const page=await ctx.newPage(), errors=[], entries=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.setDefaultTimeout(25000)
 const panel=page.getByRole('region',{name:'教材问答与自测'})
 const btn=name=>panel.getByRole('button',{name,exact:true})
 const cloud=panel.getByRole('checkbox',{name:/仅本题使用/})
 const read=()=>page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/lesson')&&r.request().method()==='POST')
 async function open(){
    await page.goto(url,{waitUntil:'domcontentloaded'})
    await page.getByRole('button',{name:'课程资料与复习',exact:true}).click()
    await panel.waitFor()
 }
 async function ask(q){
   await panel.getByLabel('向课程提问').fill(q)
   await panel.getByLabel('可用分钟').fill('14')
   const waiting=page.waitForResponse(async r=>{
     if(!new URL(r.url()).pathname.endsWith('/lesson')||r.request().method()!=='POST')return false
     return !r.ok()||(await r.json()).state!=='running'
   },{timeout:180000})
   await btn('开始学习').click()
   const r=await waiting
   assert.equal(r.status(),200)
   return r.json()
 }
 try {
   await open()
   for(let i=0;i<4;i++){
     if(i!==1){
       const filename=files[i?i-1:0]
       const upload=page.waitForResponse(r=>r.url().includes('/materials?')&&r.request().method()==='POST')
       await panel.locator('input[type=file]').setInputFiles(path.join(home,filename))
       const uploaded=await upload
       assert.equal(uploaded.status(),200)
       assert.equal((await uploaded.json()).added,i?1:144)
       await panel.getByLabel('检索范围').locator('option').filter({hasText:filename}).first().waitFor({state:'attached'})
     }
     if(i===1)await panel.getByRole('checkbox',{name:/追问上一个/}).check()
     if(live){
       assert.ok(!(await cloud.isChecked()))
       await cloud.check()
     }else assert.equal(await cloud.count(),0)
     const start=Date.now()
     const row=await ask(questions[i])
     const record={index:i,elapsed:Date.now()-start,goal:row.goal,focus:row.focus,
                   vector:row.vector,model:row.model,fallback:row.fallback,state:row.state,
                   pages:row.sources?.map(s=>s.page),steps:row.steps?.length}
     entries.push(record)
     const save=()=>fs.writeFileSync(path.join(home,'browser.json'),JSON.stringify(entries,null,2))
     save()
     console.log('QUESTION',JSON.stringify(record))
     if(live && row.state==='missing')continue
     assert.equal(row.state,'ready')
     assert.equal(row.log.length,5)
     assert.equal(row.plan.reduce((n,r)=>n+r.minutes,0),14)
     if(!i)assert.deepEqual(row.sources.map(s=>s.page).sort((a,b)=>a-b),[2,141])
     if(i===1)assert.equal(row.previous_question,questions[0])
     if(!live)assert.equal(row.goal,['calculus','calculus','linear','physics'][i])
     await btn('合上讲义，自测一道').waitFor()
     if(!i){
       await panel.screenshot({path:path.join(home,'chapters.png')})
       await open()
       await panel.getByText(row.lesson,{exact:true}).first().waitFor()
     }
     if(i===1){
       await page.setViewportSize({width:390,height:1350})
       await panel.screenshot({path:path.join(home,'follow.png')})
       assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth+1))
       await page.setViewportSize({width:1440,height:1500})
     }
     if(i===2)await panel.screenshot({path:path.join(home,'matrix.png')})
     const h=read()
     await btn('合上讲义，自测一道').click()
     const hidden=await (await h).json()
     assert.equal(hidden.state,'answer')
     for(const privateKey of ['answer','lesson','sources','steps','quote','pitfall','plan'])assert.ok(!(privateKey in hidden))
     const a=hidden.blank.split('____')
     const len=(row.quote.length-a.join('').length)/(a.length-1)
     const word=row.quote.slice(a[0].length,a[0].length+len)
     const done=read()
     await panel.getByLabel('填写原文中的词').fill(i===3?'不同的内容':word)
     await btn('核对答案').click()
     const graded=await (await done).json()
     assert.equal(graded.correct,i!==3)
     assert.equal(graded.plan.reduce((n,r)=>n+r.minutes,0),14)
     record.graded=graded.correct
     save()
     if(i===3){
       await panel.getByText(/并重新作答/).waitFor()
       await panel.screenshot({path:path.join(home,'physics.png')})
       if(row.goal==='physics'){
         await btn('带入独立复测与限时规划').click()
         assert.equal(await page.locator('select').filter({has:page.locator('option[value=physics]')}).first().inputValue(),'physics')
         record.handoff=true
         save()
       }
     }
   }
   if(live)assert.ok(!(await cloud.isChecked()))
   const unrelated=await ask('火星表面岩石样本含氧比例多少？')
   assert.equal(unrelated.state,'missing')
   if(!live){
     async function train(button,action){
       const promise=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/training')&&
          r.request().method()==='POST'&&r.request().postDataJSON().action===action)
       await page.getByRole('button',{name:button,exact:true}).click()
       const response=await promise
       assert.equal(response.status(),200)
       return response.json()
     }
     const planned=await train('生成复习安排','plan')
     assert.equal(planned.prefs.goal,'physics')
     assert.equal(planned.budget,14)
     assert.ok(planned.prefs.focus.includes('energy'))
     assert.ok(planned.plan.includes('energy')&&planned.plan.indexOf('force')<planned.plan.indexOf('energy'))
     const saved=await train('保存安排','save')
     assert.ok(saved.execution.startable.includes('force')&&!saved.execution.startable.includes('energy'))
     const active=await train('按计划开始 · 牛顿第二定律','begin')
     assert.equal(active.active.role,'lesson')
     await page.getByText(/计时练习期间已隐藏/).waitFor()
     await page.getByLabel('你的答案',{exact:true}).fill('6')
     await page.getByLabel('你的答案',{exact:true}).scrollIntoViewIfNeeded()
     await page.screenshot({path:path.join(home,'training.png')})
     const answered=await train('提交答案','submit')
     assert.ok(answered.last.correct && !answered.last.eligible)
     assert.ok(answered.execution.startable.includes('energy'))
     console.log('PASS physics plan, prerequisite, masked lesson, numeric C1, C2 unlock')
   }
   assert.deepEqual(errors,[])
   console.log('PASS long PDF, follow-up, private quiz, replan, unrelated refusal, no page errors')
 }catch(e){
    console.error(String(e).slice(0,450))
    console.error((await panel.innerText({timeout:1500}).catch(()=>'' )).slice(0,320))
    await page.screenshot({path:path.join(home,'error.png')})
    process.exitCode=1
 }finally{await browser.close()}
}
main()
