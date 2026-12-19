const { chromium }=require('../../../../web/node_modules/playwright')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const url=process.argv[2]
assert.equal(url,'http://127.0.0.1:19032/learning/practice')
assert.equal(process.env.DEEPTUTOR_MODEL_RUNTIME_MODE,'offline_test')
assert.equal(process.env.CAMPUS_MODEL_STOP,'1')
const out=name=>path.join(process.env.DEEPTUTOR_HOME,name)
async function verify(){
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
 const context=await browser.newContext({locale:'zh-CN',viewport:{width:1440,height:1500}})
 await context.route('**/*',r=>new URL(r.request().url()).hostname==='127.0.0.1'?r.continue():r.abort())
 const page=await context.newPage()
 const errors=[],summary={}
 page.on('pageerror',ex=>errors.push(ex.message))
 page.setDefaultTimeout(20000)
 const click=async label=>page.getByRole('button',{name:label,exact:true}).first().click()
 const team=page.getByRole('region',{name:'协作学习方案'})
 const lesson=page.getByRole('region',{name:'教材问答与自测'})
 try{
    await page.goto(url,{waitUntil:'domcontentloaded'})
    await click('课程资料与复习')
    const chooser=page.waitForEvent('filechooser')
    await click('上传课程资料')
    const uploaded=page.waitForResponse(r=>r.url().includes('/materials?')&&r.request().method()==='POST')
    const file=await chooser
    await file.setFiles({name:'运营管理课堂案例.md',mimeType:'text/markdown',
        buffer:Buffer.from('# 采购规则\n若库存短缺，则需要补货。\n若需要补货，则启动采购。\n若启动采购，则生成订单。')})
    const response=await uploaded
    assert.equal(response.status(),200)
    const material=await response.json()
    assert.ok(material.added>0)
    summary.added=material.added
    await lesson.getByText(/已解析/).first().waitFor()
    await click('协作学习')
    const question=team.getByLabel('学习目标')
    await question.fill('已知库存短缺，能否推出生成订单？')
    await click('生成学习方案')
    await team.getByText(/库存短缺 → 需要补货 → 启动采购 → 生成订单/).first().waitFor()
    await team.getByText(/查看教材依据/).click()
    assert.ok(await team.locator('blockquote').count()>=3)
    await team.screenshot({path:out('chain.png'),animations:'disabled'})
    assert.equal(await team.getByText(/模型与本机核对通过/).count(),0,"offline label")
    assert.ok(await team.getByText(/本机已核对推理依据/).isVisible())
    const planRow=team.locator('p').filter({hasText:/^大学课程自习 · 20 分钟 ·/})
    assert.equal(await planRow.count(),1,"one study allocation")
    assert.doesNotMatch(await planRow.innerText(),/链式法则/)
    assert.match(await planRow.innerText(),/回忆教材要点并自测/)
    assert.equal(await team.getByText('带入本课限时规划').count(),0,"no unrelated goal")
    summary.steps=3
    await question.fill('已知生成订单，能否推出库存短缺？')
    await click('生成学习方案')
    await team.getByText(/仅凭现有教材不能推出/).waitFor()
    summary.reverseBlocked=true
    await team.screenshot({path:out('reverse.png'),animations:'disabled'})
    await lesson.getByLabel('向课程提问').fill('请解释链式法则')
    await click('开始学习')
    await click('合上讲义，自测一道')
    await lesson.getByLabel('填写原文中的词').fill('模拟未匹配答案')
    await click('核对答案')
    await lesson.getByText(/建议再看一次原文/).first().waitFor()
    await lesson.screenshot({path:out('lesson.png'),animations:'disabled'})
    await click('带入独立复测与限时规划')
    await page.waitForFunction(()=>Array.from(document.querySelectorAll('select')).some(x=>x.value==='calculus'))
    summary.lesson='local-feedback'
    summary.goal='calculus'
    assert.deepEqual(errors,[])
    fs.writeFileSync(out('student.json'),JSON.stringify({summary,errors},null,2))
    console.log('PASS offline: upload, proof, reverse guard, textbook lesson, feedback, C2 handoff')
 }catch(e){
    console.error(String(e).slice(0,480))
    await page.screenshot({path:out('diagnostic.png')})
    process.exitCode=1
 }finally{await browser.close()}
}
verify()
