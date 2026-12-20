<h1 align="center">DeepTutor-CN</h1>

<p align="center"><strong>面向中国大学生的多智能体学习平台</strong></p>
<p align="center">带着自己的讲义提问，合上教材做题，按剩余时间安排下一轮复习。</p>

<p align="center">
  <a href="docs/TEAM-START.md">安装与体验</a> ·
  <a href="docs/agent/replanning/team-06x/README.md">四人分工</a> ·
  <a href="docs/agent/replanning/team-06x/任务看板.csv">开发看板</a>
</p>

## 从一节课开始

> 明天考程序设计，我只剩 20 分钟。二分查找为什么要求数组有序？能用老师的讲义讲一遍，再换道题考我吗？

在 DeepTutor-CN，学生可以围绕一门课连续完成提问、练习、订正和复习。知识管理、教学、练习、验证和规划智能体分工协作，共用当前课程的资料与学习记录。

1. **带着讲义问。** 在课程对话中选择「程序设计」，上传讲义，查看回答引用的材料，接着追问不理解的步骤。
2. **合上教材练。** 从讲解进入自测，提交自己的答案，对照反馈订正。下次打开课程，可以接着上次的进度学。
3. **按时间复习。** 将需要巩固的知识点带入复习规划，设置可用分钟数。时间有变时，重新安排剩余任务。

## 两项自主创新

### C1 · 独立复测

**看完解析答对了，过一天还能自己做出来吗？**

系统记录看提示、读讲解和首次作答的时间。达到至少 24 小时的间隔后，用同一知识点下未见过的变式题复测。只有题目通过审核、来源有效、学生未借助提示且首次作答正确，结果才能计入独立掌握。题库仍在人工复核，待审结果单独保留。

### C2 · 限时复习与动态调整

**原本有 20 分钟，临时只剩 10 分钟，先复习什么？**

系统结合知识点的先修关系、复测记录和任务预计耗时安排复习顺序。学生可以暂停、续做或调整时间。重新规划时保留已完成的进度，用剩余时间安排后续任务。

## 课程之外

| 学习场景 | 可以做什么 |
| --- | --- |
| 英语四、六级 | 按考期和套次选卷，在线逐题作答，播放听力、暂存进度，交卷后查看参考答案、解析和错题。 |
| 大学生竞赛 | 搜索赛事，查看公告、报名截止时间和官方报名入口，收藏感兴趣的比赛并查看站内提醒。 |
| 笔记与知识库 | 按课程整理资料，用 Markdown 和公式写笔记，把关键内容做成挖空练习。 |
| 课表与成长档案 | 查看课程安排、记录学习进度，回顾练习和订正情况。 |

四六级试卷与音频按来源提供。系统仅对有可靠参考答案的客观题判分，答案冲突的题目暂不计分。写作和翻译支持形式检查与自评。竞赛报名条件与校内截止时间请以主办方和学校通知为准。

## 本机体验

当前版本为 **06-X 中文 Web 共同开发版**。按[安装指南](docs/TEAM-START.md)准备好 Python 和 Node.js 环境后，在 Windows 项目根目录运行下面的命令。

~~~powershell
.\scripts\06X-local.cmd
~~~

首次运行会构建网页。打开 [本机首页](http://127.0.0.1:19040/)，从「课程对话」「四六级真题」或「竞赛发现」开始。按 `Ctrl+C` 停止服务。

> 体验版默认关闭云端模型，无需填写 API 密钥。正常启动会联网检查公开试卷目录和赛事公告，运行期间约每 6 小时复查。个人学习记录保存在本机，请勿将密钥、教材、答卷或运行数据提交到公开仓库。

## 参与开发

| 模块 | 本轮任务 | 任务书 |
| --- | --- | --- |
| A · 多智能体教学 | 让跨课程建议能定位到教材原文，给出具体的练习动作 | [课程教学](docs/agent/replanning/team-06x/A-课程多智能体.md) |
| B · 学习算法 | 解释复测资格，展示调整前后的任务和时间变化 | [独立复测与动态复习](docs/agent/replanning/team-06x/B-独立复测与动态复习.md) |
| C · 四六级考试 | 追踪答案冲突，完善判分与交卷反馈 | [在线考试](docs/agent/replanning/team-06x/C-四六级在线考试.md) |
| D · 竞赛服务 | 将报名截止时间加入个人课表，处理改期和重复提醒 | [竞赛与课表联动](docs/agent/replanning/team-06x/D-竞赛与课表联动.md) |

开发前请核对[共同起点与验收清单](docs/agent/replanning/team-06x/README.md)。每位成员使用独立分支，提交时附上复现步骤、测试结果和[同伴复验记录](docs/agent/replanning/team-06x/个人贡献与交叉验收.md)。

<details>
<summary>开发者参考 · 命令行与容器环境</summary>

网页体验无需配置以下服务。维护命令行工具时可查阅 [CLI 文档](deeptutor_cli/README.md) 和 [容器环境中的临时 Codex OAuth 桥接说明](docs-for-dev/CONTAINERIZATION.md#temporary-local-codex-oauth-bridge)。

`deeptutor provider login <provider>`

Provider auth (`openai-codex` OAuth login; `github-copilot` GitHub device login; `codebuddy` validates CodeBuddy SDK auth and starts login when needed)

</details>

---

## 开源借鉴与二次开发声明

DeepTutor-CN 由本项目团队独立维护，基于 [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) 的 [v1.7.5 源码](https://github.com/HKUDS/DeepTutor/tree/a3bbcc70b34bd19d603fd1c702cc40c5936105a7) 进行二次开发。感谢 Bingxi Zhao、香港大学 Data Intelligence Lab、HKUDS 团队和[开源社区贡献者](CONTRIBUTORS.md)。

- **上游基础**包括智能体运行时、工具与能力注册机制、知识库、解题与研究能力，以及原有 Web 界面和交互。
- **本项目的工作**包括中文课程对话与个人资料联动、面向课程的多智能体协作、C1 独立复测、C2 限时复习，以及四六级在线练习、竞赛发现与课表等学生功能。

本项目沿用 [Apache License 2.0](LICENSE)，保留上游版权声明。第三方组件与引用信息见[第三方声明](THIRD_PARTY_NOTICES.md)和[上游引用信息](CITATION.cff)。外部试卷、音频与竞赛公告的权利归各自权利人所有。

Copyright 2025 Data Intelligence Lab, The University of Hong Kong
