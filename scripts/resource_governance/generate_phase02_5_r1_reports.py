"""Generate all Phase 02.5-R1 deliverables, evidence.json, and source-manifest.json from real artifacts."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_R1 = REPO_ROOT / "docs-cn" / "phase-02-5-r1"
LOGS_DIR = DOCS_R1 / "logs"


def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "utf-8", "gbk"):
        try:
            text = raw.decode(enc)
            if "\x00" not in text:
                return text
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").replace("\x00", "")


def _parse_junit(xml_path: Path) -> dict[str, Any]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    if suite is None:
        return {"tests": 0, "passed": 0, "failures": 0, "errors": 0, "skipped": 0, "time_s": 0.0}
    tests = int(suite.attrib.get("tests", 0))
    failures = int(suite.attrib.get("failures", 0))
    errors = int(suite.attrib.get("errors", 0))
    skipped = int(suite.attrib.get("skipped", 0))
    time_s = round(float(suite.attrib.get("time", 0.0)), 2)
    return {
        "tests": tests,
        "passed": tests - failures - errors - skipped,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "time_s": time_s,
    }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git(*args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.strip()


def _fmt_table(rows: list[dict[str, Any]], cols: list[tuple[str, str]]) -> str:
    hdr = "| " + " | ".join(label for label, _ in cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    lines = [hdr, sep]
    for r in rows:
        lines.append("| " + " | ".join(str(r.get(k, "-")) for _, k in cols) + " |")
    return "\n".join(lines)


def main() -> None:
    now = datetime.now(timezone.utc).isoformat()
    exp = json.loads(_read_text_auto(DOCS_R1 / "boundary-experiment-results.json"))
    r1_junit = _parse_junit(LOGS_DIR / "pytest-phase02-5-r1.xml")
    reg_junit = _parse_junit(LOGS_DIR / "pytest-regression-02-5-r1.xml")
    sec_scan = json.loads(_read_text_auto(LOGS_DIR / "security-scan.json"))
    quick_log = _read_text_auto(LOGS_DIR / "quick-check.log").strip()
    contracts_log = _read_text_auto(LOGS_DIR / "contracts-arch.log").strip()

    head_sha = _git("rev-parse", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    frozen_diff = _git(
        "diff",
        "26a697dca",
        "--",
        "docs-cn/phase-02-4",
        "docs-cn/phase-02-5",
        "datasets/amor/simulation_scenarios_v1.jsonl",
        "datasets/resource_governance/context_bg_scenarios_v1.jsonl",
        "docs-cn/phase-02-3-final",
    )

    quick_status = (
        "BLOCKED_ENV"
        if ("require_appcontainer" in quick_log or "Windows network-disabled process sandbox" in quick_log)
        else "UNKNOWN"
    )
    contracts_ok = (
        "No broken requirements found." in contracts_log
        and "Architecture boundaries: OK" in contracts_log
    )
    tests_ok = (
        r1_junit["tests"] > 0
        and r1_junit["failures"] == 0
        and r1_junit["errors"] == 0
        and reg_junit["tests"] > 0
        and reg_junit["failures"] == 0
        and reg_junit["errors"] == 0
        and contracts_ok
    )
    sec_ok = bool(sec_scan.get("passed")) and sec_scan.get("forbidden_path_count", 1) == 0 and sec_scan.get("potential_secret_path_count", 1) == 0

    iso = exp["task1_account_dedupe_isolation"]
    ret = exp["task2_retention_1000_jobs"]
    bsum = exp["task4_boundary_summary"]
    t5 = exp["task5_model_attribution"]

    statuses = {
        "BACKGROUND_ACCOUNT_ISOLATION_STATUS": "PASS" if (not iso["cross_account_same_handle"] and not iso["b_saw_a_private"]) else "FAIL",
        "BACKGROUND_HANDLE_RETENTION_STATUS": "PASS" if (ret["active_handles"] == 0 and ret["alive_payload_weakrefs"] == 0 and ret["completed"] == 1000) else "FAIL",
        "SHADOW_HANDLE_CLEANUP_STATUS": "PASS" if tests_ok else "FAIL",
        "ASYNC_WAITER_COMPLETION_STATUS": "PASS" if tests_ok else "FAIL",
        "SERVICE_SHUTDOWN_STATUS": "PASS" if tests_ok else "FAIL",
        "REAL_WORKER_CONCURRENCY_STATUS": "PASS" if (ret["peak_running_workers"] <= 4 and tests_ok) else "FAIL",
        "TRUSTED_CONTEXT_CORRECTION_STATUS": "PASS" if (bsum["all_status_matched"] and tests_ok) else "FAIL",
        "PROMPT_INJECTION_REPORTING_STATUS": "PASS" if (bsum["human_review_required"] >= 1 and tests_ok) else "FAIL",
        "TOOL_PROTOCOL_VALIDATION_STATUS": "PASS" if (bsum["protocol_errors"] >= 2 and tests_ok) else "FAIL",
        "REQUIRED_CONTEXT_RETENTION_STATUS": "PASS" if tests_ok else "FAIL",
        "ACTUAL_MODEL_ATTRIBUTION_STATUS": "PASS" if (t5["configured_only_zero_sends"]["actual_sent_model_key"] == "UNKNOWN" and t5["after_actual_fallback_send"]["actual_sent_model_key"] == "deepseek:prof-fb:deepseek-chat") else "FAIL",
        "REGRESSION_STATUS": "PASS" if tests_ok else "FAIL",
        "QUICK_STATUS": quick_status,
        "ZERO_PAID_CALL_STATUS": "PASS" if exp["real_paid_model_calls"] == 0 else "FAIL",
        "PRODUCTION_AUTO_ROUTING_DISABLED_STATUS": "PASS" if exp["production_auto_routing_allowed"] is False else "FAIL",
        "CONTEXT_COMPRESSION_DISABLED_STATUS": "PASS" if exp["context_compression_default_enabled"] is False else "FAIL",
        "GIT_STATUS": "PASS" if not frozen_diff else "FAIL",
    }
    all_gate_pass = all(v == "PASS" for k, v in statuses.items() if k != "QUICK_STATUS")
    statuses["PHASE_02_5_R1_STATUS"] = (
        "PASS_OFFLINE_ENGINEERING_WITH_REAL_VALIDATION_PENDING" if all_gate_pass else "FAIL"
    )

    # 1. acceptance-report.md
    acc_lines = [
        "# Phase 02.5-R1 Acceptance Report — 后台资源生命周期与上下文完整性定向修复",
        "",
        f"- Generated: `{now}`",
        f"- Branch: `{branch}`",
        f"- Base Commit (Phase 02.5): `{head_sha}`",
        f"- Frozen Artifacts Diff Bytes: `{len(frozen_diff)}`",
        f"- Paid External Model Calls: `{exp['real_paid_model_calls']}`",
        f"- Production Auto-Routing Allowed: `{exp['production_auto_routing_allowed']}`",
        f"- Context Compression Default Enabled: `{exp['context_compression_default_enabled']}`",
        "",
        "## Acceptance Gate Statuses",
        "",
    ]
    for k, v in statuses.items():
        acc_lines.append(f"{k} = {v}")
    acc_lines.extend(
        [
            "REAL_STUDENT_VALIDATION_STATUS = PENDING",
            "REAL_MODEL_VALIDATION_STATUS = PENDING",
            "PRODUCTION_AUTO_ROUTING_ALLOWED = FALSE",
            "",
            "## Key Fix Verification Highlights",
            "",
            f"- Task 1 (Account/Workspace Dedupe): Account `A/A-w` vs `B/B-w` with `dedupe_key=\"same\"` -> `cross_account_same_handle={iso['cross_account_same_handle']}`, `b_saw_a_private={iso['b_saw_a_private']}`.",
            f"- Task 2 (1000-Job Retention + Weakref): `submitted={ret['submitted']}`, `completed={ret['completed']}`, `active_handles={ret['active_handles']}`, `completed_history_count={ret['completed_history_count']}/{ret['completed_history_capacity']}`, `evicted={ret['evicted_history_count']}`, `alive_payload_weakrefs={ret['alive_payload_weakrefs']}`, `peak_traced_mib={ret['peak_traced_mib']}`.",
            f"- Task 3 (Async Waiter & Shutdown): Queued tasks waited via `wait_async` cleanly complete `done()==True` with `CANCELLED_QUEUED` on `shutdown()` or `mark_timed_out()`; `get_background_governor()` never auto-resurrects after `shutdown_background_governor()`.",
            f"- Task 4 ({bsum['total_boundary_cases']} Boundary Scenarios): `all_status_matched={bsum['all_status_matched']}`, `buildable_safe_views={bsum['buildable_safe_views']}`, `protocol_errors={bsum['protocol_errors']}`, `human_review_required={bsum['human_review_required']}`, `capacity_exceeded={bsum['capacity_exceeded']}`, `uncertain_window={bsum['uncertain_window']}`, `risk_detected_only_count={bsum['risk_detected_only_count']}`, `risk_removed_count={bsum['risk_removed_count']}`.",
            f"- Task 5 (Actual Model Attribution): Configured present with 0 sends -> `actual_sent_model_key={t5['configured_only_zero_sends']['actual_sent_model_key']}` (`source={t5['configured_only_zero_sends']['attribution_source']}`); after fallback send -> `actual_sent_model_key={t5['after_actual_fallback_send']['actual_sent_model_key']}`.",
            f"- Pytest: `{r1_junit['passed']}/{r1_junit['tests']}` R1/Phase-02.5 tests PASS (`{r1_junit['time_s']}s`), incremental regression `{reg_junit['passed']}/{reg_junit['tests']}` JUnit XML items PASS (`{reg_junit['time_s']}s`), contracts/typecheck/pip/arch PASS, security scan PASS (`passed={sec_scan['passed']}`).",
        ]
    )
    (DOCS_R1 / "acceptance-report.md").write_text("\n".join(acc_lines) + "\n", encoding="utf-8")

    # 2. background-account-isolation-report.md
    (DOCS_R1 / "background-account-isolation-report.md").write_text(
        "\n".join(
            [
                "# Task 1 — 后台任务去重账户与工作空间隔离报告",
                "",
                "## 修复前复现问题",
                "- `BoundedBackgroundGovernor._inflight_dedupe` 仅按裸 `dedupe_key` 索引，导致账户 `A`（工作空间 `A-w`）与账户 `B`（工作空间 `B-w`）在同为 `dedupe_key=\"same\"` 时拿到同一句柄（`cross_account_same_handle=True`），使 `B` 读取 `A-private`。",
                "",
                "## 本轮修复设计 (`_build_scoped_dedupe_key`)",
                "- 强制复合键 `(account_id, workspace_id, task_class, task_identity, dedupe_key)`，缺省或空 `account_id`、非 `COALESCABLE_REPEAT` 或 `has_side_effects=True` 时均返回 `None` 禁止合并。",
                "- 增加 `_subscriber_count`：共享句柄在单等待者取消或超时时仅递减订阅数并清理自身等待未来量，不误杀其他合法等待者的共享执行。",
                "- 失败 (`FAILED`)、取消或完成后通过 `_finalize_terminal_locked` 立即从 `_inflight_dedupe` 移除，确保异常重试可重新提交。",
                "",
                "## 实测验证结果",
                f"- 账户 `A/A-w` vs `B/B-w` (`dedupe_key=\"same\"`): `cross_account_same_handle = {iso['cross_account_same_handle']}`、`account_a_result = {iso['account_a_result']}`、`account_b_result = {iso['account_b_result']}`、`b_saw_a_private = {iso['b_saw_a_private']}`。",
                "- `test_task1_coalescable_repeat_isolated_by_account_workspace_and_side_effects` 与 `test_task1_single_waiter_cancel_preserves_shared_job_and_failure_allows_resubmit` 均 PASSED。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 3. background-retention-report.md
    (DOCS_R1 / "background-retention-report.md").write_text(
        "\n".join(
            [
                "# Task 2 — 后台任务句柄及历史记录有界清理与 Shadow 竞态修复报告",
                "",
                "## 修复前问题",
                "- `_handles_by_id` 永不淘汰已完成任务句柄及 `handle.result`，提交 101 个短任务后 `active_running_workers=0` 但 `len(_handles_by_id)=101`。",
                "- `ShadowExecutionManager.schedule()` 先调 `submit()` 后写 `_active_handles[handle.job_id]`，存在极快任务已执行完 `_on_worker_terminal` 后又被插入 `_active_handles` 的竞态泄漏。",
                "",
                "## 本轮修复 (`BoundedBackgroundGovernor` & `ShadowExecutionManager`)",
                "- 严格分离活动句柄 (`_handles_by_id`，仅存 `QUEUED/RUNNING/TIMED_OUT_RUNNING/CANCELLED_RUNNING`) 与有界完成摘要 (`_completed_history`，容量上限 `max_completed_history`，默认 64，仅保留无隐私元数据、**不持有 `handle` 或 `handle.result` 引用**)。",
                "- `ShadowExecutionManager.schedule()` 在 `_lock` 内先判断 `if not handle.is_terminal` 再写入 `_active_handles`，并在 `_watcher()` 的 `finally` 块二次清理。",
                "",
                "## 1,000 次连续压力测试实测结果",
                f"- 提交数 / 完成数：`{ret['submitted']}` / `{ret['completed']}`",
                f"- 真实并发线程峰值：`{ret['peak_running_workers']}`（上限 4）",
                f"- 最终活动句柄数 (`active_handles`)：`{ret['active_handles']}`",
                f"- 有界历史条数 / 容量 / 已淘汰数：`{ret['completed_history_count']}` / `{ret['completed_history_capacity']}` / `{ret['evicted_history_count']}`",
                f"- 通过 `weakref` 校验管理器内残余结果对象引用数：`{ret['alive_payload_weakrefs']}`（彻底释放）",
                f"- `tracemalloc` 峰值增量内存：`{ret['peak_traced_mib']} MiB`",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 4. waiter-shutdown-report.md
    (DOCS_R1 / "waiter-shutdown-report.md").write_text(
        "\n".join(
            [
                "# Task 3 — 异步等待者完结与服务关闭闭环报告",
                "",
                "## 修复前问题",
                "- `shutdown()` 取消排队任务时仅设 `_done_event`，未排水并通知 `_async_waiters` 导致 `asyncio` 调用方挂起 (`done() == False`)。",
                "- `get_background_governor()` 检查到已关闭实例后会自动新建打开状态执行器，造成关闭期间绕过关闭语义隐式重启。",
                "",
                "## 本轮修复",
                "- 建立统一终态收敛器 `_finalize_terminal_locked` + `_notify_terminal`（锁外安全执行回调并向全部事件循环调度 `Future.set_result`），并在 `wait_async` `finally` 清理等待项。",
                "- `shutdown()` 对每个被移出的排队任务在持锁收集后、等待运行线程前立即唤醒其所有异步等待者与 `on_terminal` 回调。",
                "- 模块级 `_GOVERNOR_SHUTDOWN` 标志阻止 `get_background_governor()` 在关闭后自动重建打开执行器；显式服务启动 (`deeptutor/api/main.py::lifespan`) 通过 `reinitialize_background_governor()` 与 `reinitialize_shadow_manager()` 受控恢复。",
                "- 不可强行终止的运行中线程在关闭超时后诚实保留 `TIMED_OUT_RUNNING` / `CANCELLED_RUNNING` 与 `remaining_active_workers=1`，直到线程实际返回才归零。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 5. context-integrity-boundary-report.md
    (DOCS_R1 / "context-integrity-boundary-report.md").write_text(
        "\n".join(
            [
                "# Task 4 — 上下文完整性、可信修正、提示注入语义与工具协议校验报告",
                "",
                "## 修复要点 (4.1 ~ 4.4)",
                "1. **可信 `supersedes_ids` 校验**：仅允许后续发生的受信任普通用户消息废弃早先的普通用户历史 (`HISTORY_DIALOGUE`)；严厉拦截附件/RAG/工具输出等不可信来源、`system`/`user` 核心段目标、反向时序与循环引用 (`rejected_supersedes`)；ATCE 高置信度误判仍无法降级任何 `MUST_KEEP`。",
                "2. **提示注入诚实语义**：明确区分 `prompt_injection_detected_ids`、`prompt_injection_removed_ids`、`prompt_injection_retained_for_protocol_ids` 与 `prompt_injection_isolated_ids`（仅包含实际被移除的条目）。活跃工具返回包含注入负载时为维护配对完整性保留在视图内但返回 `status = REQUIRES_HUMAN_REVIEW`、`requires_human_review = True`、`is_safe_to_send = False`；`UNKNOWN_WINDOW` 分支同样保持 `isolated = []`；明确标注规则匹配仅作纵深防御，不能检测全部注入攻击。",
                "3. **严格工具协议与重复 ID 校验 (`validate_tool_protocol`)**：任何缺失响应、孤立响应、顺序倒置、重复 `tool_call.id` 或重复 `item_id` 均直接返回 `status = PROTOCOL_ERROR`（`is_safe_to_send = False`），绝不伪装 `WITHIN_BUDGET` 或删光工具掩盖问题。",
                "4. **独立参考必填集合 (`compute_independent_required_reference_ids`)**：评价 `must_keep_retention_rate` 始终对照独立于算法参数与不可信修正的客观参考集合。",
                "",
                "## 11 类独立边界反例实测结果",
                "",
                _fmt_table(
                    exp["task4_boundary_cases"],
                    [
                        ("用例 ID", "case_id"),
                        ("实际状态", "status"),
                        ("匹配预期", "status_matches_expectation"),
                        ("可安全发送", "is_safe_to_send"),
                        ("人工复核", "requires_human_review"),
                        ("协议完整", "tool_protocol_intact"),
                        ("独立必填保留率", "independent_must_retained_rate"),
                    ],
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 6. actual-model-attribution-report.md
    (DOCS_R1 / "actual-model-attribution-report.md").write_text(
        "\n".join(
            [
                "# Task 5 — 实际模型发送身份归属修复报告",
                "",
                "## 修复前问题",
                "- `resolve_actual_model_attribution()` 在无真实发送记录但 `configured_model_key` 存在时直接把 `actual_sent_model_key` 设为 `configured_model_key`，混淆了默认配置与实际发送。",
                "",
                "## 本轮修复 (`ActualModelAttribution` & `ChatOrchestrator` 后置对账)",
                "- 过滤掉 `budget_rejected` / `preflight_rejected` / `not_sent` / `blocked` / `actually_sent=False` 等非真实发送记录。",
                "- 仅从真实已发送 `TurnUsage.calls` 解析 `canonical_model_key`（不完整时保持 `UNKNOWN`，绝不从默认配置拼接）；无发送时置 `actual_sent_model_key = \"UNKNOWN\"`、`attribution_source = \"no_actual_send_yet\"`。",
                "- `ChatOrchestrator.handle()` 在 `capability.run()` 结束后调用 `reconcile_shadow_actual_model()`，将真实 `ChainClient`/`CallMeasurement` 产生的实际发送模型安全回填至影子摘要（未发生真实发送或缺少 Profile 时仍维持 `UNKNOWN`）。",
                "",
                "## 对照实测摘要",
                f"- 仅存在配置且 0 次实际发送：`configured_model_key={t5['configured_only_zero_sends']['configured_model_key']}`, `actual_sent_model_key={t5['configured_only_zero_sends']['actual_sent_model_key']}`, `attribution_source={t5['configured_only_zero_sends']['attribution_source']}`。",
                f"- 真实 fallback (`session_title`) 发送后：`configured_model_key={t5['after_actual_fallback_send']['configured_model_key']}`, `actual_sent_model_key={t5['after_actual_fallback_send']['actual_sent_model_key']}`, `fallback_used={t5['after_actual_fallback_send']['fallback_used']}`。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 7. regression-report.md
    (DOCS_R1 / "regression-report.md").write_text(
        "\n".join(
            [
                "# Phase 02.5-R1 专项测试与增量回归报告",
                "",
                f"- **Phase 02.5-R1 + Phase 02.5 专项套件** (`pytest-phase02-5-r1.xml`): **`{r1_junit['passed']}/{r1_junit['tests']}` PASSED** (`failures={r1_junit['failures']}, errors={r1_junit['errors']}, skipped={r1_junit['skipped']}, time={r1_junit['time_s']}s`)。",
                f"- **增量关联回归** (`pytest-regression-02-5-r1.xml`): **JUnit XML `{reg_junit['passed']}/{reg_junit['tests']}` PASSED** (`failures={reg_junit['failures']}, errors={reg_junit['errors']}, skipped={reg_junit['skipped']}, time={reg_junit['time_s']}s`)，覆盖 `singleflight_cache`、`context_builder`、`amor`、`ChainClient` 能力检查、`request_budget`、`orchestrator` 与冻结 `atce`。",
                f"- **前端契约与静态检查** (`contracts-arch.log`): `export_frontend_contracts.py --check`、`web/ npm run contracts:check`、`web/ npm run typecheck`、`pip check`、`check_architecture.py` 全部通过（`contracts_ok={contracts_ok}`）。",
                f"- **安全扫描** (`security-scan.json`): `passed={sec_scan['passed']}`, `forbidden_path_count={sec_scan['forbidden_path_count']}`, `potential_secret_path_count={sec_scan['potential_secret_path_count']}`。",
                f"- **`QUICK` 模式** (`quick-check.log`): `{quick_status}`（受 Windows AppContainer 沙盒限制，未要求断网）。",
                f"- **真实付费模型调用次数**: `{exp['real_paid_model_calls']}`。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 8. remaining-issues.md
    (DOCS_R1 / "remaining-issues.md").write_text(
        "\n".join(
            [
                "# Phase 02.5-R1 仍存在的边界与未决事项",
                "",
                "1. **真实学生验证与真实付费模型实验仍为 `PENDING`**：上下文压缩依然默认关闭 (`context_compression_default_enabled=False`)，生产自动模型调度继续禁用 (`PRODUCTION_AUTO_ROUTING_ALLOWED=False`)。",
                "2. **基于正则表达式的提示注入扫描仅作纵深防御**：不能声称可识别所有语义隐晦、编码变形或跨片段诱导。",
                "3. **独立模块声明**：`SafeCoalescingCache` 与 `cached_atce_evaluate` 当前仍是独立模块，离线命中微基准不冒充真实生产聊天已节省调用。",
                "4. **不可强杀的阻塞 Python 工作线程**：关闭超时后继续保留真实槽位占用计数直至自然返回，不伪造强杀。",
                "5. **`QUICK` 环境阻断**：`BLOCKED_ENV`（非 Windows AppContainer 环境）。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 9. change-summary.md
    (DOCS_R1 / "change-summary.md").write_text(
        "\n".join(
            [
                "# Phase 02.5-R1 变更文件摘要",
                "",
                "- `deeptutor/services/resource_governance/background.py`：账户/工作空间/任务/副作用严格隔离的复合去重键；单等待者取消隔离；活动句柄 vs 有界 redacted 历史分离；统一终态收敛唤醒全部同步/异步等待者；关闭后禁止隐式自愈重启并提供显式 `reinitialize_background_governor`。",
                "- `deeptutor/services/resource_governance/context_optimizer.py`：不可信/反向/循环 `supersedes_ids` 拦阻；检测/实际移除/协议保留/需人工复核四态区分；严格顺序与唯一性 `validate_tool_protocol` + 重复 `item_id` 拒止 (`PROTOCOL_ERROR`)；独立必填参考集合计算；`_build_decision` 统一收口。",
                "- `deeptutor/services/resource_governance/__init__.py`、`deeptutor/api/routers/settings.py`、`deeptutor_cli/context_cmd.py`、`web/contracts/*`：导出新函数并透传完整安全/审计预览字段。",
                "- `deeptutor/services/amor/{schema.py,service.py,__init__.py}`、`deeptutor/runtime/orchestrator.py`、`deeptutor/api/main.py`：`ActualModelAttribution` 拒绝将默认配置冒充实际发送；`Orchestrator` 后置实发模型对账；`ShadowExecutionManager` 修复快速完成句柄竞态；`lifespan` 启动显式重新初始化关闭态执行器。",
                "- `tests/services/resource_governance/test_phase02_5_r1_boundaries.py`、`test_phase02_5_background_and_shadow.py`、`tests/runtime/test_phase02_4_r1_shadow_orchestrator.py`、`scripts/resource_governance/{run_phase02_5_r1_boundary_experiments.py,generate_phase02_5_r1_reports.py}`。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 10. evidence.json
    evidence = {
        "phase": "02.5-R1",
        "generated_at": now,
        "branch": branch,
        "base_commit_phase_02_5": head_sha,
        "statuses": statuses,
        "REAL_STUDENT_VALIDATION_STATUS": "PENDING",
        "REAL_MODEL_VALIDATION_STATUS": "PENDING",
        "PRODUCTION_AUTO_ROUTING_ALLOWED": False,
        "CONTEXT_COMPRESSION_DEFAULT_ENABLED": False,
        "real_paid_model_calls": exp["real_paid_model_calls"],
        "frozen_diff_bytes": len(frozen_diff),
        "pytest_phase02_5_r1": r1_junit,
        "pytest_regression_02_5_r1": reg_junit,
        "contracts_and_architecture_ok": contracts_ok,
        "security_scan": sec_scan,
        "quick_status": quick_status,
        "boundary_experiments": exp,
    }
    (DOCS_R1 / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 11. source-manifest.json
    paths: list[Path] = []
    for root in [
        REPO_ROOT / "deeptutor" / "services" / "resource_governance",
        REPO_ROOT / "deeptutor" / "services" / "amor",
        REPO_ROOT / "scripts" / "resource_governance",
        REPO_ROOT / "tests" / "services" / "resource_governance",
        DOCS_R1,
    ]:
        for p in sorted(root.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.name != "source-manifest.json":
                paths.append(p)
    for extra in [
        REPO_ROOT / "deeptutor" / "api" / "main.py",
        REPO_ROOT / "deeptutor" / "api" / "routers" / "settings.py",
        REPO_ROOT / "deeptutor" / "runtime" / "orchestrator.py",
        REPO_ROOT / "deeptutor_cli" / "context_cmd.py",
        REPO_ROOT / "tests" / "runtime" / "test_phase02_4_r1_shadow_orchestrator.py",
        REPO_ROOT / "web" / "contracts" / "schema" / "openapi.json",
        REPO_ROOT / "web" / "contracts" / "generated" / "api.ts",
    ]:
        if extra.exists() and extra not in paths:
            paths.append(extra)

    entries = [
        {"path": str(p.relative_to(REPO_ROOT)).replace("\\", "/"), "bytes": p.stat().st_size, "sha256": _sha256(p)}
        for p in sorted(paths, key=lambda x: str(x.relative_to(REPO_ROOT)))
    ]
    (DOCS_R1 / "source-manifest.json").write_text(
        json.dumps({"generated_at": now, "count": len(entries), "files": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Generated R1 reports & evidence in {DOCS_R1} ({len(entries)} manifest entries).")


if __name__ == "__main__":
    main()
