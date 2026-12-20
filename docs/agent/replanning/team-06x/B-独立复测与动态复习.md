# B · 独立复测与动态复习（C1 / C2）

建议由擅长数据结构、算法、状态管理和测试的人负责。个人分支 `codex/retest-review`。由 C 复验你的代码，你负责复验 A。负责人和评审人均须由真实成员确认。

[小组分工及九项人工检查](README.md) · [安装与启动](../../../TEAM-START.md) · [贡献与复验记录](个人贡献与交叉验收.md)

开工前在独立副本用 `git rev-parse HEAD` 记录完整提交号，按小组说明确认 06-X 文件齐全，再创建上方个人分支。每项保留修改前的复现步骤、自己的设计选择、代码差异、实测结果和同伴反馈。

## 当前缺口

已有复测间隔、提示记录、计时、暂停和重排。程序演算不等于人工审题，24 个题位仍无独立人工签收，training.py 中 REVIEWED_ITEMS 为空。一次 24 小时实钟验证已完成，样本仍待审，不能作为真人掌握证明。学生还需要看懂哪一步改变了计划。

## 文件范围

后端改 deeptutor/services/cn_study/ 中的 evidence.py、training.py、execution.py，确有需要再改 planner.py。前端改 web/components/learning/practice/ 下的 C1Evidence.tsx、C2Execution.tsx。不要改盲审材料、题库白名单、计时门槛或过往答卷。

## 三项可独立派发的工作

### B1　独立复测资格说明

将现有判据整理为学生可读的原因和下一步。区分使用提示、等待间隔、题目版本待审、来源失效和真正通过。增加脱敏汇总，不把封存题内容给学生。

**验收时需证明**　同一道题在无提示、看过答案、版本变化、撤审四种条件下分别测试。不因补审追认旧成绩。

### B2　动态规划调整对照

在可用时间缩短、答错或跳过时，让学生看到重排前后保留、顺延或取消的任务和原因。复用已有求解器，优先实现只读对照，不重写算法。

**验收时需证明**　演示 20 分钟缩至 10 分钟。已完成项不重复，剩余时长不超预算，未满足先修条件的任务不能提前。

### B3　联调与复测回归

接收 A 的课程和目标，测刷新恢复、跨课、暂停续做及重复提交。按可核实的汇总登记待审及已收数量，专业复核交负责人另行安排。

**验收时需证明**　交付回归结果、两次计划差异、实际回收数。尚未收到的人工意见保持待审。代码完成和 24 题学术签收分别验收。

## 独立开发样例与交付物

- 用合成事件分别模拟已看提示、间隔不足、开题时未获审核、来源丢失、独立通过。比较 `evidence.project` 投影出的理由与页面提示，验证更换课程或撤审后不会借用旧结果。合成时钟用例只说明逻辑，禁止改系统时间或生产审核表。
- 在本地构造一个含先修关系的计划，先完成一项，再将预算从 20 分钟缩至 10 分钟。保存前后任务标识、分钟数、去留原因。用 A 的课程标识和 C 的待核结果做负例，未收到联调数据时可先用自编样例。
- 交付状态判定表、重排对照和一次刷新恢复记录。C 仅复验软件逻辑。题库专业复审由负责人另行安排，两名未参与命题的合格真人独立判断。未获得材料时只记录“待审核”，不得将专业签收设成代码开工条件。

## 建议复验

依照[启动说明](../../../TEAM-START.md)装好依赖。以下为从项目根目录执行的已有回归测试，尚未覆盖这次新增功能。每次用新 PowerShell 窗口，补一条正常流程和一条异常流程的自动化断言，将新增测试路径加入对应命令。分别记录两端的成功、失败和跳过数。

~~~powershell
$env:PYTHONUTF8='1'
$env:DEEPTUTOR_MODEL_RUNTIME_MODE='offline_test'
$env:CAMPUS_MODEL_STOP='1'
$env:DEEPTUTOR_HOME=(New-Item -ItemType Directory -Force (".pytest_tmp/team-b-" + [guid]::NewGuid())).FullName
$env:TEMP=$env:DEEPTUTOR_HOME
$env:TMP=$env:DEEPTUTOR_HOME
.\.venv\Scripts\python.exe -m pytest tests/cn_study/test_courses.py tests/cn_study/test_c2.py -q
Push-Location web
npm run test:unit -- tests/practice-workflow.spec.tsx tests/course-integration.spec.tsx
Pop-Location
~~~

**本人演示**　用过提示后答对，展示为何不能直接记为掌握。缩短学习预算，解释重新安排的任务，再刷新验证之前的进度还在。

**有余力再做**　安排等时长的离线对照实验，比较动态规划与简单顺序方案的预算违例、先修违例和目标覆盖。不得凭合成数据宣称真实提分。

## 可复制给自己 Codex 的提示词

~~~text
我负责 DeepTutor-CN 四人小组的 B 模块“独立复测与动态复习（C1 / C2）”。先阅读 docs/TEAM-START.md、docs/agent/replanning/team-06x/README.md 和同目录的 B-独立复测与动态复习.md，核对组长确认的共同基线和我的独立分支。读取本卡列出的代码和测试，先给出复现方法、改动计划和验收标准。若缺少 06-X 文件，报告基线不一致，不在旧版本重复搭建。
本次范围为 B1 独立复测资格说明、B2 动态规划调整对照、B3 联调与复测回归。按任务卡顺序逐项复现、实现、测试，保留改前证据。仅用自编材料离线验证，需真人或外部材料的部分标注待核。后端改 deeptutor/services/cn_study/ 中的 evidence.py、training.py、execution.py，确有需要再改 planner.py。前端改 web/components/learning/practice/ 下的 C1Evidence.tsx、C2Execution.tsx。不要改盲审材料、题库白名单、计时门槛或过往答卷。
如需要其他成员修改共享文件，给出最小接口建议和离线样例，先做自己能验证的部分。完成后列出修改、测试结果、未通过项、复验步骤及需我本人判断的问题，停下等我检查。我会亲自复现和讲解。不要代替本人签收或编造评审，不调用外部模型、不上传个人资料、不代发消息、不推送、不部署。
~~~
