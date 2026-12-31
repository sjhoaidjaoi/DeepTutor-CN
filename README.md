<h1 align="center">知翎（DeepTutor-CN）</h1>

<p align="center"><strong>面向中国大学生的可信学习与科研多智能体平台</strong></p>
<p align="center">带着教材与论文提问，用跨模型交叉复核与本机确定性验算防幻觉，按把握度与剩余时间科学排程。</p>

<p align="center">
  <a href="docs/TEAM-START.md">安装与体验</a> ·
  <a href="third_party/forklearn/INTEGRATION.md">课件精讲集成说明</a> ·
  <a href="docs/agent/replanning/team-06x/README.md">四人分工</a>
</p>

## 核心能力一览

### 1. 课程对话与多智能体可信核验
- **任务感知路由与交叉复核**：图片仅发往视觉模型做双视图识图，结合 DeepSeek 列式推导、豆包题意核查与本机精确有理数/矩阵乘方验算（有向图箭头像素复核）。
- **可信核验轨迹卡片**：每次回答旁以可视化徽章与可展开时间线呈现「跨模型交叉复核 / 双视图识图 / 本机精确验算 / 教材溯源 N 处」，透明展示每步角色、耗时与核验结论。
- **一键存入记忆卡**：每轮对话与拍题结果均支持一键转存至全局记忆卡，带来源与原页锚点。

### 2. 课件精讲（集成 ForkLearn 1.0.3）
- 左侧保留知翎工作区导航，右侧提供原版 PDF 框选提问、树状追问、章节大纲、自动出题、错题变式与笔记本同步复习，由平台统一管理课程模型配额。

### 3. 科研工作台（`#research`）
- **论文精读与原页溯源**：支持上传含文字层 PDF/TXT/MD 或粘贴全文，本机确定性解析「研究问题 / 核心方法 / 实验设定 / 关键量化指标 / 局限性」，每条绑定真实页码并支持高亮定位，一键生成并复制 BibTeX 与 GB/T 7714 引文。
- **跨文献对比矩阵**：勾选 2–6 篇论文横向对照研究问题、方法、实验设定、指标与局限，提取共性关键词与差异摘要，支持导出 Markdown 或一键存入笔记。
- **科研写作防幻觉核验**：对文献综述或实验报告逐句核查引用序号/作者年份存在性、指标数值与原文一致性（标注「原文证实 / 数值偏差 / 原文未提及」）以及显式物理/工程量纲冲突，可导出完整核验报告。

### 4. 全域「一划入卡」与主动回忆记忆卡（`#cards`）
- 汇聚来自**课程对话、拍题问答、科研工作台与课堂笔记**的知识点，支持挖空回忆与费曼复述两种模式。
- 先自报把握度再看参考答案：高把握答错标记为「假会」，隔日（≥24h）无提示独立答对计入「真会」，并支持导出 Anki TSV。

### 5. 知识掌握度热力图与 C2 限时排程交互沙盘
- **掌握度热力图（`#growth`）**：聚合记忆卡、四六级错题与课程知识点，四色直观区分「假会 / 待复测 / 巩固中 / 真会」。
- **C2 限时排程交互沙盘（`#planning`）**：拖动 5–60 分钟时间滑块（沿用 `3×focus + 2×gap + due` 增益权重与先修依赖闭包），实时重排任务并解释排入/暂缓原因，支持一键写入课表空闲时段。

### 6. 校园学习闭环
| 学习场景 | 核心功能 |
| --- | --- |
| 英语四、六级 | 173 套试卷目录（含 161 套往年真题），逐题作答、听力精听、冲突题标注不计分、写作翻译订正本。 |
| 竞赛与备赛落表 | 赛事公告跟踪、收藏提醒，并支持按「文献调研 → 实验复现 → 论文排版 → 模拟冲刺」避开课表空闲自动落表。 |
| 教务课表导入 | 预设高校教务域名导入或文本粘贴解析，与复习规划及备赛路线联动，支持 PDF 导出。 |
| 笔记与社区 | Markdown / 公式 / 双链 / 流程图富文本笔记（含局部挖空与全局入卡），以及多用户学习社区。 |

## 本机启动

### 知翎集成工作区（推荐，含课件精讲与科研工作台）
准备好 Python 与 Node.js 环境后，运行：

~~~powershell
python -m scripts.lecture_local
~~~

默认在本机回环地址启动后端 `19065`、网页 `19066` 与 ForkLearn 服务 `19067`。个人学习记录、账本与教材仅保存在本机忽略目录中，请勿将密钥、教材、答卷或运行数据提交到公开仓库。

### 可选的 AI 互动课堂

本机个人版支持按主题生成课堂、教材随堂练习、同步错题与复习。详见[OpenMAIC 安装与验收说明](docs/agent/OPENMAIC.md)。

### 历史 06-X 离线体验入口
~~~powershell
.\scripts\06X-local.cmd
~~~

## 开源借鉴、二次开发与合规声明

- **DeepTutor 上游基础**：知翎（DeepTutor-CN）基于 [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) 的 [v1.7.5 源码](https://github.com/HKUDS/DeepTutor/tree/a3bbcc70b34bd19d603fd1c702cc40c5936105a7) 进行二次开发，沿用 [Apache License 2.0](LICENSE) 并保留原版权声明。感谢 Bingxi Zhao、香港大学 Data Intelligence Lab 及 HKUDS 团队。
- **ForkLearn 集成声明**：`third_party/forklearn` 集成自 [Ytha2005/ForkLearn 1.0.3](https://github.com/Ytha2005/ForkLearn/tree/be43375669c2d40a258e250a749c06aa5217a868)，Required Notice: `Copyright (c) 2026 Tianhao Yang`，遵循 [PolyForm Noncommercial 1.0.0](third_party/forklearn/LICENSE)，仅限非商业学习与教学用途。详见 [INTEGRATION.md](third_party/forklearn/INTEGRATION.md)。
- **AI 辅助与数据边界**：本项目在团队协作开发中使用了 AI 编码工具辅助；外部试卷、音频与竞赛公告的权利归各自权利人所有。

Copyright 2025 Data Intelligence Lab, The University of Hong Kong
