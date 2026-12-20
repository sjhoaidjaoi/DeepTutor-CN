# C 模块复验说明

基线 8d4581be60874a459988cf4e0800042eec93b753，分支 codex/cet-quality。Codex 辅助开发，D 未签收。

## 合成复现
在 cet_live._quarantine 输入两条 position=1、answer=A 的缓存题，旧版 graded=2，新版为 0。新卷 _assemble 原已拒绝重复号。单题选项 Red 和带首尾空格的 Red，旧版计 1，新版计 0。保留 US 与 us 的区别。只处理可识别的套次字段冲突，缺元数据或仅语义相似仍可能漏判，换行排版有意义时可能误拦，均须人工核对。

docs/cet-review.csv 记录 94 条。抽检列为 1 的十题取自四、六级 2024 年 12 月第二套，各取五号，仅借用题号。缺另一来源时，五道争议题加一道正常题、一题缺答案和一道写作，分母均为 1。原卷及答案页未核对，全部待补独立证据。未改争议清单。

## D 独立重放
按 docs/TEAM-START.md 准备离线环境，在根目录运行下列命令。

    python -m pytest tests/test_cet_questions.py tests/test_cet_answers.py tests/test_cet_live.py tests/test_cet_catalog.py -q
    cd web
    npm run test:unit -- tests/student-cet.spec.tsx tests/student-live-cet.spec.tsx tests/student-exams.spec.tsx

本机系统 Python 加载已安装的 PyMuPDF，pytest 以 -c NUL --noconftest 跳过全局配置和夹具，改前 68 通过，改后 71 通过。前端锁定版本原生依赖启动失败，临时 Vitest 3、Vite 6、jsdom 25、Rollup WASM 下 25 通过。两组最终均 0 失败、0 跳过。原配置全量运行待核。

用 student-live-cet 合成卷选 B、暂存、恢复并交卷，核对 26 题得分，27 题待核，写作自评。改选 A 交卷，错题只含 26 题。听力替身首次拒绝播放，点重试后再次调用播放。以上由分项自动化覆盖，真人连续演示、真实音频与 D 复验待完成。
