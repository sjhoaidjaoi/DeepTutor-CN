# D · 竞赛发现与个人课表联动

建议由擅长 TypeScript、交互、数据同步或时间处理的人负责。个人分支 `codex/contest-calendar`。由 A 复验你的代码，你负责复验 C。负责人和评审人均须由真实成员确认。

[小组分工及九项人工检查](README.md) · [安装与启动](../../../TEAM-START.md) · [贡献与复验记录](个人贡献与交叉验收.md)

开工前在独立副本用 `git rev-parse HEAD` 记录完整提交号，按小组说明确认 06-X 文件齐全，再创建上方个人分支。每项保留修改前的复现步骤、自己的设计选择、代码差异、实测结果和同伴反馈。

## 当前缺口

已接 9 个公开页面，验收时有 11 项真实赛事及赛道。已有搜索、收藏、站内消息、报名入口、组队招募和 ICS 文件导出。导出的日历不会随公告改期自动同步。站内课表仍独立。RoboMaster 为人工快照，码蹄杯官网有过连接不稳。

## 文件范围

后端改 deeptutor/services/cn_study/contest_live.py 和相应测试。前端改 web/components/student/contests/、agenda.ts、Schedule.tsx。复用现有 schedule 分区，扩充类型需兼容旧记录。课表写入由本模块负责，不触碰 B 的 C2 计分和求解器。

## 三项可独立派发的工作

### D1　报名截止加入站内课表

在赛事详情点击加入课表，预览时间、冲突、原公告和官方报名路径。由用户确认后创建。只给日期的公告不伪造精确时刻。

**验收时需证明**　同一比赛同一赛道连点两次只产生一条。能区分报名截止和开赛日，不混用校内截止与全国截止。

### D2　改期与失败处理

用合成公告模拟改期、撤回与抓取失败。对比原时间和新时间，提供更新或保留。对已被学生改过的条目先提示，来源临时离线保留最后成功版本。

**验收时需证明**　改期后只更新对应日程，拒绝后不覆盖。已失效的报名入口有明示，未知状态不冒充可报名。

### D3　站内提醒与窄屏验收

核对收藏、站内消息、日历导出和跨工作区隔离。请 A 能从本机按同一脚本复现，并给 A 准备两道未见的课程提问。

**验收时需证明**　用真实赛事的公开快照核对官方报名路径，再用合成改期回放验证更新。390 像素宽度无横向溢出，不报名、不发外部消息。

## 独立开发样例与交付物

- 读取 `contest_seed.json` 中一条记录，区分 `deadline`、`date`、`url`、`register`。快照可演示链接指向，现场是否可报名需另核。用 `contest_live.refresh` 的 `loader` 参数替换网络，依次回放原公告、改期、撤回和断网。
- 自编甲、乙两个赛道，甲从 18 日 18 时改至 20 日 18 时，乙仅标截止日期。用工作区与赛事赛道的稳定标识去重，拒绝改期后再次刷新。检查跨工作区无写入，旧版 `EventRow` 仍可读取，全天截止不偷偷补成午夜。
- 交付来源字段映射、改期前后课表、390 像素窄屏复验记录和可供 A 重放的样例。将一次抓取失败的模拟输入交给 C 复验。

## 建议复验

依照[启动说明](../../../TEAM-START.md)装好依赖。以下为从项目根目录执行的已有回归测试，尚未覆盖这次新增功能。每次用新 PowerShell 窗口，补一条正常流程和一条异常流程的自动化断言，将新增测试路径加入对应命令。分别记录两端的成功、失败和跳过数。

~~~powershell
$env:PYTHONUTF8='1'
$env:DEEPTUTOR_MODEL_RUNTIME_MODE='offline_test'
$env:CAMPUS_MODEL_STOP='1'
$env:DEEPTUTOR_HOME=(New-Item -ItemType Directory -Force (".pytest_tmp/team-d-" + [guid]::NewGuid())).FullName
$env:TEMP=$env:DEEPTUTOR_HOME
$env:TMP=$env:DEEPTUTOR_HOME
.\.venv\Scripts\python.exe -m pytest tests/test_contest_live.py tests/test_student_feeds.py tests/test_student_api.py -q
Push-Location web
npm run test:unit -- tests/student-contests-ui.spec.tsx tests/student-contests.spec.tsx tests/student-core.spec.tsx
Pop-Location
~~~

**本人演示**　从竞赛发现收藏比赛，加入课表，再用本地公告回放一次截止日变化。展示更新、保留和去重，最后核对来源与报名平台。

**有余力再做**　补充组队招募的角色、名额和招满状态。优先完成改期联动，不临时搭建跨校社区或收集私密联系方式。

## 可复制给自己 Codex 的提示词

~~~text
我负责 DeepTutor-CN 四人小组的 D 模块“竞赛发现与个人课表联动”。先阅读 docs/TEAM-START.md、docs/agent/replanning/team-06x/README.md 和同目录的 D-竞赛与课表联动.md，核对组长确认的共同基线和我的独立分支。读取本卡列出的代码和测试，先给出复现方法、改动计划和验收标准。若缺少 06-X 文件，报告基线不一致，不在旧版本重复搭建。
本次范围为 D1 报名截止加入站内课表、D2 改期与失败处理、D3 站内提醒与窄屏验收。按任务卡顺序逐项复现、实现、测试，保留改前证据。仅用自编材料离线验证，需真人或外部材料的部分标注待核。后端改 deeptutor/services/cn_study/contest_live.py 和相应测试。前端改 web/components/student/contests/、agenda.ts、Schedule.tsx。复用现有 schedule 分区，扩充类型需兼容旧记录。课表写入由本模块负责，不触碰 B 的 C2 计分和求解器。
如需要其他成员修改共享文件，给出最小接口建议和离线样例，先做自己能验证的部分。完成后列出修改、测试结果、未通过项、复验步骤及需我本人判断的问题，停下等我检查。我会亲自复现和讲解。不要代替本人签收或编造评审，不调用外部模型、不上传个人资料、不代发消息、不推送、不部署。
~~~
