# D 模块竞赛课表复验

开发起点为 `9cd131e3bf9f148516da46fe1c2d3fb75a2365d5`，包含任务书所列的 06-X 基线 `8d4581be60874a459988cf4e0800042eec93b753`。改动前可在「竞赛 → 查看详情」看到报名截止和「导出日历」。在「课表」只能手动添加课程、作业、考试和复习，竞赛公告改期也没有课表确认入口。

## 来源字段

| 字段 | 页面和课表用途 |
| --- | --- |
| `id` | 目录里每届、每赛道的稳定编号。课表在当前工作区按这个编号去重。 |
| `deadline` | 报名截止。带时区的时刻按浏览器本地时间显示。纯日期原样保存，导出为 `VALUE=DATE`。 |
| `deadlineScope` | 来源明确时标为全国或校内。未提供时提示核对公告。 |
| `date` | 比赛日期。显示在赛事详情，也可单独导出。 |
| `url`、`register` | 分别用于原公告和官方报名平台。软件创新大赛公开快照的公告来自西安交通大学软件学院，报名平台为 `www.swcontest.com.cn`。 |
| `registrationStatus` | 记录来源明确发布的撤回或入口不可用信息。缺少有效信息时沿用快照并提示核实。 |

## 离线复验

```powershell
$env:DEEPTUTOR_MODEL_RUNTIME_MODE = 'offline_test'
$env:CAMPUS_MODEL_STOP = '1'
$env:DEEPTUTOR_HOME = (New-Item -ItemType Directory -Force ('.pytest_tmp/team-d-' + [guid]::NewGuid())).FullName
.\.venv\Scripts\python.exe -m pytest tests/test_contest_live.py tests/test_student_feeds.py tests/test_student_api.py tests/test_student_store.py -q
```

`test_replay_track_changes_withdrawal_and_recovery` 内含可单独给 C 复验的 `unavailable` 加载器。在原公告和改期之后触发此加载器，预期目录保留已知时间，来源状态变为离线。模拟入口失效、撤回和恢复后核对同一赛道，另一赛道的纯日期记录应保持一致。

在 `web` 目录运行前端单测并启动本地开发服务，在另一个 PowerShell 窗口运行 Chrome 回放。需要本机有 Chrome，可通过 `CONTEST_CALENDAR_EVIDENCE` 指定截图目录。

```powershell
npm run test:unit -- tests/student-contests-ui.spec.tsx tests/student-contests.spec.tsx tests/student-core.spec.tsx
npm run typecheck
npm run dev -- --hostname 127.0.0.1 --port 19140
```

```powershell
node tests/e2e/student-contest-calendar.cjs
```

Chrome 脚本打开真实学生中心页面，拦截接口并回放两条合成赛道。它会核对 390 像素下的横向滚动范围、公开快照的公告和平台链接、收藏、站内消息、导出文件以及跨工作区请求。服务器端工作区隔离由 `test_linked_deadline_stays_in_its_workspace` 使用真实学生 API 验证。

本次后端 67 项通过，前端学生中心 61 项通过，均无失败或跳过。390 像素 Chrome 离线回放通过。

| 回放节点 | 甲赛道（全国） | 乙赛道（校内） |
| --- | --- | --- |
| 确认加入 | 1 月 18 日 18:00，同一确认连点仍为一条，预览列出冲突课程 | 1 月 18 日，仅日期 |
| 手动调整，保留首轮改期 | 手动改到 1 月 19 日 17:00。收到 1 月 20 日 18:00 的公告后保留，刷新仍为手动时间 | 1 月 18 日，仅日期 |
| 接受下一轮改期 | 1 月 21 日 18:00，离线后仍保留 | 1 月 18 日，仅日期 |
| 确认撤回 | 1 月 21 日 18:00 | 移除该赛道的课表条目 |

独立复验由团队成员填写。公开快照验证报名路径，平台当前是否受理以当届公告为准。

## 给 A 的两道课程题

1. 一张选课表的剩余名额为 1。两名学生各自在事务中先读取名额，再扣减并写入选课记录。请画出一种超额选课的执行顺序，并给出一条原子更新语句和应用判断是否选课成功的条件。
2. 在一个权重均为正的有向图中，已知 `S→A=2`、`S→B=5`、`A→B=1`、`A→T=7`、`B→T=2`。请按 Dijkstra 算法逐步列出确定节点的顺序和当前距离，说明何时可以停止搜索到 `T` 的最短路。
