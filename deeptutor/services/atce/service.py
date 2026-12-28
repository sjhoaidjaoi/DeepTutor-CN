"""Local, deterministic task hints. Never read attachment contents or call a model."""

from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import re

from deeptutor.services.llm.candidate_filter import TaskCapabilityRequirements

from .schema import TaskAssessment, TaskEvaluationInput
from .versioning import ATCE_ALGORITHM_VERSION

SCENARIO_LABELS_ZH = {
    "programming": "编程与调试",
    "math_reasoning": "数学推理",
    "research": "文献研究",
    "summarization": "总结归纳",
    "translation": "翻译",
    "course_qa": "课程问答",
}
ACADEMIC_SCENARIOS = tuple(SCENARIO_LABELS_ZH)
COMPLEXITY_LEVELS = ("simple", "medium", "complex")
_PATTERNS = {
    "programming": r"代码|编程|调试|debug|python|javascript|\bcode\b",
    "math_reasoning": r"证明|推导|求解|定理|积分|prove|derive|theorem",
    "research": r"文献|研究|调研|综述|research|literature",
    "summarization": r"总结|总结归纳|摘要|概括|summari[sz]e",
    "translation": r"翻译|translate",
}


class ATCEAlgorithmUnavailableError(RuntimeError):
    """Requested implementation cannot run locally."""


def get_atce_metadata():
    return {
        "algorithm_version": ATCE_ALGORITHM_VERSION,
        "algorithms": ["base", "enhanced"],
        "implementation": "local_heuristic",
        "artifact_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def to_task_capability_requirements(requirements):
    return TaskCapabilityRequirements(**requirements)


def evaluate_task(task_input: TaskEvaluationInput | str, *, algorithm="enhanced") -> TaskAssessment:
    if algorithm not in ("base", "enhanced"):
        raise ValueError("Unknown assessment algorithm")
    task = TaskEvaluationInput(task_text=task_input) if isinstance(task_input, str) else task_input
    text = task.task_text.strip()
    constraints = task.constraints
    media = {a.file_type for a in task.attachments if a.parsed_status != "parsed"}
    reasons = []
    missing = []
    if not text:
        missing.append("task_text")
    if any(a.parsed_status == "missing" for a in task.attachments):
        missing.append("missing_attachment")
    if set(constraints.explicit_tools) - set(task.available_tools):
        missing.append("required_tools_unavailable")
    scenario = next(
        (name for name, pattern in _PATTERNS.items() if re.search(pattern, text, re.I)), "course_qa"
    )
    if constraints.require_code_execution or "code" in media:
        scenario = "programming"
    # A rough text-only token estimate, never used for billing.
    history = sum(len(str(m.get("content", ""))) for m in task.conversation_history)
    chars = len(text) + history + sum(a.extracted_text_chars or 0 for a in task.attachments)
    tokens = max(1, (chars + 1) // 2)
    if chars > 500:
        reasons.append("long_input")
    if chars > 4000:
        reasons.append("large_context")
    if scenario in ("research", "math_reasoning", "programming"):
        reasons.append("specialized_task")
    tools = bool(constraints.explicit_tools or constraints.require_code_execution)
    if algorithm == "enhanced":
        if tools:
            reasons.append("tool_use")
        if task.attachments or task.knowledge_bases or constraints.require_citations:
            reasons.append("external_context")
        if re.search(r"比较|分析|分步|并给出|compare|step.by.step|analy[sz]e", text, re.I):
            reasons.append("multi_step")
    embedding = (
        constraints.require_embedding or constraints.required_embedding_dimension is not None
    )
    requirements = TaskCapabilityRequirements(
        service_type="embedding" if embedding else "llm",
        general_chat=not embedding,
        require_embedding=embedding,
        required_embedding_dimension=constraints.required_embedding_dimension,
        image_input="image" in media,
        audio_input="audio" in media,
        video_input="video" in media,
        tool_calling=tools,
        multi_turn_context=bool(task.conversation_history) and not embedding,
        structured_json_output=constraints.require_structured_json
        or (constraints.output_format or "").lower() == "json",
        require_exact_network_budget=constraints.require_exact_network_budget,
        min_context_window=tokens + (constraints.max_response_tokens or 0)
        if chars > 4000 or constraints.max_response_tokens
        else None,
    )
    return TaskAssessment(
        algorithm_version=f"{ATCE_ALGORITHM_VERSION}:{algorithm}",
        scenario=scenario,
        complexity_level=COMPLEXITY_LEVELS[min(2, len(reasons))],
        uncertainty=0.9 if missing else (0.5 if scenario == "course_qa" else 0.3),
        estimated_input_tokens=tokens,
        candidate_filter_requirements=asdict(requirements),
        reasons=reasons,
        clarification_requirements=missing,
    )
