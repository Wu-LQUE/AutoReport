from __future__ import annotations

from pathlib import Path

from .jsonio import read_json, save_model
from .educoder.urls import normalize_educoder_course_url
from .models import CourseInfo, ExperimentSubmission, Homework, ReportData
from .paths import ArtifactPaths, artifacts


def build_report_data(
    artifact_root: str | Path = "artifacts",
    output_path: str | Path | None = None,
) -> ReportData:
    paths = artifacts(artifact_root)
    course = _load_course(paths)
    homeworks = _load_homeworks(paths)
    submissions = _load_submissions(paths)
    warnings: list[str] = []

    if not course.url:
        project_config = read_json(paths.project_config, default={}) or {}
        course.url = normalize_educoder_course_url(project_config.get("url", ""))

    if not homeworks:
        warnings.append("未发现作业列表，请先运行 collect 或手动提供 homeworks.json。")
    if not submissions:
        warnings.append("未发现提交详情，请先采集作品/关卡数据或手动提供 submissions.json。")

    report = ReportData(
        course=course,
        homeworks=homeworks,
        submissions=submissions,
        warnings=warnings,
    )

    if output_path:
        save_model(output_path, report)
    return report


def _load_course(paths: ArtifactPaths) -> CourseInfo:
    data = read_json(paths.course, default={}) or {}
    return CourseInfo.from_dict(data)


def _load_homeworks(paths: ArtifactPaths) -> list[Homework]:
    data = read_json(paths.homeworks, default=[]) or []
    if isinstance(data, dict):
        data = data.get("homeworks", [])
    return [Homework.from_dict(item) for item in data if isinstance(item, dict)]


def _load_submissions(paths: ArtifactPaths) -> list[ExperimentSubmission]:
    data = read_json(paths.submissions, default=[]) or []
    if isinstance(data, dict):
        data = data.get("submissions", [])
    return [ExperimentSubmission.from_dict(item) for item in data if isinstance(item, dict)]
