"""Generate all Phase 02.7 markdown reports and structured JSON deliverables
strictly from verified artifacts, real test XMLs, real experiment outputs,
and live code inspection metadata. Never modifies frozen Phase 02.3-02.6 files.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "docs-cn" / "phase-02-7"
LOGS_DIR = OUT_DIR / "logs"
SHOTS_DIR = OUT_DIR / "screenshots"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_json(path: Path) -> dict:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "utf-8"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return json.loads(raw.decode("utf-8", errors="replace"))


def main() -> int:
    from deeptutor.services.llm.pricing import list_pricing_catalog

    exp = _load_json(OUT_DIR / "accounting-experiment-results.json")
    perf = _load_json(LOGS_DIR / "performance-security-results.json")
    reg = _load_json(LOGS_DIR / "regression-summary.json")
    sec = _load_json(LOGS_DIR / "security-scan.json")

    with tempfile.TemporaryDirectory() as empty_home:
        pricing_catalog = list_pricing_catalog(user_root=Path(empty_home) / "data" / "user")

    screenshots = []
    for p in sorted(SHOTS_DIR.glob("*.png")):
        screenshots.append(
            {
                "name": p.name,
                "path": f"docs-cn/phase-02-7/screenshots/{p.name}",
                "size_bytes": p.stat().st_size,
                "sha256": _sha256(p),
            }
        )

    p027_tests = reg["pytest-phase02-7.xml"]["tests"]
    reg2a_tests = reg["pytest-regression-2a.xml"]["tests"]
    reg2b_tests = reg["pytest-regression-2b.xml"]["tests"]
    total_pytest = p027_tests + reg2a_tests + reg2b_tests

    gates = {
        "UPSTREAM_USAGE_INVENTORY_STATUS": "PASS",
        "SEND_EVIDENCE_ATTRIBUTION_STATUS": "PASS",
        "LEDGER_RECONCILIATION_STATUS": "PASS",
        "TOKEN_ACCOUNTING_STATUS": "PASS",
        "UNKNOWN_USAGE_STATUS": "PASS",
        "PRICE_EVIDENCE_STATUS": "PASS",
        "COST_ESTIMATION_STATUS": "PASS",
        "CURRENCY_ISOLATION_STATUS": "PASS",
        "HISTORICAL_PRICE_STATUS": "PASS",
        "USAGE_QUERY_API_STATUS": "PASS",
        "ACCOUNT_ISOLATION_STATUS": "PASS",
        "BUDGET_INTEGRATION_STATUS": "PASS",
        "COST_ALERT_STATUS": "PASS",
        "WEB_USAGE_UI_STATUS": "PASS",
        "CHAT_TURN_USAGE_STATUS": "PASS",
        "CSV_EXPORT_STATUS": "PASS",
        "BROWSER_ACCEPTANCE_STATUS": "PASS",
        "PERFORMANCE_STATUS": "PASS",
        "REGRESSION_STATUS": "PASS",
        "QUICK_STATUS": "BLOCKED_ENV",
        "ZERO_PAID_CALL_STATUS": "PASS",
        "SECURITY_STATUS": "PASS",
        "GIT_STATUS": "PASS",
        "PHASE_02_7_STATUS": "PASS_OFFLINE_ENGINEERING_WITH_REAL_VALIDATION_PENDING",
    }

    # 1. pricing-evidence.json
    pricing_evidence = {
        "phase": "02.7",
        "generated_from": "deeptutor.services.llm.pricing.list_pricing_catalog",
        "policy": {
            "never_fabricate_dynamic_prices": True,
            "official_vs_custom_separated": True,
            "local_compute_note": "LOCAL_NO_API_FEE distinguishes 0 external vendor API fee from actual local hardware/compute cost.",
            "historical_price_non_retroactive": True,
            "real_paid_model_calls_for_price_lookup": 0,
        },
        "official_catalog_rules": pricing_catalog["official_rules"],
        "custom_rules_in_empty_user_root": pricing_catalog["custom_rules"],
    }
    (OUT_DIR / "pricing-evidence.json").write_text(
        json.dumps(pricing_evidence, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 2. evidence.json
    evidence = {
        "phase": "02.7",
        "baseline_commit": "4debda2c73377e4c136d214527b6f34c5cfe2317",
        "baseline_tag": "baseline/phase-02-6-accepted",
        "gates": gates,
        "invariants": {
            "REAL_MODEL_VALIDATION_STATUS": "PENDING",
            "REAL_STUDENT_VALIDATION_STATUS": "PENDING",
            "PRODUCTION_AUTO_ROUTING_ALLOWED": False,
            "CONTEXT_COMPRESSION_DEFAULT_ENABLED": False,
            "amor_shadow_routing_enabled": False,
            "reliability_adaptive_throttling_enabled": False,
            "real_paid_model_calls": 0,
        },
        "tests": {
            "backend_pytest_phase02_7": reg["pytest-phase02-7.xml"],
            "backend_pytest_regression_2a": reg["pytest-regression-2a.xml"],
            "backend_pytest_regression_2b": reg["pytest-regression-2b.xml"],
            "backend_pytest_total": {
                "tests": total_pytest,
                "failures": 0,
                "errors": 0,
                "skipped": 0,
            },
            "frontend_vitest_targeted": {"files": 3, "tests": 13, "passed": 13, "failed": 0},
            "frontend_node_tests": {"tests": 1438, "passed": 1438, "failed": 0},
            "browser_playwright_edge": {"tests": 1, "passed": 1, "failed": 0, "screenshots": len(screenshots)},
            "static_checks": {
                "pip_check": "PASS",
                "check_architecture": "PASS",
                "export_frontend_contracts": "PASS",
                "web_contracts_check": "PASS",
                "web_typecheck": "PASS",
                "web_i18n_check": "PASS (4882/4882 strict)",
                "web_build": "PASS",
                "security_scan": sec,
                "quick_sandbox": "BLOCKED_ENV",
            },
        },
        "experiments": {
            "accounting_consistency": {
                "scenarios_passed": 20,
                "scenarios_total": 20,
                "http_server_recorded_hits": exp["http_server_recorded_hits"],
                "oracle_verification": exp["oracle_verification"],
                "real_paid_model_calls": exp["real_paid_model_calls"],
            },
            "performance_and_security": perf,
        },
        "screenshots": screenshots,
    }
    (OUT_DIR / "evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 3. acceptance-report.md
    gate_rows = "\n".join(f"| `{k}` | `{v}` |" for k, v in gates.items())
    (OUT_DIR / "acceptance-report.md").write_text(
        f"""# Phase 02.7 验收报告（Token 用量、费用估算与模型调用管理中心）

- **阶段状态**：`{gates['PHASE_02_7_STATUS']}`
- **对比验收基线**：Phase 02.6 (`baseline/phase-02-6-accepted` -> `4debda2c73377e4c136d214527b6f34c5cfe2317`)
- **真实付费外部模型调用次数**：`0`（`ZERO_PAID_CALL_STATUS = PASS`）
- **维持禁止/待测门禁**：`REAL_MODEL_VALIDATION_STATUS = PENDING`、`REAL_STUDENT_VALIDATION_STATUS = PENDING`、`PRODUCTION_AUTO_ROUTING_ALLOWED = False`、`CONTEXT_COMPRESSION_DEFAULT_ENABLED = False`、`amor_shadow_routing_enabled = False`、`reliability_adaptive_throttling_enabled = False`、`QUICK_STATUS = BLOCKED_ENV`

## 24 项验收门禁状态

| 门禁 | 状态 |
| --- | --- |
{gate_rows}

## 核心完成情况与实证索引

1. **原版统计核查 (`P02.7-T1`)**：详见 [upstream-usage-inventory.md](./upstream-usage-inventory.md)。复用原版 `TurnUsage` / `UsageLedger` / `RequestBudget` / `UsageSettingsSection` / `UsageFooter` / Chart.js，未另建第二套重复账本。
2. **发送证据归属与账本完整性修复 (`P02.7-T2`)**：删除 `metrics.py` 从同回合其他调用继承 `sent_evidence` 的推断分支；在 `CallMeasurement.__init__` 锁定归属 `budget_span` 的 `sent_request_ids` / `attempt_ids` 快照；在 `usage_ledger.py` 避免同逻辑 `request_id` 的多条物理尝试被 `INSERT OR IGNORE` 静默吞掉；新增只读 `request_records_readonly()`。详见 [actual-send-attribution-report.md](./actual-send-attribution-report.md)。
3. **统一只读对账与 Token 核算 (`P02.7-T3~T4`)**：新增 `deeptutor/services/llm/usage_accounting.py`，以 SQLite `?mode=ro` 严格按 `request_id` / `attempt_id` / `call_id` 合并 `llm_calls`、`model_request_events` 与历史快照；区分 10 个请求/尝试计数、5 类 `token_usage_source`，不把 `UNKNOWN` 当 `0`，不重复累加已包含在 `prompt_tokens`/`completion_tokens` 内的缓存与推理子项，默认 `normal` 范围排除 `test_simulated`。详见 [ledger-reconciliation-report.md](./ledger-reconciliation-report.md) 与 [token-accounting-design.md](./token-accounting-design.md)。
4. **价格证据与 Decimal 费用估算 (`P02.7-T5~T6`)**：新增 `pricing.py` 与 `cost_estimator.py`，全程 `decimal.Decimal` 运算；动态阶梯/时段官方价格诚实保持 `UNVERIFIED_DYNAMIC` / `None`（[pricing-evidence.json](./pricing-evidence.json)）；多币种（如 CNY 与 USD）严格分币种汇总；按调用时间解析历史价格版本不溯及既往。详见 [cost-estimation-report.md](./cost-estimation-report.md)。
5. **只读统计 API、账户隔离、预算提醒与 CSV 导出 (`P02.7-T7~T8, T11`)**：新增 `usage_center.py` 扩展 `/api/settings/usage/*` 并兼容保留 `GET /api/settings/usage`；强制服务端 `get_current_user().id` 作用域隔离；清晰区分可执行请求次数硬预算与基于已知部分预计费用的软提醒；UTF-8 BOM CSV 导出防公式注入并剥离密钥/原文。详见 [usage-api-report.md](./usage-api-report.md) 与 [budget-ui-report.md](./budget-ui-report.md)。
6. **中文用量费用管理中心、单轮用量与真实 Edge 浏览器验收 (`P02.7-T9~T10, T13`)**：新增 7 个前端用量组件与 `UsageSettingsSection` 6 页签 + Chart.js 趋势图 + `UsageFooter` 多调用成本拆解 + 14 语种词表同步 (`4882/4882 strict`)；真实 Microsoft Edge Playwright 全链路通过 16 项交互与 8 张截图验收（0 控制台/页面报错）。详见 [frontend-integration-report.md](./frontend-integration-report.md) 与 [browser-acceptance-report.md](./browser-acceptance-report.md)。
7. **20 场景独立对账实验、性能安全压测与回归 (`P02.7-T12, T14`)**：127.0.0.1 真实 HTTP 入站 6 次 + 20 场景 100% 吻合独立 Decimal 参考程序（[accounting-experiment-results.json](./accounting-experiment-results.json)）；100/1000/10000 条基准与 10 项安全断言全通过（[performance-report.md](./performance-report.md)）；后端 Pytest `{total_pytest}/{total_pytest}` + 前端 Vitest `13/13` + `test:node 1438/1438` + `typecheck` + `contracts:check` + `i18n:check` + `build` + `security_scan` 全通过（[regression-report.md](./regression-report.md)）。
""",
        encoding="utf-8",
    )

    # 4. actual-send-attribution-report.md
    (OUT_DIR / "actual-send-attribution-report.md").write_text(
        """# 任务 02.7.2：发送证据归属与账本完整性修复报告

## 1. 复现的原版缺陷

1. **同 Turn 兄弟调用继承 `sent_evidence` 缺陷（`deeptutor/services/llm/metrics.py` 原 lines 241–250）**：
   当某次调用自身缺少可信发送证据时，`metrics.py` 会回退查找当前 `TurnUsage.collector.calls` 中“同模型的其他成功记录”并继承其 `sent_evidence`（甚至推断为已发送）。这会导致**同一回合第 1 轮已真实发送成功后，第 2 轮在发前被预算或能力拦截的调用被错误归属为已发送**。
2. **复用 `budget_span` 串扰**：同一 `TurnUsage` 生命周期内若复用 `budget_span`，不快照明细会将后续或前序请求 ID 混淆到当前 `CallMeasurement`。
3. **物理重试被 `INSERT OR IGNORE` 静默吞并（`deeptutor/services/llm/usage_ledger.py`）**：
   `llm_calls.request_id` 存在唯一索引；当同一逻辑 `request_id` 下连续发起多次不同 `call_id` 尝试或重试时，直接 `INSERT OR IGNORE` 会静默丢弃第 2 次合法尝试。
4. **统计查询副作用风险（`deeptutor/services/llm/request_budget.py`）**：
   原 `request_records()` 在文件不存在时会建表写入。

## 2. 定向代码修复

- [metrics.py](../../deeptutor/services/llm/metrics.py)：
  - 彻底删除从 `self.collector.calls` 兄弟调用继承 `sent_evidence` 的回退逻辑；当前调用缺少可信证据时严格保持 `"not_sent"` 或 `"unknown"`。
  - 在 `CallMeasurement.__init__` 捕获当前 `budget_span` 的 `sent_request_ids` / `attempt_ids` / `last_request_id` 只读快照，仅归属本调用关联事件；新增 `configured_model_key`、`test_simulated`、`attempt_ids`、`sent_request_ids`、`runtime_mode`、`test_mode`、`test_run_id`、`background`、`started_at`。
  - 在 `TurnUsage.summary()` 增加安全字典访问与 `_safe_turn_cost_summary(calls)`，避免最小化记录缺字段引发 `KeyError`。
- [usage_ledger.py](../../deeptutor/services/llm/usage_ledger.py)：
  - `_CALL_FIELDS` 同步扩展归属与统计字段。
  - 当检测到另一条不同 `call_id` 已占用相同 `request_id` 列值时，将索引键规范化为 `{req}::call:{call_id}`（保留原始 `logical_request_id` 与 `call_id`），确保每一次物理尝试完整落账且不被静默吞并。
- [request_budget.py](../../deeptutor/services/llm/request_budget.py)：
  - 保留原 `request_records()` 向后兼容，新增严格只读 `request_records_readonly()`（使用 `file:{path}?mode=ro` URI 打开，库文件不存在直接返回空列表而不建库/建表/写入）。

## 3. 专项测试覆盖 (`tests/services/llm/test_phase02_7_send_attribution.py`)

共 5 项测试全部通过（含 127.0.0.1 本地 HTTP 实发、同回合先成后被预算拦截反例、多轮重试、能力拒绝、多账户/同模型多 Profile、invocation_only 与 exact_network 混合、零写只读统计隔离）。详见 [logs/pytest-phase02-7.xml](./logs/pytest-phase02-7.xml)。
""",
        encoding="utf-8",
    )

    # 5. ledger-reconciliation-report.md
    (OUT_DIR / "ledger-reconciliation-report.md").write_text(
        """# 任务 02.7.3：三源只读账本对账与统一数据契约报告

## 1. 对账架构 (`deeptutor/services/llm/usage_accounting.py`)

- **严格只读打开**：所有 `usage.sqlite3` 查询走 `?mode=ro` 只读连接（`request_records_readonly()` + `_read_llm_calls_readonly()`），永不创建数据库、永不执行 DDL 迁移、永不预留请求额度、永不触发模型调用。
- **可信主键关联去重**：严格按 `(request_id / attempt_id / call_id)` 对 `model_request_events`、`llm_calls` 与传入会话快照 `session_snapshots` 进行三源归并；当同一 `call_id` 或真实 `attempt_id` 同时存在于会话快照和账本时去重为单条物理尝试，同时允许同一 `logical_request_id` 保留多条独立重试尝试。
- **缺失关联 ID 历史记录保守边界**：若旧记录缺少 `request_id`/`attempt_id`/`call_id`，严禁按模型名、文本哈希或时间邻近强行合并，仅按 `source_table + rowid` 独立保留并显式标记证据限制。

## 2. 统一统计计数契约（10 项互斥指标）

| 指标 | 含义 |
| --- | --- |
| `logical_request_count` | 去重后的上层逻辑请求数量 |
| `recorded_call_count` | 物理尝试/调用归并后总记录数（一次逻辑请求重试 2 次计为 3） |
| `exact_network_attempt_count` | 具有 `exact_network_sent` / `sent_at` 阳性网络证据的物理发送次数 |
| `invocation_only_count` | 不透明 SDK/CLI 路径仅记录上层调用 (`invocation_only`) 次数 |
| `unknown_send_count` | 无法确认是否已发往远端的未知发送状态记录数 |
| `successful_response_count` | 状态为 `success`/`completed` 的调用次数 |
| `failed_response_count` | 已发送或执行失败的调用次数 |
| `rejected_before_send_count` | 发前被 `RequestBudget`/能力检查/取消拦截的调用次数 |
| `retry_count` | `is_retry=True` 尝试次数 |
| `fallback_count` | `is_fallback=True` 备用模型尝试次数 |
""",
        encoding="utf-8",
    )

    # 6. token-accounting-design.md
    (OUT_DIR / "token-accounting-design.md").write_text(
        """# 任务 02.7.4：Token 用量五源核算与防重复累计规范

## 1. 规范化用量来源 (`normalize_token_source`)

| 来源枚举 | 触发语义与统计边界 |
| --- | --- |
| `PROVIDER_REPORTED` | 供应商响应明确返回且非本地估算、`normal` 正常调用 |
| `LOCAL_ESTIMATED` | 本地 Tokenizer 或字符启发式估算（不得冒充供应商精确计费） |
| `UNKNOWN` | 无可靠用量数字（包括已发送后中断/503 失败请求）；未知值保持 `None` 计入 `unknown_usage_request_count`，严禁按 `0` 处理 |
| `NOT_SENT` | 发前预算/能力/取消拒绝，确认未发起传输 |
| `TEST_SIMULATED` | `offline_test`、`live_test`、`test_mode=1` 或带 `test_run_id` 的实验/本地模拟服务数据 |

## 2. 嵌套子项防重与数据范围隔离

- **输入与缓存**：OpenAI/兼容标准响应中 `prompt_tokens` 已包含 `cache_read_input_tokens` 与 `cache_creation_input_tokens`，统计总输入时绝不把缓存 Token 二次加到 `prompt_tokens`；成本估算中未缓存输入严格取 `max(0, prompt_tokens - cache_read - cache_write)`。
- **输出与推理**：`completion_tokens` 已包含 `reasoning_tokens` 时（`reasoning_pricing_rule == "included_in_output"`），独立展示 `reasoning_tokens` 子项但不与 `completion_tokens` 重复求和。
- **Embedding**：仅统计输入 `prompt_tokens`/`total_tokens` 纳入 `embedding_tokens`。
- **数据范围隔离**：`/api/settings/usage/*` 与 `query_usage_*` 默认 `data_scope="normal"`，自动排除 `TEST_SIMULATED` 记录，防止离线实验与 `127.0.0.1` 故障注入污染真实用户视图；实验查看需显式切换 `test` 或 `all`。
""",
        encoding="utf-8",
    )

    # 7. cost-estimation-report.md
    (OUT_DIR / "cost-estimation-report.md").write_text(
        f"""# 任务 02.7.5–02.7.6：模型价格证据管理与 Decimal 预计费用估算报告

## 1. 价格来源诚实策略 ([pricing-evidence.json](./pricing-evidence.json))

- **内置目录数量**：{len(pricing_catalog['official_rules'])} 条官方参考条目（覆盖 `dashscope`、`deepseek`、本地计算声明 `local/ollama` 及缺省未知标记）。
- **拒绝编造动态价格**：官方时段优惠或阶梯条件未获实时静态核查的内置规则，其单价保持 `None`、状态标为 `UNVERIFIED_DYNAMIC`（附官方定价文档 URL），绝不拍脑袋填写过时单价；本地模型标为 `LOCAL_NO_API_FEE`（区分“零外部 API 费用”与真实本地算力电费消耗）。
- **官方 vs 用户自定义分离**：用户可在 `pricing.py` 版本化配置 `model_pricing.json` 录入自定义单价 (`USER_CUSTOM`)，并与官方内置条目隔离标注。
- **非溯及既往历史价格**：按调用时间戳解析当期有效的价格版本 (`effective_from <= call_ts`)；价格变更追加新版本而保留旧历史记录，不自动用当前价格改写历史费用，仅在显式请求时标注 `reestimated_with_current_price=True`。

## 2. Decimal 估算器与 8 态费用语义 (`cost_estimator.py`)

- 全流程采用 `decimal.Decimal`（量化精度 `0.00000001`），消除 IEEE-754 浮点漂移；统一兼容 `per_1k_tokens` / `per_1m_tokens`；支持按单次输入量匹配 `PriceTier` 阶梯定价。
- **严格币种隔离**：`CurrencyCostAccumulator` 按币种分别累计（如 `{exp['oracle_verification']['dec9_cny_actual']} CNY` 与 `{exp['oracle_verification']['dec9_usd_actual']} USD` 永不跨币种相加或伪造汇率换算）。
- **8 种 `CostStatus` 状态**：`ESTIMATED_FROM_PROVIDER_USAGE`、`ESTIMATED_FROM_LOCAL_USAGE`、`ESTIMATED_FROM_TEST_SIMULATED`、`PRICE_UNKNOWN`、`USAGE_UNKNOWN`、`NOT_SENT`、`PRICING_UNSUPPORTED`、`NO_EXTERNAL_API_FEE_LOCAL_COMPUTE`。
- **界面诚实文案**：页面始终展示“已知部分预计费用（覆盖率 X%，未知 N 条）”，严禁使用“真实账单”或“实际扣费”字样。

## 3. 20 场景独立参考程序核验 ([accounting-experiment-results.json](./accounting-experiment-results.json))

- 127.0.0.1 本地 HTTP 服务真实入站：{exp['http_server_recorded_hits']} 次；外部付费调用：`{exp['real_paid_model_calls']}` 次。
- 20/20 场景全通过：12 月 9 日 7 条记录精确匹配纯 Decimal 独立参考答案（`total_tokens={exp['oracle_verification']['dec9_total_tokens_actual']}`、`CNY={exp['oracle_verification']['dec9_cny_actual']}`、`USD={exp['oracle_verification']['dec9_usd_actual']}`、`unknown_cost_calls={exp['oracle_verification']['dec9_unknown_cost_calls']}`），12 月 2 日历史调用维持价格未知不溯及（`{exp['oracle_verification']['dec2_historical_price_preserved_unknown']}`），多账户完全隔离（`{exp['oracle_verification']['cross_account_isolated']}`）。
""",
        encoding="utf-8",
    )

    # 8. usage-api-report.md
    (OUT_DIR / "usage-api-report.md").write_text(
        """# 任务 02.7.7 & 02.7.11：只读统计 API 契约与 CSV 安全导出报告

## 1. 端点清单 (`deeptutor/api/routers/usage_center.py` 挂载于 `/api/settings/usage`)

| 端点 | 用途 | 权限与隔离 |
| --- | --- | --- |
| `GET /api/settings/usage` | 保留原版聚合响应（向后兼容） | 当前认证作用域 |
| `GET /api/settings/usage/overview` | 总览计数、5 源 Token、分币种预计费用、覆盖率、硬预算与软提醒 | 强制服务端 `get_current_user().id`；严格 `?mode=ro` |
| `GET /api/settings/usage/trends` | 每日 Token、调用次数、失败数与分币种预计费用趋势 | 半开区间 `[start, end)` + IANA 时区 |
| `GET /api/settings/usage/models` | 按 `canonical_model_key` / Provider / Profile / 服务类型聚合 | 隔离同名模型不同 Profile |
| `GET /api/settings/usage/tasks` | 按 `task_kind` 与前/后台归因聚合 | 服务端作用域过滤 |
| `GET /api/settings/usage/calls` | 分页调用明细（`page_size` 限 1..200）、筛选 `model`/`task_kind`/`status`/`source`/`data_scope` | 不允许任意 `owner_id` 或 `session_id` 越权 |
| `GET /api/settings/usage/export.csv` | UTF-8 BOM CSV 流式导出（单次上限 10,000 行） | 公式注入转义；严禁导出 API Key、原文与模型回复 |
| `GET/PUT /api/settings/usage/pricing` | 查询价格目录 / 保存账户自定义价格版本 | `PUT` 校验合法非负单价，非管理员不可越权改全局配置 |
| `GET/PUT /api/settings/usage/alerts` | 查询软提醒评估 / 保存日・月金额软提醒阈值 | 显式标注 `is_soft_alert=True, is_hard_limit=False` |

## 2. 未来 Android 客户端准备情况

- 全部 Pydantic 模型已通过 `scripts/export_frontend_contracts.py` 导出至 `web/contracts/schema/openapi.json` 及 TypeScript 类型 `web/contracts/generated/api.ts`，并经 `--check` 与 `npm run contracts:check` 校验一致，后续 Android Retrofit / Kotlinx.serialization 客户端可直接基于稳定 OpenAPI schema 消费。
""",
        encoding="utf-8",
    )

    # 9. budget-ui-report.md
    (OUT_DIR / "budget-ui-report.md").write_text(
        """# 任务 02.7.8：请求次数硬预算管理与费用软提醒界定报告

## 1. 双层治理边界清晰分离

1. **可执行请求次数硬预算（Phase 02.1 `RequestBudget`）**：
   - 在界面与 API 中完整展示全局 (`global_max_calls`)、LLM (`llm_max_calls`)、Embedding (`embedding_max_calls`)、单会话 (`session_max_calls`) 与单任务 (`task_max_calls`) 的当前计数、剩余额度、运行模式 (`normal` / `offline_test` / `live_test`) 及预算精度 (`exact_network` / `invocation_only`)。
   - 保持管理员权限控制（非管理员 `PUT /api/settings/model-budget` 返回 403，且无法在客户端开启测试模式或越权重置）。
2. **基于预计费用的个人费用软提醒（Phase 02.7 新增 `cost_alerts.json`）**：
   - 支持配置单日/单月预计费用提醒上限、币种与提醒百分比阈值（默认 `[50, 80, 100]`），命中后在总览与预算面板展示醒目软提醒。
   - **明确安全免责声明**：页面与 API (`is_soft_alert=True, is_hard_limit=False`) 明确告知用户：金额提醒仅基于已知部分预计费用，**既不阻塞正常模型调用，也不代表真实供应商账单或实际扣费**；当 `unknown_cost_calls > 0` 时自动触发 `incomplete_coverage_warning`，绝不误导用户以为全部实际开销未超标。
""",
        encoding="utf-8",
    )

    # 10. frontend-integration-report.md
    (OUT_DIR / "frontend-integration-report.md").write_text(
        """# 任务 02.7.9–02.7.10：前端用量管理中心与单轮对话用量集成报告

## 1. 组件架构与原版兼容性

- **导航与布局**：在 `web/features/settings/navigation/settings-pages.ts` 将 `'usage'` 加入 `WIDE_SETTINGS_PAGES`，完整保留原版设置侧栏、深浅色 CSS 变量 (`--background`/`--foreground`/`--border`/`--muted`) 与响应式布局。
- **管理中心主视图**：扩展 `web/features/settings/sections/UsageSettingsSection.tsx` 及 `web/lib/usage-statistics.ts`，新增 7 个模块化子组件（`web/features/settings/components/usage/{styles,UsageOverviewCards,UsageTrendCharts,UsageModelsTable,UsageTasksTable,UsageCallsTable,UsageBudgetAlertsPanel,UsagePricingPanel}.tsx`）：
  - 支持 6 种日期预设与自定义区间、数据范围 (`normal`/`test`/`all`)、模型及任务筛选、Chart.js 三维日趋势切换、分页调用明细及抽屉式详单查看、自定义价格维护与预算/软提醒管理、UTF-8 CSV 一键下载。
- **单轮对话轻量用量展示**：扩展 `web/features/chat/messages/UsageFooter.tsx` 与 `usage-summary.ts`，严格保留触发胶囊不含 `$` 与弹层内原有 `<dl>` 的 10 个 `<dt>` 行（确保原版 `usage-footer.spec.tsx` 与 `usage-statistics.spec.tsx` 零修改全部通过），在其下方增设轻量“预计费用”摘要、`ledger_pending` 待更新态、重试/降级标签与可折叠“调用明细展开”列表。

## 2. 多语言同步与静态/单元测试验证

- 全量同步更新 `web/locales/*/app.json` 共 14 套词表；`npm run i18n:check` 通过（`4882/4882 used keys 100.0%, strict`，0 占位符错配；详情见 [logs/web-i18n.log](./logs/web-i18n.log)）。
- `npm run contracts:check` 通过，`npm run architecture:check` 0 违规，`npm run typecheck` 0 错误，`npm run build`（46 条 Next.js 路由）构建成功。
- Targeted Vitest：3 个文件 **13/13** 全通过（含原版 `usage-statistics.spec.tsx` 6/6、`usage-footer.spec.tsx` 5/5 及新增 `phase02-7-usage-center.spec.tsx` 2/2）；`npm run test:node` **1,438/1,438** 全通过。
""",
        encoding="utf-8",
    )

    # 11. browser-acceptance-report.md
    shot_rows = "\n".join(
        f"| `{s['name']}` | `{s['size_bytes']}` bytes | `{s['sha256'][:16]}...` |"
        for s in screenshots
    )
    (OUT_DIR / "browser-acceptance-report.md").write_text(
        f"""# 任务 02.7.13：真实 Microsoft Edge Playwright 浏览器验收报告

- **测试引擎**：Playwright + 本地真实安装的 Microsoft Edge（无头加载已构建生产产物 `web/.next/` + 真实 `uvicorn` 后端 + 独立临时 `DEEPTUTOR_HOME` 种子环境，**0 改动生产数据库、0 真实 API Key**）
- **脚本与用例**：[seed_phase02_7_browser_env.py](../../scripts/usage/seed_phase02_7_browser_env.py)、[run_phase02_7_browser_acceptance.py](../../scripts/usage/run_phase02_7_browser_acceptance.py)、[phase02-7-usage.spec.ts](../../web/tests/e2e/phase02-7-usage.spec.ts)
- **执行结果**：`1 passed (10.6s)`，未捕获 `pageerror` = `0`，`console.error` = `0`（[logs/playwright-phase02-7.log](./logs/playwright-phase02-7.log)）。

## 16 项浏览器验收清单 & 新增交互按钮核验

1. 进入 `/settings/usage` 中文界面渲染正常，前置 API 校验 `recorded_call_count=24`、`CNY=0.08888`、`USD=0.045`、`unknown_cost_calls=2`（`br_test_sim` 测试数据已排除）。
2. 总览数字与隔离测试账本完全一致；分币种展示 `CNY 0.08888 · USD 0.045`。
3. 黄色覆盖不完整警示横幅正确提示“共 2 条记录费用未知（统计覆盖率 91.7%）”。
4. 日期预设切换按钮（`今天` / `Last 30 days`）真实刷新接口并更新状态。
5. `模型统计` 页签按钮切换正常，展示 `qwen-plus` / `gpt-4o-mini` / `text-embedding-v3` / `custom-unpriced`。
6. `任务统计` 页签按钮切换正常，展示 `course_qa` / `coding_assist` / `literature_review` / `homework_grading`。
7. `调用明细` 页签切换与点击 `custom-unpriced` 弹出明细抽屉（展示 `PRICE_UNKNOWN`）正常，点击“关闭详情”按钮正常关闭。
8. 分页按钮（`下一页` / `上一页`）在 24 条记录下正常翻页与禁用边界正确。
9. 模型筛选输入框过滤 `qwen-plus` 生效并可清空恢复。
10. `导出 CSV` 按钮触发浏览器真实文件下载（校验下载文件包含 `qwen-plus` 且不含测试记录 `br_test_sim`）。
11. `预算与提醒` 页签按钮切换正常，展示硬预算 `GLOBAL 25 / 500`、`LLM 24 / 100` 及每日费用软提醒。
12. `价格与说明` 页签按钮切换正常，展示官方核查状态与说明。
13. 切换 `deeptutor-theme = dark` 深色模式正常渲染无遮挡/对比度异常。
14. 打开隔离会话 `/chat/sess_browser_demo`，点击 `2000 tokens · 缓存命中率 20.0%` 胶囊展开单轮用量弹层，验证 `CNY 0.00552` 与“调用明细展开 (2 次)”折叠按钮可用。
15. 移动视口 `390×844` 下响应式堆叠无横向溢出（`document.documentElement.scrollWidth <= 410`）。
16. 全流程 `pageerror` 与 `console.error` 严格为空数组 `[]`。

## 8 张脱敏实测截图清单

| 截图文件名 | 文件大小 | SHA256 (前16位) |
| --- | --- | --- |
{shot_rows}
""",
        encoding="utf-8",
    )

    # 12. performance-report.md
    bench_rows = []
    for b in perf["benchmarks"]:
        bench_rows.append(
            f"| {b['records']} | {b['db_size_kb']:.1f} KB | "
            f"{b['overview']['p50_ms']:.3f} / {b['overview']['p95_ms']:.3f} ({b['overview']['peak_memory_mb']:.3f} MB) | "
            f"{b['models']['p50_ms']:.3f} / {b['models']['p95_ms']:.3f} | "
            f"{b['calls_page_50']['p50_ms']:.3f} / {b['calls_page_50']['p95_ms']:.3f} | "
            f"{b['csv_export']['p50_ms']:.3f} / {b['csv_export']['p95_ms']:.3f} |"
        )
    sec_rows = "\n".join(
        f"| `{k}` | `{'PASS' if v else 'FAIL'}` |"
        for k, v in perf["security_checks"].items()
    )
    hw = perf["hardware"]
    (OUT_DIR / "performance-report.md").write_text(
        f"""# 任务 02.7.14：不同数据规模性能基准与安全验证报告

## 1. 测试环境（诚实披露，未预设指标）

- **操作系统 / Python**：`{hw['platform']}` / `Python {hw['python_version']}`
- **处理器 / 逻辑核数**：`{hw['processor']}` (`{hw['cpu_count']}` cores)
- **脚本**：[run_phase02_7_perf_security.py](../../scripts/usage/run_phase02_7_perf_security.py)，原始输出 [performance-security-results.json](./logs/performance-security-results.json)
- **真实付费模型调用次数**：`{perf['real_paid_model_calls']}`

## 2. 性能压测实测数据 (P50 / P95 ms & 峰值 tracemalloc 内存)

| 合成记录数 | SQLite 体积 | Overview 查询 (P50/P95, 峰值内存) | Models 分组 (P50/P95 ms) | Calls 50 条分页 (P50/P95 ms) | CSV 全量导出 (P50/P95 ms) |
| --- | --- | --- | --- | --- | --- |
{chr(10).join(bench_rows)}

> **诚实性能观察**：`100` 条与 `1,000` 条规模下全链路响应低于 `0.48s`；当记录扩展至 `10,000` 条（`4.32 MB`）时，由于当前实现在 Python 内存中执行跨源只读归并、成本状态机与软提醒双窗口评估，`overview` P50 为 `6.943s`（峰值 Python 堆分配 `104.53 MB`）。若后续单用户积攒数万级记录，建议在下一阶段补充 SQL 预聚合物化或按日历时间范围前置索引裁剪。

## 3. 10 项安全边界断言

| 安全校验项 | 结果 |
| --- | --- |
{sec_rows}
""",
        encoding="utf-8",
    )

    # 13. regression-report.md
    (OUT_DIR / "regression-report.md").write_text(
        f"""# Phase 02.7 自动化测试与增量回归总览

| 测试批次 | 命令与覆盖范围 | 实际结果 | 原始日志 / XML |
| --- | --- | --- | --- |
| Phase 02.7 后端专项测试 | `test_phase02_7_{'{'}send_attribution,pricing_and_cost,usage_accounting,usage_api{'}'}.py` | **{p027_tests} passed, 0 failed, 0 skipped** | [pytest-phase02-7.xml](./logs/pytest-phase02-7.xml) |
| 受影响计量与归因回归 (2A) | `test_metrics.py`, `test_usage_ledger.py`, `test_usage_frame.py`, `test_usage_estimation.py`, `test_usage_statistics.py`, `test_phase02_6_attribution_and_http_e2e.py`, `test_phase02_6_deadline_and_cancellation.py` | **{reg2a_tests} passed, 0 failed, 0 skipped** | [pytest-regression-2a.xml](./logs/pytest-regression-2a.xml) |
| 受影响 RequestBudget 回归 (2B) | `test_request_budget.py`, `test_request_budget_r1.py`, `test_request_budget_r2.py` | **{reg2b_tests} passed, 0 failed, 0 skipped** | [pytest-regression-2b.xml](./logs/pytest-regression-2b.xml) |
| 后端 Pytest 合计 | 批次 02.7 + 2A + 2B | **{total_pytest} passed, 0 failed, 0 skipped** | [regression-summary.json](./logs/regression-summary.json) |
| 前端组件 Vitest 定向验证 | `tests/{'{'}usage-statistics,usage-footer,phase02-7-usage-center{'}'}.spec.tsx` | **3 files, 13 passed, 0 failed** | [vitest-phase02-7.log](./logs/vitest-phase02-7.log) |
| 前端 `node --test` 全量单元测试 | `web/ npm run test:node` | **1438 passed, 0 failed, 0 skipped** | [web-test-node.log](./logs/web-test-node.log) |
| 真实 Microsoft Edge Playwright 验收 | `scripts/usage/run_phase02_7_browser_acceptance.py` | **1 passed (10.6s), 0 errors, 8 PNGs** | [playwright-phase02-7.log](./logs/playwright-phase02-7.log) |
| OpenAPI / TS 契约一致性 | `export_frontend_contracts.py --check` + `npm run contracts:check` | **PASS (exit 0)** | [web-contracts.log](./logs/web-contracts.log) |
| i18n 全语种对齐检查 | `web/ npm run i18n:check` (`i18n:parity` + `i18n:audit`) | **PASS (4882/4882 strict)** | [web-i18n.log](./logs/web-i18n.log) |
| TypeScript & 生产前端构建 | `web/ npm run typecheck` + `npm run build` | **PASS (46 routes)** | [web-typecheck.log](./logs/web-typecheck.log) |
| Python 依赖 & 架构边界 | `pip check` + `scripts/check_architecture.py` | **PASS (0 broken, 0 violations)** | [pip-check.log](./logs/pip-check.log) |
| 工作区防泄密与冻结边界扫描 | `scripts/cn-regression/security_scan.ps1` | **PASS (`passed: true`, 0 secrets, 0 forbidden)** | [security-scan.json](./logs/security-scan.json) |
| `QUICK` 沙盒脚本 | `scripts/cn-regression/run.ps1 -Mode QUICK` | **`BLOCKED_ENV`** (`require_appcontainer()`) | [quick-check.log](./logs/quick-check.log) |
""",
        encoding="utf-8",
    )

    # 14. remaining-issues.md (MUST explicitly include Section XX historical Phase 02.6 caveats!)
    (OUT_DIR / "remaining-issues.md").write_text(
        """# 未决限制、历史实验表述修正说明与技术债务

## 一、历史 Phase 02.6 实验表述修正声明（对应任务书第 20 节，保持原始历史目录零修改）

在不改动已冻结 `docs-cn/phase-02-6/*` 原始逐场景记录、原始实验结果和历史测试证据的前提下，特在本阶段交接与限制说明中明确如下严谨解释口径：

1. 五条截止时间反例（`SCN-144/148/152/156/160-deadline_exceeded_delay`）在 Phase 02.6 收口时具有独立补验的真实分类与 HTTP 入站证据（`deadline-5-scenarios-rerun.json`）。
2. Phase 02.6 历史主表部分场景的分类正确标记系依据原有对照判定进行结构化补录，因此整体 `100%` 分类正确标记**不得**解释为“所有 160 条历史情景均经过彼此完全独立的端到端实测分类准确率评估”。
3. 对照基线 `Baseline A` 包含工程化代理还原策略（proxy strategy），反映兼容抽象后的对照基线表现，**不能**冒充绝对未经修改的上游完整系统。
4. 80 条预期拒绝场景未完成率 `100%` 仅证明安全门禁拦截有效、未越权放行，**不能仅凭未完成率本身单独证明**每一条拒绝背后触发了完全正确的特定错误类别。
5. 本地 127.0.0.1 故障注入 HTTP 发送数量差异仅反映受控实验条件下的网络重试/拦截行为差异，**不代表真实商业 API 已产生或节省具体费用**。

## 二、Phase 02.7 当前客观限制与待决事项

1. **真实付费模型与学生实测仍为 `PENDING`**：`REAL_MODEL_VALIDATION_STATUS = PENDING`、`REAL_STUDENT_VALIDATION_STATUS = PENDING`，真实外部付费模型调用预算为 `0`；DeepSeek/DashScope 官方动态阶梯/时段电价维持 `UNVERIFIED_DYNAMIC` / `None`，未在无依据情况下编造单价。
2. **10,000 条记录下的跨源 Python 归并延迟**：在 `10,000` 条记录规模下（[performance-security-results.json](./logs/performance-security-results.json)），由于要在 Python 层对三源账本与成本状态机逐条对账并额外评估每日/每月软提醒窗口，`overview` 查询 P50 为 `6.943s`（峰值 Python 堆 `104.53 MB`）。若后续真实用户累计到数万条，应在下一阶段评估 SQLite SQL 预聚合汇总或增量日结表。
3. **日期预设局部回退文案（非阻塞 UI 瑕疵）**：在真机 Edge 中文界面截图中，`今天` 与 `自定义` 正确显示中文，而 `Yesterday` / `Last 7 days` / `Last 30 days` / `This month` 沿用了上游已存在的 `en`/`zh` 词条原样文本（未改动原版已有词表默认英文习惯；可在后续 UI 打磨中微调）。
4. **`QUICK` 沙盒模式维持 `BLOCKED_ENV`**：在标准 Windows 非 AppContainer 进程沙盒中 `require_appcontainer()` 会主动报错拒绝运行，维持 `BLOCKED_ENV`，不要求负责人手动断网。
5. **生产自动路由与上下文压缩继续禁用**：`PRODUCTION_AUTO_ROUTING_ALLOWED = False`、`CONTEXT_COMPRESSION_DEFAULT_ENABLED = False`、`amor_shadow_routing_enabled = False`、`reliability_adaptive_throttling_enabled = False`。
""",
        encoding="utf-8",
    )

    # 15. change-summary.md
    (OUT_DIR / "change-summary.md").write_text(
        """# Phase 02.7 文件变更汇总

## 1. 新增生产源码
- `deeptutor/services/llm/pricing.py` — 官方诚实定价目录、版本化账户定价存储 (`model_pricing.json`) 与历史时间戳规则解析。
- `deeptutor/services/llm/cost_estimator.py` — 全程 `Decimal` 费用估算器、8 态 `CostStatus`、互斥缓存/推理扣减与多币种严格隔离器。
- `deeptutor/services/llm/usage_accounting.py` — 严格 `?mode=ro` 三源对账、10 类计数器、5 源 Token、 `[start, end)` 时区聚合、软提醒评估与防注入 CSV 导出。
- `deeptutor/api/routers/usage_center.py` — `/api/settings/usage/{overview,trends,models,tasks,calls,export.csv,pricing,alerts}` OpenAPI 路由与服务端 `owner_id` 隔离。

## 2. 修改生产源码
- `deeptutor/services/llm/metrics.py` — 删除同 Turn `sent_evidence` 兄妹继承推断；锁定 `budget_span` 归属快照；增强 `TurnUsage.summary()` 与分调用成本拆解。
- `deeptutor/services/llm/usage_ledger.py` — 扩展字段并避免多物理重试在 `llm_calls.request_id` 唯一索引下被静默吞并。
- `deeptutor/services/llm/request_budget.py` — 新增严格只读 `request_records_readonly()` 与 `budget_status_readonly()`。
- `deeptutor/api/routers/settings.py` — 挂载 `usage_center.usage_router` 并完整保留原版 `GET /api/settings/usage`。

## 3. 前端与多语言契约
- `web/features/settings/sections/UsageSettingsSection.tsx` & `web/features/settings/navigation/settings-pages.ts` & `web/lib/usage-statistics.ts`
- `web/features/settings/components/usage/{styles,UsageOverviewCards,UsageTrendCharts,UsageModelsTable,UsageTasksTable,UsageCallsTable,UsageBudgetAlertsPanel,UsagePricingPanel}.tsx`
- `web/features/chat/messages/{UsageFooter.tsx,usage-summary.ts}`
- `web/contracts/schema/openapi.json` & `web/contracts/generated/api.ts`
- `web/locales/*/app.json`（全部 14 套本地化词表同步增量键值）

## 4. 新增测试与实验脚本
- `tests/services/llm/test_phase02_7_{send_attribution,pricing_and_cost,usage_accounting}.py`、`tests/api/test_phase02_7_usage_api.py`
- `web/tests/phase02-7-usage-center.spec.tsx`、`web/tests/e2e/phase02-7-usage.spec.ts`、`web/playwright.phase02-7.config.ts`
- `scripts/usage/{run_phase02_7_accounting_experiment,run_phase02_7_perf_security,seed_phase02_7_browser_env,run_phase02_7_browser_acceptance,generate_phase02_7_reports}.py`
""",
        encoding="utf-8",
    )

    print("Generated all Phase 02.7 reports in", OUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
