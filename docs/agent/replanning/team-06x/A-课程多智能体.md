# A · 课程多智能体教学与教材定位

建议由组长负责，适合熟悉 Python、检索和现有项目的成员。个人分支 `codex/course-evidence`。由 B 复验你的代码，你负责复验 D。负责人和评审人均须由真实成员确认。

[小组分工及九项人工检查](README.md) · [安装与启动](../../../TEAM-START.md) · [贡献与复验记录](个人贡献与交叉验收.md)

开工前在独立副本用 `git rev-parse HEAD` 记录完整提交号，按小组说明确认 06-X 文件齐全，再创建上方个人分支。每项保留修改前的复现步骤、自己的设计选择、代码差异、实测结果和同伴反馈。

## 当前缺口

协作问答已经能讲解、检索资料、跨课自测和给出时间分配。team.py 的 _schedule 在无法匹配具体目标时仍会给出“回忆教材要点并自测”。此前人工体验中，程序设计任务缺少二分查找的具体练习动作。06-X 启动器关闭云端模型，不能把离线效果当作云端能力。

## 文件范围

后端主要改 deeptutor/services/cn_study/ 下的 team.py、precision.py，必要时扩展 disciplines.py 的匹配逻辑。前端改 web/components/learning/practice/CourseTeam.tsx 或新增同目录组件。只读 B 的训练目标、证据和规划函数。

## 三项可独立派发的工作

### A1　教材定位与反例

先请 D 留出两道未见题。另写两份短合成讲义，包含有序查找和栈。复现泛化建议、跨课同名文件和缺前提问题。为命中结果保留课程、材料标识、版本或引用位置，并区分证据不足。

**验收时需证明**　提供复现输入和修复前后对照。相同文件名不能串课，缺依据不编造页码。

### A2　让每步复习建议能执行

把确有材料支持的知识点、操作和依据显示到协作计划行。支持二分的有序前提、区间缩小及栈的出栈条件。无法映射时提示补资料，保留原任务预算和取消机制。

**验收时需证明**　选两门课做 20 分钟计划，可看到具体任务、课名、依据和分钟数。总时长不超预算，不预设固定的分钟分配。

### A3　同伴盲测与课程交接

与 B 沿用现有课程标识和目标标识，验证选中正确课程后带入限时规划。用 D 留出的样本复查，并记录失败或回退。

**验收时需证明**　有依据、证据不足两类至少各验一例。跨课不转移成绩，B 可从干净副本复现并留下评审。

## 独立开发样例与交付物

- 在两门课分别导入同名的“讲义.md”。第一份写“二分查找依赖有序序列，比较中点后缩小区间”。第二份写“栈遵守后进先出原则，非空才允许出栈”。先问两个前提，再删除第二份中的出栈条件重测。验证缺失条件时不拿第一份补齐。
- 对照 `_schedule` 的 `plan` 行与 `sources`，至少保留 `course_id`、`title`、`minutes` 和可回查的依据。不要按文件名关联。给 B 一组脱敏的课程、目标、分钟数示例，保留课程切换由本人确认。
- 交付两次计划对照、一次跨课反例、证据定位的自动化断言以及 B 能独立复现的步骤。D 的未见题由 D 在复验时再提供，未收到就写未测。

## 建议复验

依照[启动说明](../../../TEAM-START.md)装好依赖。以下为从项目根目录执行的已有回归测试，尚未覆盖这次新增功能。每次用新 PowerShell 窗口，补一条正常流程和一条异常流程的自动化断言，将新增测试路径加入对应命令。分别记录两端的成功、失败和跳过数。

~~~powershell
$env:PYTHONUTF8='1'
$env:DEEPTUTOR_MODEL_RUNTIME_MODE='offline_test'
$env:CAMPUS_MODEL_STOP='1'
$env:DEEPTUTOR_HOME=(New-Item -ItemType Directory -Force (".pytest_tmp/team-a-" + [guid]::NewGuid())).FullName
$env:TEMP=$env:DEEPTUTOR_HOME
$env:TMP=$env:DEEPTUTOR_HOME
.\.venv\Scripts\python.exe -m pytest tests/cn_study/test_team.py tests/cn_study/test_precision_s.py tests/cn_study/test_learning_t.py -q
Push-Location web
npm run test:unit -- tests/course-team.spec.tsx tests/course-recall.spec.tsx
Pop-Location
~~~

**本人演示**　从首页同时选择两门课，提出学习需求，展示可点击的证据和具体复习动作。再换一份缺前提的讲义，展示如何说明证据不足。

**有余力再做**　做同题重复回放表，区分本地检索耗时、首字耗时和完整回答耗时。真实模型和费用另行审批，离线结果不作线上性能结论。

## 可复制给自己 Codex 的提示词

~~~text
我负责 DeepTutor-CN 四人小组的 A 模块“课程多智能体教学与教材定位”。先阅读 docs/TEAM-START.md、docs/agent/replanning/team-06x/README.md 和同目录的 A-课程多智能体.md，核对组长确认的共同基线和我的独立分支。读取本卡列出的代码和测试，先给出复现方法、改动计划和验收标准。若缺少 06-X 文件，报告基线不一致，不在旧版本重复搭建。
本次范围为 A1 教材定位与反例、A2 让每步复习建议能执行、A3 同伴盲测与课程交接。按任务卡顺序逐项复现、实现、测试，保留改前证据。仅用自编材料离线验证，需真人或外部材料的部分标注待核。后端主要改 deeptutor/services/cn_study/ 下的 team.py、precision.py，必要时扩展 disciplines.py 的匹配逻辑。前端改 web/components/learning/practice/CourseTeam.tsx 或新增同目录组件。只读 B 的训练目标、证据和规划函数。
如需要其他成员修改共享文件，给出最小接口建议和离线样例，先做自己能验证的部分。完成后列出修改、测试结果、未通过项、复验步骤及需我本人判断的问题，停下等我检查。我会亲自复现和讲解。不要代替本人签收或编造评审，不调用外部模型、不上传个人资料、不代发消息、不推送、不部署。
~~~
