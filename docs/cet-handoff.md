# 06-X 四六级模块复验入口

基线 8d4581be60874a459988cf4e0800042eec93b753，分支 codex/cet-quality。Codex 协助开发和测试。此前各轮记录中的通过数仅代表当轮。

| 任务 | 复验入口 | 预期 |
|---|---|---|
| C1 争议追踪 | cet-review.csv、tests/test_cet_live.py | 94 题可定位。单源离线、缓存重读、切换备用题库均不能解除历史隔离 |
| C2 分套 | cet-round2.csv、cet-round2.md、tests/test_cet_answers.py | 两套共十个合成抽检位置，拒绝串套答案，保留同套对照。误拦与漏拦见第二轮记录 |
| C3 考试 | cet-round3.md、web/tests/student-live-cet.spec.tsx | 暂存恢复、交卷去重、待核题不记错、重练保留原号。普通练习存储隔离见 tests/test_cet_isolation.py |

## 复现命令

按 docs/TEAM-START.md 安装依赖。使用 C 任务卡中的临时目录与离线环境变量，在根目录运行以下命令。

    python -m pytest tests/test_cet_questions.py tests/test_cet_answers.py tests/test_cet_live.py tests/test_cet_catalog.py tests/test_cet_isolation.py -q
    cd web
    npm run test:unit -- tests/student-cet.spec.tsx tests/student-live-cet.spec.tsx tests/student-exams.spec.tsx

本机后端 79 通过，前端 31 通过，两组最终均 0 失败、0 跳过。后端使用系统 Python 3.13 和本机 PyMuPDF，追加虚拟环境包路径。前端锁定版原生绑定加载失败，单测用临时 Vitest 3、Vite 6、jsdom 25 和 Rollup WASM。项目生产构建通过。存储隔离测试使用临时数据库，未审计线上数据。

## 不依赖外站的浏览器复验

打开四六级真题，选择原创练习、英语六级，搜索综合。打开综合练习（一），第一题选 D，标记并填写草稿，暂存后刷新。继续作答，核对标记、草稿和选项。只答第一题交卷应为 1/6。重练应保留第 2 至 6 题，依次选 C、B、B、C、A，交卷为 5/5。专项练习中的练习记录应分别保留两次成绩。另开空卷快速双击确认交卷，只增加一条 0/6 记录。

独立演示包由成员本地保留，cet-demo-guide.md 配合该包使用。仓库不含此次演示音频、真实试卷、个人答卷或截图。真实争议根因仍需原卷与独立答案来源，本人演示和 D 复验不代签。选做的语义评分未启用。
