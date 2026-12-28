# DeepTutor-CN 06-X 共同开发指南

[四人分工与验收清单](agent/replanning/team-06x/README.md) · [任务看板](agent/replanning/team-06x/任务看板.csv) · [个人贡献与互审记录](agent/replanning/team-06x/个人贡献与交叉验收.md)

## 1　先对齐版本

请用各自的账号和独立目录。组长在首次分工时发出 06-X 完整提交号，四人记录相同的起点。已有干净副本可直接核对分支和提交。已有未提交修改时保留原目录，另建副本。以下示例使用 Windows PowerShell。

~~~powershell
git clone https://github.com/sjhoaidjaoi/DeepTutor-CN.git
Set-Location DeepTutor-CN
git remote get-url origin
git rev-parse HEAD
git status --short
git ls-files --error-unmatch -- scripts/06X-local.cmd docs/TEAM-START.md web/components/student/exams/OpenExam.tsx
~~~

若 main 已向前推进，以组长给的 40 位提交号创建分支。示例为 `git switch -c codex/course-evidence <共同提交号>`，请把占位符和分支名换为本人信息。确认当前 HEAD 就是起点时可以省略提交号。已创建分支的成员继续使用本人分支。

|成员与任务书|建议分支|交付重点|由谁复验|
|---|---|---|---|
|[A 课程多智能体](agent/replanning/team-06x/A-课程多智能体.md)|`codex/course-evidence`|教材定位、具体教学动作、跨课举证|B|
|[B 独立复测与动态复习](agent/replanning/team-06x/B-独立复测与动态复习.md)|`codex/retest-review`|复测资格、时间预算和重排解释|C|
|[C 四六级考试](agent/replanning/team-06x/C-四六级在线考试.md)|`codex/cet-quality`|答案冲突、判分保护、交卷反馈|D|
|[D 竞赛与课表](agent/replanning/team-06x/D-竞赛与课表联动.md)|`codex/contest-calendar`|报名截止、去重、改期提醒|A|

## 2　安装依赖

建议使用较短的工作路径，例如 D 盘的 dev 目录。需 Git、64 位 Python 和 Node.js。上游推荐 Python 3.11 至 3.14 与 Node.js 22 LTS。本次 Windows 验证使用 Python 3.14.2 和 Node.js 24.22.2。下面用 `py -3.14`，若没有 Python 启动器可改用已确认版本的 `python`。安装依赖需要网络，启动本版无需填写模型密钥。

~~~powershell
py -3.14 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements/full.txt -r requirements/dev.txt
& $py -m pip install -e . --no-deps
Push-Location web
npm ci --legacy-peer-deps
Pop-Location
~~~

**OCR 与浏览器复验**　日常查阅、课程对话和普通单测可先不装 OCR。完整浏览器复验需要本机安装 Google Chrome、中文 OCR 语言包和字体。Windows x64 与 Python 3.14 配套的 WinRT 组件装入独立临时目录。非 Windows 的图片识别依赖 Tesseract 的 chi_sim 和 eng 语言包，测试用 DejaVuSans.ttf。本轮只核验 Windows。

~~~powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: --no-deps --target .pytest_tmp/06v-winrt -r scripts/student-ocr-windows.txt
~~~

## 3　启动 06-X

~~~powershell
.\scripts\06X-local.cmd
~~~

首次自动构建。浏览器打开[课程对话](http://127.0.0.1:19040/)，左侧进入[四六级](http://127.0.0.1:19040/learning/student#exams)与[竞赛](http://127.0.0.1:19040/learning/student#contests)。后端使用 127.0.0.1 的 19039 端口。用 Ctrl+C 停止个人启动的进程。同一台机器上已有服务时先确认归属，避免终止同伴的体验。若看到模型未配置提示且主页可用，符合本版预期。

**AI 互动课堂**　需要互动课堂时，双击仓库根目录的 `一键启动知翎.cmd`。首次运行会联网下载固定版本的 OpenMAIC（约 100 MB）并补齐 Python、网页、课件精讲和引擎依赖，之后复用；服务就绪后自动打开 19066 端口的互动课堂。需要 64 位 Python 3.11 至 3.14、Git 和 Windows x64 Node.js 24，细节与失败处理见[互动课堂说明](agent/OPENMAIC.md)。

- 默认关闭真实模型。普通启动会查询公开的四六级目录和赛事来源，运行期间约每 6 小时复查。试卷按需解析，音频点击后加载。断网、来源未发布、扫描卷或答案冲突时，部分题目和解析可能不可用。复现判分请用合成数据。报名请核对官方公告与学校截止时间。
- 练习记录、缓存和个人设置存放在本机。体验库 `data/student-local-06x/` 重启后保留。不要放入个人教材、真实答卷、密钥或个人信息。学校试用、收费、外部通知、真实模型和部署不在本次范围。
- 拉取前端修改后，先停止自己的体验服务，按下面的命令重新构建，然后再次执行启动脚本。仅重启可能继续使用旧的构建产物。

~~~powershell
$env:NEXT_PUBLIC_CN_CHAT_HOME = "1"
$env:NEXT_PUBLIC_CN_HOME = "1"
$env:DEEPTUTOR_NEXT_DIST_DIR = ".next-cn06x-build"
$env:NEXT_TELEMETRY_DISABLED = "1"
Push-Location web
npm run build
Pop-Location
~~~

## 4　先验证基线，再分头开发

以下命令在新 PowerShell 终端、仓库根目录按顺序运行。建议先跑本人任务卡中的小范围用例，合并前再运行公共回归。每步检查退出码，失败时记录报错与版本。不要把失败的项目填为通过。

~~~powershell
$env:PYTHONUTF8 = "1"
$env:DEEPTUTOR_MODEL_RUNTIME_MODE = "offline_test"
$env:CAMPUS_MODEL_STOP = "1"
$env:DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED = "0"
$env:DEEPTUTOR_HOME = (New-Item -ItemType Directory -Force .pytest_tmp/unit-home).FullName
$env:TEMP = $env:DEEPTUTOR_HOME
$env:TMP = $env:DEEPTUTOR_HOME
$py = ".\.venv\Scripts\python.exe"
$files = (Get-ChildItem tests/test_cet*.py,tests/test_contest_live.py,tests/test_student_store.py,tests/test_student_feeds.py,tests/test_student_api.py).FullName
& $py -m pytest $files tests/cn_study -q
& $py scripts/check_architecture.py
& $py scripts/export_frontend_contracts.py --check
Push-Location web
npm run contracts:check
npm run architecture:check
npm run test:unit -- tests/student- tests/study-chat tests/course- tests/live-lesson tests/practice tests/review-home tests/notebook- --maxWorkers=4
npm run typecheck
Pop-Location
~~~

完整离线浏览器复验在完成上面的 06-X 构建、安装 OCR、关闭本机体验进程后运行。它占用相同端口，自动创建临时库，在 Chrome 中检查学生功能与课程对话。无需执行公开联网采集命令。

~~~powershell
.\.venv\Scripts\python.exe -m scripts.student_local --chat --check
~~~

## 5　合并与贡献留证

1. 开始前各自领取三个任务编号，留下能复现的初始现象与验收标准。组长统一维护看板。共享路由、启动器、接口契约的修改提前约定，指定一人集成。
2. 每人用本人账号提交本人完成的改动。仅添加明确的文件，检查 `git diff --cached --check`、`git diff --cached` 和 `git status --short`。不要提交 .env、密钥、data、临时库、未脱敏截图、封存题、原卷、音频或答卷。
3. 有仓库写入权限并获准后，向新库提交个人分支并发起针对 main 的 PR。无写权限可先本地提交，请组长通过协作者权限或约定的评审流程接收。评审人拉取该提交，照任务书复现并写明测试结果。作者修复后由同伴复核。禁止代签和补造历史。
4. 组长逐个合入已复验的改动，每次合入后重跑受影响测试。最后按团队任务书的九项清单人工验收。记录版本、风险、实际 AI 辅助和每人的讲解范围。评分依据以课程要求为准。
