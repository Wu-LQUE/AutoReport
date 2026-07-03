from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar, get_args, get_origin, get_type_hints


T = TypeVar("T", bound="JsonModel")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _coerce_value(annotation: Any, value: Any) -> Any:
    if value is None:
        return value

    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin is list and args:
        item_type = args[0]
        if not isinstance(value, list):
            return []
        return [_coerce_value(item_type, item) for item in value]

    if origin is dict:
        return value if isinstance(value, dict) else {}

    if isinstance(annotation, type) and issubclass(annotation, JsonModel):
        if isinstance(value, annotation):
            return value
        if isinstance(value, dict):
            return annotation.from_dict(value)

    return value


@dataclass
class JsonModel:
    @classmethod
    def from_dict(cls: type[T], data: dict[str, Any] | None) -> T:
        data = data or {}
        kwargs: dict[str, Any] = {}
        type_hints = get_type_hints(cls)
        for item in fields(cls):
            if item.name in data:
                kwargs[item.name] = _coerce_value(type_hints.get(item.name, item.type), data[item.name])
        return cls(**kwargs)

    def to_dict(self) -> dict[str, Any]:
        return _dataclass_to_dict(self)


def _dataclass_to_dict(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return {k: _dataclass_to_dict(v) for k, v in asdict(value).items()}
    if isinstance(value, list):
        return [_dataclass_to_dict(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _dataclass_to_dict(v) for k, v in value.items()}
    return value


@dataclass
class EvidenceRef(JsonModel):
    kind: str = ""
    path: str = ""
    url: str = ""
    note: str = ""
    captured_at: str = ""


@dataclass
class CourseInfo(JsonModel):
    name: str = ""
    teacher: str = ""
    classroom: str = ""
    url: str = ""


@dataclass
class Homework(JsonModel):
    id: str = ""
    category: str = ""
    title: str = ""
    status: str = ""
    progress: str = ""
    start_time: str = ""
    end_time: str = ""
    resubmit_deadline: str = ""
    work_url: str = ""
    learn_url: str = ""
    raw_url: str = ""
    completed: bool = False
    evidence: list[EvidenceRef] = field(default_factory=list)


@dataclass
class ChallengeSubmission(JsonModel):
    challenge_title: str = ""
    description: str = ""
    input_output: str = ""
    student_code: str = ""
    pass_status: str = ""
    score: str = ""
    screenshot_path: str = ""
    core_concepts: list[str] = field(default_factory=list)
    evidence: list[EvidenceRef] = field(default_factory=list)


@dataclass
class ExperimentSubmission(JsonModel):
    homework_title: str = ""
    chapter: str = ""
    source_url: str = ""
    challenges: list[ChallengeSubmission] = field(default_factory=list)
    evidence: list[EvidenceRef] = field(default_factory=list)


@dataclass
class SectionDraft(JsonModel):
    chapter: str = ""
    homework_title: str = ""
    challenge_title: str = ""
    purpose: str = ""
    content: str = ""
    process: str = ""
    thinking: str = ""
    core_code: str = ""
    complexity: str = ""
    screenshot_caption: str = ""
    screenshot_path: str = ""
    needs_attention: bool = False
    evidence_paths: list[str] = field(default_factory=list)


@dataclass
class ChapterReport(JsonModel):
    title: str = ""
    purpose: str = ""
    content: str = ""
    process: str = ""
    sections: list[SectionDraft] = field(default_factory=list)


@dataclass
class ReportData(JsonModel):
    course: CourseInfo = field(default_factory=CourseInfo)
    generated_at: str = field(default_factory=utc_now_iso)
    homeworks: list[Homework] = field(default_factory=list)
    submissions: list[ExperimentSubmission] = field(default_factory=list)
    chapters: list[ChapterReport] = field(default_factory=list)
    toc_page_numbers: dict[str, int] = field(default_factory=dict)
    summary: str = ""
    suggestions: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class TemplateProfile(JsonModel):
    template_path: str = ""
    source_type: str = "docx"
    page_size: dict[str, Any] = field(default_factory=dict)
    margins: dict[str, Any] = field(default_factory=dict)
    toc_rules: dict[str, Any] = field(default_factory=dict)
    latex_style_rules: dict[str, Any] = field(default_factory=dict)
    visual_rules: dict[str, Any] = field(default_factory=dict)
    semantic_rules: dict[str, Any] = field(default_factory=dict)
    cover_fields: list[str] = field(default_factory=list)
    required_chapters: list[str] = field(default_factory=list)
    styles: dict[str, str] = field(default_factory=dict)
    style_names: dict[str, str] = field(default_factory=dict)
    format_rules: dict[str, str] = field(default_factory=dict)
    raw_text_preview: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class ValidationIssue(JsonModel):
    level: str = "warning"
    code: str = ""
    message: str = ""


@dataclass
class ValidationReport(JsonModel):
    ok: bool = True
    docx_path: str = ""
    checked_at: str = field(default_factory=utc_now_iso)
    issues: list[ValidationIssue] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)

    def add(self, level: str, code: str, message: str) -> None:
        self.issues.append(ValidationIssue(level=level, code=code, message=message))
        if level == "error":
            self.ok = False
