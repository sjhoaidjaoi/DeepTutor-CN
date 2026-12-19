// Run in a local Chrome profile with no browser access to the model or credentials.
const {chromium}=require('../../../../web/node_modules/playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const home=process.env.DEEPTUTOR_HOME
const {questions,files}=JSON.parse(fs.readFileSync(path.join(home,'questions.json'),'utf8'))
const live=process.argv[3]==='live', url=process.argv[2]
const cases=JSON.parse(fs.readFileSync(path.join(__dirname,'cases.json'),'utf8'))
if(questions.length===6)questions.push(...cases.long)
assert.deepEqual(questions.slice(6),cases.long)
assert.equal(url,'http://127.0.0.1:18972/learning/practice')

async function main(){
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
 const ctx=await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:1500}})
 await ctx.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
 const page=await ctx.newPage(), errors=[], entries=[]
 const samples=cases.answers
 await page.addInitScript(()=>{
   const original=window.fetch.bind(window)
   window.fetch=async (...args)=>{
     const start=performance.now()
     const response=await original(...args)
     if(!response.url.includes('/lesson/stream')||!response.ok)return response
     const times=window.lessonTimes=[]
     const trace=window.lessonTrace=[]
     const renders=window.lessonRenders=[]
     const observer=new MutationObserver(()=>{
       const text=document.querySelector('[data-live-text]')?.textContent
       if(text && renders.at(-1)?.[1]!==text.length)renders.push([Math.round(performance.now()-start),text.length])
     })
     observer.observe(document.body,{subtree:true,childList:true,characterData:true})
     window.disconnectObserver=()=>observer.disconnect()
     let pending=''
     const decoder=new TextDecoder()
     const body=response.body.pipeThrough(new TransformStream({transform(chunk,out){
       pending+=decoder.decode(chunk,{stream:true})
       const lines=pending.split('\n\n')
       pending=lines.pop()
       for(const l of lines)if(l.startsWith('data: ')){ const f=JSON.parse(l.slice(6));trace.push(f);times.push([f.type,Math.round(performance.now()-start)]) }
       out.enqueue(chunk)
     }}))
     return new Response(body,{headers:response.headers,status:response.status})
   }
 })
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
   await page.evaluate(()=>{window.lessonTrace=[]})
   const waiting=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/lesson/stream'),{timeout:180000})
   await btn('开始学习').click()
   const r=await waiting
   assert.equal(r.status(),200)
   await page.waitForFunction(()=>['final','error'].includes(window.lessonTrace.at(-1)?.type),null,{timeout:180000})
   const frames=await page.evaluate(()=>window.lessonTrace)
   assert.equal(frames[0].type,'start',JSON.stringify(frames.at(-1)).slice(0,90))
   assert.equal(frames.at(-1).type,'final')
   assert.ok(frames.slice(0,-1).every(f=>!f.task?.lesson))
   const row=frames.at(-1).task
   if(row.state==='ready'){
     if(!live || !row.mission?.progressive)assert.equal(frames.filter(f=>f.type==='content')[0].text,row.lesson)
     if(row.mission?.progressive){
       const chars=frames.filter(f=>f.type==='delta').map(f=>f.text)
       assert.ok(chars.every(c=>[...c].length===1))
       if(row.model)assert.equal(chars.join('').trim(),row.lesson)
     }
     await panel.getByText(row.lesson,{exact:true}).first().waitFor()
   }
   await page.evaluate(()=>window.disconnectObserver?.())
   return row
 }
 async function explore(){
   const go=async route=>page.goto(new URL(route,url).href,{waitUntil:'domcontentloaded'})
   for(const route of ['/learning','/knowledge-bases','/chat']){
     await go(route)
     await page.getByRole('button',{name:'课程助教',exact:true}).first().click()
     await panel.waitFor()
     await panel.getByText(/没有找到支持这个问题/).waitFor()
     await panel.getByLabel('检索范围').locator('option').filter({hasText:files[2]}).first().waitFor({state:'attached'})
     await page.getByRole('dialog',{name:'课程助教'}).screenshot({path:path.join(home,route.slice(1)+'.png')})
     await page.keyboard.press('Escape')
     await panel.waitFor({state:'hidden'})
     console.log('DESK',route)
   }
   const input=page.locator('textarea:visible,[contenteditable=true]:visible').first()
   await input.fill('想知道栈的入栈和出栈分别操作哪一端？')
   await page.getByRole('button',{name:'把草稿带入课程提问'}).click()
   await panel.getByText(/已带入聊天草稿/).waitFor()
   const upload=page.waitForResponse(r=>r.url().includes('/materials?')&&r.request().method()==='POST')
   await panel.locator('input[type=file]').setInputFiles(path.resolve('.pytest_tmp/cn06m/stack.md'))
   assert.equal((await upload).status(),200)
   await panel.getByLabel('检索范围').locator('option').filter({hasText:'stack.md'}).first().waitFor({state:'attached'})
   const draft=await panel.getByLabel('向课程提问').inputValue()
   assert.match(draft,/栈的入栈/)
   const row=await ask(draft)
   assert.equal(row.state,'ready')
   assert.ok(row.sources.some(s=>s.filename.endsWith('stack.md')&&s.quote.includes('栈顶')))
   assert.equal(row.model,false)
   assert.match(row.lesson,/栈顶/)
   assert.ok(row.plan.some(p=>p.title.includes('栈顶')))
   await panel.screenshot({path:path.join(home,'book.png')})
   await go('/learning')
   await page.getByRole('button',{name:'课程助教',exact:true}).first().click()
   await panel.getByText(row.lesson,{exact:true}).first().waitFor()
   console.log('PASS chat draft, real Markdown and shared lesson across pages')
   const option=page.locator('option').filter({hasText:'CN-Study-'}).first()
   const name=(await option.textContent()).match(/CN-Study-[a-f0-9]{32}/)[0]
   await go('/knowledge-bases/'+encodeURIComponent(name))
   await page.getByRole('button',{name:'从此知识库关联课程'}).click()
   await panel.waitFor()
   await page.locator('select option:checked').filter({hasText:name}).first().waitFor({state:'attached'})
   await panel.getByText(row.lesson,{exact:true}).first().waitFor()
   console.log('PASS active knowledge base selected in course, same lesson')
   await btn('结束本次学习').click()
   await panel.getByLabel('向课程提问').waitFor()
   const adding=page.waitForResponse(r=>r.url().includes('/materials?')&&r.request().method()==='POST')
   await panel.locator('input[type=file]').setInputFiles({name:'版本比对.md',mimeType:'text/markdown',
      buffer:Buffer.from('栈遵循先进先出，入栈和出栈均在栈顶。\n栈遵循后进先出，入栈和出栈均在栈顶。')})
   assert.equal((await adding).status(),200)
   await panel.getByLabel('检索范围').locator('option').filter({hasText:'版本比对.md'}).first().waitFor({state:'attached'})
   const conflict=await ask('栈遵循什么规则？')
   assert.equal(conflict.state,'clarify')
   await panel.getByText(/两段资料的结论不一致/).waitFor()
   await panel.screenshot({path:path.join(home,'clarify.png')})
   console.log('PASS contradiction leads to clarification')
 }
 try {
   await open()
   for(let i=0;i<9;i++){
     if(i===0 || i===4 || i===5){
       const filename=files[i?i-3:0]
       const upload=page.waitForResponse(r=>r.url().includes('/materials?')&&r.request().method()==='POST')
       await panel.locator('input[type=file]').setInputFiles(path.join(home,filename))
       const uploaded=await upload
       assert.equal(uploaded.status(),200)
       assert.equal((await uploaded.json()).added,i?1:144)
       await panel.getByLabel('检索范围').locator('option').filter({hasText:filename}).first().waitFor({state:'attached'})
     }
     if(i>0 && i<=3){
       await btn('接着问').click()
       assert.ok(await panel.getByRole('checkbox',{name:/追问上一个/}).isChecked())
     }
     if(i>=6){
       const range=panel.getByLabel('检索范围')
       const value=i===6?'':await range.locator('option').filter({hasText:files[i-6]}).first().getAttribute('value')
       await range.selectOption(value)
     }
     if(live){
       assert.ok(!(await cloud.isChecked()))
       await cloud.check()
     }else assert.equal(await cloud.count(),0)
     const start=Date.now()
     const row=await ask(questions[i])
     const record={index:i,elapsed:Date.now()-start,frames:await page.evaluate(()=>window.lessonTimes),renders:await page.evaluate(()=>window.lessonRenders),parts:row.mission?.parts.map(x=>x.ref),parallel:row.mission?.parallel,goal:row.goal,focus:row.focus,
                   vector:row.vector,model:row.model,fallback:row.fallback,state:row.state,turns:row.turns?.length,mode:row.mode,
                   route:row.route,reason:row.reason,ms:row.log.map(s=>s.elapsed_ms),pages:row.sources?.map(s=>s.page),steps:row.steps?.length}
     entries.push(record)
     const save=()=>fs.writeFileSync(path.join(home,'browser.json'),JSON.stringify(entries,null,2))
     save()
     console.log('QUESTION',JSON.stringify({...record,frames:record.frames.length,renders:record.renders.length}))
     if(live && row.state==='missing')continue
     assert.equal(row.state,'ready')
     assert.equal(row.log.length,5)
     assert.equal(row.plan.reduce((n,r)=>n+r.minutes,0),14)
     if(!i)assert.deepEqual(row.sources.map(s=>s.page).sort((a,b)=>a-b),[2,141])
     if(i===1)assert.equal(row.previous_question,questions[0])
     if(!live && i<6)assert.equal(row.goal,['calculus','calculus','calculus','calculus','linear','physics'][i])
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
     if(i<=3)assert.equal(row.turns.length,i)
     if(i<3)continue
     if(i>=6){
       assert.equal(row.mission.parts.length,4)
       assert.ok(row.mission.parts.every(p=>p.ref>0 && p.ref<=row.sources.length))
       assert.equal(row.steps.length,4)
       await panel.screenshot({path:path.join(home,'long-'+(i-5)+'.png')})
       const pending=read()
       await btn('结束本次学习').click()
       assert.equal((await (await pending).json()).state,'cancelled')
       await panel.getByLabel('向课程提问').waitFor()
       continue
     }
     if(i===3)await panel.screenshot({path:path.join(home,'thread.png')})
     const h=read()
     await btn('主观题练习').click()
     const hidden=await (await h).json()
     assert.equal(hidden.state,'answer')
     for(const key of ['answer','blank','lesson','sources','steps','quote','pitfall','plan','turns','feedback','rubric'])
       assert.ok(!(key in hidden))
     const submit=async text=>{
        await panel.getByLabel('写下你的解题过程').fill(text)
        const consent=panel.getByRole('checkbox',{name:/仅批改本次答卷/})
        if(live){
          assert.ok(!await consent.isChecked())
          await consent.check()
        }else assert.equal(await consent.count(),0)
        const pending=read(), stamp=Date.now()
        await btn('提交批改').click()
        const row=await (await pending).json()
        assert.ok(row.feedback)
        ;(record.grades??=[]).push({method:row.feedback.method||'local',level:row.feedback.level,score:row.feedback.score,items:row.feedback.items?.map(x=>[x.label,x.state||x.met]),elapsed:Date.now()-stamp})
        save()
        console.log('GRADE',JSON.stringify(record.grades.at(-1)))
        return row
     }
     if(i===3){
        await open()
        await panel.getByText(hidden.prompt,{exact:true}).waitFor()
     }
     const slot=(i-3)*2
     let graded=await submit(samples[slot])
     if(!live)assert.equal(graded.feedback.level,cases.levels[slot])
     await panel.screenshot({path:path.join(home,'attempt-'+(i-2)+'.png')})
     if(graded.feedback.level!=='pass'){
       const pending=read()
       await btn('再订正一次').click()
       const revision=await (await pending).json()
       assert.equal(revision.state,'answer')
       assert.ok(!revision.feedback && !revision.answer && !revision.quote)
       await panel.getByLabel('写下你的解题过程').waitFor()
       assert.equal(await panel.getByText('参考思路').count(),0)
       graded=await submit(samples[slot+1])
       assert.equal(graded.feedback.round,2)
       if(!live)assert.equal(graded.feedback.level,'pass')
     }
     record.feedback=graded.feedback.level
     assert.equal(graded.plan.reduce((n,r)=>n+r.minutes,0),14)
     record.graded=graded.correct
     save()
     if(i===5){
       await panel.getByText('参考思路',{exact:true}).click()
       await panel.screenshot({path:path.join(home,'revision.png')})
     }
   }
   assert.equal(entries.length,9)
   await panel.getByLabel('检索范围').selectOption('')
   if(live)assert.ok(!(await cloud.isChecked()))
   const unrelated=await ask('火星表面岩石样本含氧比例多少？')
   assert.equal(unrelated.state,'missing')
   if(!live){
     const incomplete=await ask('（1）求导时如何使用链式法则？（2）介绍矩阵乘法规则？（3）如何检测深海的硫化氢含量？')
     assert.equal(incomplete.state,'missing')
     assert.deepEqual(incomplete.mission.missing,[3])
     await panel.getByText(/请补充第 3 问的教材依据/).waitFor()
     await panel.screenshot({path:path.join(home,'gap.png')})
     await explore()
     const pre=await ask('先测后讲，链式法则怎么用？')
     assert.equal(pre.state,'answer')
     assert.equal(pre.log[1].role,'practice')
     assert.ok(!pre.lesson&&!pre.quote)
     const pending=read()
     await btn('查看提示').click()
     assert.equal((await (await pending).json()).helped,true)
     await panel.getByText(/提示 · 先想想/).waitFor()
     await panel.screenshot({path:path.join(home,'hint.png')})
     console.log('PASS practice before teaching, hint only')
   }
   assert.deepEqual(errors,[])
   console.log('PASS nine tasks, private grading, long answers, refusal, no page errors')
 }catch(e){
    console.error(String(e).slice(0,450))
    console.error((await panel.innerText({timeout:1500}).catch(()=>'' )).slice(0,320))
    await page.screenshot({path:path.join(home,'error.png')})
    process.exitCode=1
 }finally{await browser.close()}
}
main()
