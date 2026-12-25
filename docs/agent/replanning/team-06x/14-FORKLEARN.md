# 课件精讲 · 本机集成

## 16 版平台助教与界面

双击 artifacts/启动课件精讲.cmd 或打开 http://127.0.0.1:19066/learning/practice?dt_workspace=#closebook 。已打开旧页面时，先保存未发送的内容再按 Ctrl+F5。保留 15 版宿主构建与课程库。右侧界面使用平台的白底、蓝色交互、灰色分隔线和圆角。原项目来源可在「设置 → 关于」查看。

学生无需填写密钥。课件精讲在本页首次请求前说明资料发送范围，学生可在「设置 → 平台助教」暂停或允许后续请求。单次问答、图片与批量讲解统一用现有北京百炼通义 qwen3.7-plus 教材通道。讲解偏好和手动记录保留。平台其他工具沿用各自原有配置。

scripts/lecture_local.py 通过 third_party/forklearn/platform.cjs 和独立标准输入输出通道启动 scripts/lecture_model.py。仅 Python 模型进程读取项目原模型目录，默认使用私有根目录 data/user/settings/model_catalog.json 或既有 DEEPTUTOR_CN_CATALOG_PATH。沿用 defense_local 的凭据检查、受控传输和计量，长文与图片按量预留。独立账本在 data/student-reader-13/lecture-model，禁止上传。单机按日最多 40 次文本或多模态请求，按项目估算上限 1 元，单次最多生成 4096 个 token。长材料需按章节使用。保持原停止标记，支持本机库、模型目录和当日账本目录下的 STOP。不得开放到公网或作为多账号共享服务。

复验记录在 artifacts/fork16-check。相关 Python 测试 22 项通过。独立临时演练库的 Chrome 测试覆盖设置、模型选择、问答、批量与图片传递、真题解析、错题本、笔记切换和导入。三次真实通义请求分别为自编加法、19066 临时空白会话的座位计算及随附的 32 像素测试色块，均成功。账本合计输入 321、输出 6 个 token，按现有项目费率估算 0.00069 元，未结算 0。未发送用户资料，未实测整门课程批量生成，未对外部署。以下保留前版记录。

## 15 版工作区布局

当前启动脚本使用 .next-cn15-inline。左侧保留平台工作区，右侧由原工具栏和 ForkLearn 组成。切换到笔记时暂时隐藏课件，回来后继续同一页。窄屏沿用工作区原有的收起式导航。旧的 .next-cn14-forklearn 仍保留。

复验见 artifacts/fork15-check。190 项前端测试、类型检查、48 页构建通过，面板 lint 无错误，8 项中文文案提示。Chrome 验证 1280、1366、1440 宽度下课件不遮挡平台导航，真题标记后切换笔记再返回仍保留状态，另检查 390 宽度与资料导入。已在 19066 再次核对左侧导航和右侧面板，见 live.png。

## 初版功能

新版在「课程对话」与「四六级真题」之间打开 ForkLearn 原版学习主题。原智能自测、概率论合卷与合卷研读页面都已从当前入口移除，旧网址的 #closebook 仍能用。资料、学习规划和成长档案已移除旧自测跳转和卡片。旧版构建、历史自测记录和浏览器存储保留，未迁移成 ForkLearn 进度。

## 使用

双击 artifacts/启动课件精讲.cmd，或在本机打开 http://127.0.0.1:19066/learning/practice?dt_workspace=#closebook 。如果页面已经开着，保存草稿后用 Ctrl+F5 刷新。

- 初次进入显示 ForkLearn 自带的《计算机组成原理》示范课程。可直接切换阅读、资料与大纲、笔记本、对话树、真题及习题。示范材料与预置讲解来自原作者，答辩中应注明来源。
- 新建学习主题后可在原版界面中导入文件。也可以在 DeepTutor「我的资料」中选择本课程上传的文件，点「课件精讲」，再点顶部「导入」。复制的是选中的本机文件，原文件保持独立。相同文件按摘要复用主题。共享知识库链接和被测验保护的文件不支持这种复制。
- 初版曾要求单独配置模型。16 版起由平台提供，使用云端模型前请确认所选资料可发送给该服务。未接入 Electron 桌面更新、命令执行或订阅登录。
- 19065/19066 沿用 data/student-reader-13，19067 是 ForkLearn 本机服务。个人浏览器中的学习主题和资料独立存于 19067 对应站点。清理站点数据之前请导出。此版本仅限单机个人使用，不面向多人共享。19050、19052、19062 及旧的启动脚本保留。

## 来源和复验

直接集成 [Ytha2005/ForkLearn 1.0.3](https://github.com/Ytha2005/ForkLearn/tree/be43375669c2d40a258e250a749c06aa5217a868) 的 Web 与 Node 服务。修改点和依赖见 [INTEGRATION.md](../../../../third_party/forklearn/INTEGRATION.md) 与 [原许可证](../../../../third_party/forklearn/LICENSE)。Required Notice: Copyright (c) 2026 Tianhao Yang。PolyForm Noncommercial 1.0.0。保留 DeepTutor 团队二次开发和 Codex 辅助说明。

生产构建 .next-cn14-forklearn 通过类型检查与 48 页生成。前端相关测试 33 个文件 190 项通过，后端资料、自测保护和导入相关 18 项通过。新增面板 lint 无错误，中文文案有 10 项国际化提示。运行 python -m scripts.lecture_local --verify-reader 使用临时离线库和 19063/19064/19068，Chrome 检查示范课、设置、对话树、真题解析、错题本、平台导航、导入和刷新去重。复验日志与截图在 artifacts/fork14-check。未请求真实模型，未逐格式验证 OCR 和 Office 转换，未做独立安全审计、推送或部署。
