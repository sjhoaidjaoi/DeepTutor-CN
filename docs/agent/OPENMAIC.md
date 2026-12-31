# 知翎互动课堂 · 本机个人版

适配 [THU-MAIC/OpenMAIC](https://github.com/THU-MAIC/OpenMAIC) 1.7.0（本机验证版本 cc4d977，MIT，Copyright (c) 2026 THU-MAIC）。保留独立源码目录和原项目许可证。知翎不打包对方源码、数据库或模型。

## 接入计划和边界

1. 知翎负责课程选择、教材授权、任务与课堂记录。OpenMAIC 在本机独立运行，负责大纲、智能体、场景、播放器和批改。只对个人版 local-admin 通用工作区开放。其他工作区、校园版和其他来源不得调用桥接接口。
2. 从已有课程选择教材和页码。后台调用与阅读器相同的授权、原文校验和独立作答保护。AI 路径将主题及可选的单页前 3000 字提交给本机生成接口。教材随堂练习路径从该页原文提取最多五道单选题，材料不足时提示换页。
3. 通过知翎保存任务号和所属课程。生成时轮询，只有匹配该任务的快照或成功结果可以提供课堂编号。部分内容允许预览。进入课堂后暂停轮询，返回列表继续。离开页面、断开连接或刷新都不会自动再次生成。
4. 用户在课堂页填写自己的笔记或制作记忆卡，使用学生中心现有保存队列。点击同步时按课堂、场景、作答和题目去重，只同步各测验最近一次已经批改且明确错误的题目。B 模块复习按钮传递教材和 10 分钟预算，用户自行匹配复测目标。课堂答题不写入独立作答证据。
5. 后续团队版需接入 OpenMAIC 的账户映射和服务端授权，验证不同成员的资料与课堂隔离，统一模型目录、额度、语音服务和审计。当前个人版没有这些能力。勿将本机端口代理到公网或校园网。本机能够访问 OpenMAIC 的程序共享一个课程库。

## 一键启动（推荐）

拉取仓库后双击根目录的 `一键启动知翎.cmd`。脚本会检查并补齐环境，然后启动 OpenMAIC 引擎、知翎前后端和课件精讲，网页就绪后自动在浏览器打开互动课堂。

- **首次运行**：需要联网。自动下载固定版本的 OpenMAIC 1.7.0（提交 `cc4d977`，约 100 MB）到 `%LOCALAPPDATA%\Zhiling\maic-cc4d977`，并安装缺失的 Python、网页、课件精讲和 OpenMAIC 依赖，构建知翎课堂版网页。耗时取决于网络和机器，请保持窗口开启。
- **再次运行**：复用已下载的 OpenMAIC、已装依赖和网页构建，只启动服务。
- **模型**：启动时检测本机 Ollama 的 `qwen2.5:1.5b`。缺失或未启动时只给出提示，AI 生成课堂暂不可用，教材随堂练习仍可使用；执行 `ollama pull qwen2.5:1.5b` 后重新双击即可。
- **复用已有 OpenMAIC 目录**：把目录路径（一行）写入 `.local/classroom/engine-path.txt` 即可，本机可写入 `D:/清华/OpenMAIC` 以保留原课堂数据。该目录须位于提交 `cc4d977` 且不含 `.env`、`.env.local` 等部署配置。
- **前置条件**：64 位 Python 3.11 至 3.14、Git、Windows x64 Node.js 24（含 npm）、足够磁盘空间；端口 19065、19066、19067、19069 未被占用。
- **失败处理**：下载、安装或启动失败时窗口会停住并显示原因。检查能否访问 GitHub、磁盘空间和上方日志后重新双击。脚本不改动已跟踪的源码，只把状态记录在 `.local/classroom` 和 `%LOCALAPPDATA%\Zhiling`。
- 只准备环境和依赖：`一键启动知翎.cmd --prepare-only`；启动后不自动打开浏览器：`一键启动知翎.cmd --no-browser`。

## 首次准备（手动方式）

使用 Node 24、pnpm 10.28.0、项目 Python 虚拟环境及知翎已有前端依赖。使用单独的 OpenMAIC 检出目录，保持其默认的个人数据库模式，不放其他部署的环境文件。运行引擎时会初始化独立的本机 PostgreSQL。AI 生成使用已安装的 Ollama qwen2.5:1.5b，教材练习无需模型。一键启动已覆盖下列步骤，仅在需要单独调试时手动执行。

在知翎根目录的 PowerShell 执行以下命令，按本机实际路径替换 OpenMAIC 目录。构建前先停止旧课堂版前端。

~~~powershell
Push-Location 'D:/清华/OpenMAIC'
npm.cmd exec --yes --package=pnpm@10.28.0 -- pnpm install --frozen-lockfile
Pop-Location
Push-Location web
$env:NEXT_PUBLIC_CN_HOME='1'
$env:NEXT_PUBLIC_CN_CHAT_HOME='1'
$env:DEEPTUTOR_NEXT_DIST_DIR='.next-cn-maic'
npm.cmd run build
Pop-Location
~~~

## 启动

在知翎根目录开两个终端。第一窗口执行以下命令，等到显示本机地址 19069。

~~~powershell
.venv/Scripts/python.exe -m scripts.openmaic_local 'D:/清华/OpenMAIC'
~~~

第二窗口执行以下命令。知翎 API、网页、原有课件精讲分别使用 19065、19066、19067。启动参数只对当前进程有效。

~~~powershell
$env:PYTHONPATH="$PWD/.venv/Lib/site-packages;$env:PYTHONPATH"
.venv/Scripts/python.exe -m scripts.lecture_local --classroom
~~~

打开 [互动课堂](http://127.0.0.1:19066/learning/practice?dt_workspace=#classroom)。两边各按 Ctrl+C 可停止服务。原有不带参数的启动方式仍使用原构建。模型及课堂数据在本机保留，生成内容需要人工核对。

## 验收

1. 在通用工作区选一门课程和有文字层的教材页，点击教材随堂练习。确认未输入主题也能打开测验。尝试无知识点页应得到提示。
2. 在测试用课程里作答并提交，确认答错题可同步到课程疑问，第二次同步新增零条，独立复测记录不变。点击独立复测与复习应看到教材和 10 分钟预算，目标仍需本人选择。
3. 在课堂内填写收获，保存笔记和记忆卡。等待保存完成，切换工具并刷新，核对题面、正文和来源。
4. 输入主题生成课堂，刷新页面核对任务未重复。等待完成，检查幻灯片、测验和互动页。生成模型较小时可能重试或失败，预览只代表已完成部分。
5. 关闭引擎后刷新记录，历史应仍可查，创建及播放不可用。恢复引擎后再刷新。切换到其他课程不得显示前一门课的记录。

~~~powershell
.venv/Scripts/python.exe -X utf8 -m pytest tests/cn_study -q
Push-Location web
node_modules/.bin/vitest.cmd run tests/classroom.spec.tsx tests/closebook-access.spec.tsx
Pop-Location
~~~
