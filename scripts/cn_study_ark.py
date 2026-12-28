"""Beijing Ark transport for the student dialogue. No endpoint or key from the browser."""
from dataclasses import dataclass, field
import json
import os
import time

import httpx

from scripts import cn_study_pilot as pilot

URL = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
DOUBAO = "doubao-seed-2-2-turbo-261215"
DEEPSEEK = "deepseek-v4-1-flash-261214"
# Non-cached text rates, microyuan per token. Use peak pricing for DeepSeek.
RATES = {DOUBAO: (3, 15), DEEPSEEK: (2, 8)}
VARS = ("ARK_API_KEY", "ARK_MODEL_ID", "ARK_DEEPSEEK_MODEL_ID")


@dataclass(frozen=True)
class Connection:
    key: str = field(repr=False)
    models: tuple[str, ...]


def _values():
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as user:
                values = {}
                for name in VARS:
                    try:
                        values[name] = winreg.QueryValueEx(user, name)[0]
                    except FileNotFoundError:
                        pass
                if values:
                    return values
        except OSError:
            return {}
    values = {name: os.getenv(name) for name in VARS}
    # The integrated launcher isolates the Python worker from the parent
    # environment. Read optional Ark settings here, never in the Node process.
    catalog = os.getenv("DEEPTUTOR_CN_CATALOG_PATH")
    if os.name != "nt" and catalog and not any(values.values()):
        try:
            with open(catalog, encoding="utf-8-sig") as stream:
                settings = json.load(stream)
            if isinstance(settings, dict) and isinstance(settings.get("local_ark"), dict):
                return {name: settings["local_ark"].get(name) for name in VARS}
        except (OSError, ValueError):
            pass
    return values


def connection():
    if os.getenv("DEEPTUTOR_CN_SINGLE_MODEL") == "1":
        return None
    values = _values()
    key = values.get("ARK_API_KEY")
    if (not isinstance(key, str) or not 16 <= len(key) <= 256 or not key.isascii()
            or not key.isprintable() or "*" in key or " " in key):
        return None
    models = tuple(model for name, model in zip(VARS[1:], (DOUBAO, DEEPSEEK), strict=True)
                   if values.get(name) == model)
    return Connection(key, models) if models else None


async def decode(lines, model, publish):
    parts = []
    usage = None
    ended = False
    size = 0
    async for line in lines:
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            raise pilot.Stop("方舟流格式异常")
        raw = line[5:].strip()
        if raw == "[DONE]":
            if ended and usage and parts:
                return "".join(parts).strip(), usage
            break
        chunk = json.loads(raw)
        if chunk.get("model") != model or chunk.get("error"):
            raise pilot.Stop("方舟响应型号不符或返回错误")
        if chunk.get("usage"):
            if usage is not None:
                raise pilot.Stop("重复计量")
            usage = chunk["usage"]
        if not chunk.get("choices"):
            continue
        choice, = chunk["choices"]
        if ended or choice.get("index", 0) != 0:
            raise pilot.Stop("意外的流序号")
        text = (choice.get("delta") or {}).get("content")
        if text:
            if not isinstance(text, str) or len(text) + size > 5000:
                raise pilot.Stop("方舟输出超限")
            size += len(text)
            publish(text)
            parts.append(text)
        if choice.get("finish_reason"):
            if choice["finish_reason"] != "stop":
                raise pilot.Stop("方舟未完整回答")
            ended = True
    raise pilot.Stop("方舟流中断或用量缺失")


async def reply(owner, model, messages, publish):
    from deeptutor.services.cn_study.home_chat import TemporaryFailure
    from deeptutor.services.llm import request_budget as rb, usage_ledger

    authorized = (owner.runtime_authorized(rb) if isinstance(owner, pilot.Client)
                  else rb.live_test_authorized())
    if (not owner.ark or model not in owner.ark.models or model not in RATES
            or not authorized or pilot.current_day() != owner.priced_date
            or sum(len(m["content"].encode()) for m in messages) > 3650):
        raise pilot.Stop("方舟配置、日期或请求范围不符")
    owner.check_budget(rb)
    ticket = owner.budget.reserve("llm", model)
    start = time.time()
    params = dict(model=model, messages=messages, stream=True, max_tokens=950,
                  thinking={"type": "disabled"}, stream_options={"include_usage": True})
    with rb.model_call_scope(provider_id="volcengine", model_id=model,
                             service_type="llm", source=owner.source) as span:
        async with rb.governed_async_client(timeout=30, trust_env=False, verify=True,
                                             follow_redirects=False) as client:
            owner.check_budget(rb)
            try:
                async with client.stream("POST", URL, json=params,
                                         headers={"Authorization": "Bearer " + owner.ark.key}) as response:
                    if response.status_code in (408, 429, 500, 502, 503, 504):
                        raise TemporaryFailure
                    if response.status_code != 200:
                        raise pilot.Stop("方舟请求未通过")
                    answer, usage = await decode(response.aiter_lines(), model, publish)
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                raise TemporaryFailure from exc
        prompt, output = usage["prompt_tokens"], usage["completion_tokens"]
        if (len(span.sent_request_ids) != 1 or not answer
                or type(prompt) is not int or type(output) is not int
                or not 0 < prompt <= 4000 or not 0 < output <= 1000
                or prompt + output != usage.get("total_tokens")):
            raise pilot.Stop("方舟计量不一致")
        request_id, = span.sent_request_ids
        record = dict(call_id=request_id, request_id=request_id, provider="volcengine",
                      model=model, service_type="llm", prompt_tokens=prompt,
                      completion_tokens=output, total_tokens=prompt+output)
        rb.settle_usage(request_id, record)
        usage_ledger.record_call(rb.budget_path(), record, started_at=start,
                                 source=owner.source, request_status="success")
        owner.budget.finish_ark(ticket, model, prompt, output)
        print("模型已返回", model, prompt+output, flush=True)
        return answer
