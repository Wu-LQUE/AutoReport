from __future__ import annotations

from pathlib import Path

from ..jsonio import read_json, write_json
from ..models import ReportData, TemplateProfile, ValidationReport
from .template import DEFAULT_CHAPTERS, extract_text


def validate_docx(
    docx_path: str | Path,
    report_data_path: str | Path | None = None,
    template_profile_path: str | Path | None = None,
) -> ValidationReport:
    docx = Path(docx_path)
    report = ValidationReport(docx_path=str(docx))

    if not docx.exists():
        report.add("error", "docx_missing", f"文件不存在：{docx}")
        return report

    try:
        text = extract_text(docx)
    except Exception as exc:  # pragma: no cover - defensive guard for corrupt docx
        report.add("error", "docx_unreadable", f"无法读取 docx：{exc}")
        return report

    compact = "".join(text.split())
    report.checks["has_toc"] = "目录" in compact
    if not report.checks["has_toc"]:
        report.add("warning", "toc_missing", "未识别到目录文本或目录占位。")

    required_chapters = _required_chapters(template_profile_path)
    for chapter in required_chapters:
        key = f"chapter:{chapter}"
        report.checks[key] = chapter in compact
        if not report.checks[key]:
            report.add("error", "chapter_missing", f"缺少必需章节：{chapter}")

    report.checks["has_pending_marker"] = "待补充" in compact
    if report.checks["has_pending_marker"]:
        report.add("warning", "pending_marker", "报告中仍包含“待补充”，提交前需要人工核验。")

    if report_data_path:
        _validate_report_data(report, Path(report_data_path))

    report.ok = not any(issue.level == "error" for issue in report.issues)
    return report


def save_validation_report(path: str | Path, report: ValidationReport) -> Path:
    target = Path(path)
    if target.suffix.lower() == ".html":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_validation_html(report), encoding="utf-8")
        return target
    return write_json(target, report.to_dict())


def _required_chapters(template_profile_path: str | Path | None) -> list[str]:
    if template_profile_path and Path(template_profile_path).exists():
        profile = TemplateProfile.from_dict(read_json(template_profile_path, default={}) or {})
        if profile.required_chapters:
            return profile.required_chapters
    return DEFAULT_CHAPTERS


def _validate_report_data(report: ValidationReport, data_path: Path) -> None:
    if not data_path.exists():
        report.add("warning", "report_data_missing", f"未找到报告数据文件：{data_path}")
        return

    data = ReportData.from_dict(read_json(data_path, default={}) or {})
    base = data_path.parent.parent if data_path.parent.name == "normalized" else data_path.parent

    if not data.homeworks:
        report.add("warning", "homeworks_empty", "report_data.json 中没有作业列表。")
    if not data.submissions:
        report.add("warning", "submissions_empty", "report_data.json 中没有提交详情。")

    for chapter in data.chapters:
        for section in chapter.sections:
            if section.needs_attention:
                report.add(
                    "warning",
                    "section_needs_attention",
                    f"{section.challenge_title or section.homework_title} 缺少完整证据。",
                )
            if section.screenshot_path and not _evidence_exists(section.screenshot_path, base):
                report.add(
                    "error",
                    "screenshot_missing",
                    f"截图文件不存在：{section.screenshot_path}",
                )
            if section.core_code and not section.evidence_paths:
                report.add(
                    "warning",
                    "code_without_evidence_ref",
                    f"{section.challenge_title or section.homework_title} 有代码片段但缺少证据路径引用。",
                )


def _evidence_exists(value: str, base: Path) -> bool:
    path = Path(value)
    candidates = [path]
    if not path.is_absolute():
        candidates.extend([base / path, base / "screenshots" / path.name])
    return any(candidate.exists() for candidate in candidates)


def _validation_html(report: ValidationReport) -> str:
    rows = "\n".join(
        "<tr>"
        f"<td>{issue.level}</td>"
        f"<td>{issue.code}</td>"
        f"<td>{issue.message}</td>"
        "</tr>"
        for issue in report.issues
    )
    status = "通过" if report.ok else "未通过"
    return f"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<title>Validation Report</title>
<style>
body {{ font-family: "Microsoft YaHei", sans-serif; margin: 32px; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border: 1px solid #ccc; padding: 6px 8px; }}
th {{ background: #f2f2f2; }}
</style>
<h1>格式和证据检查：{status}</h1>
<p>文件：{report.docx_path}</p>
<table>
<thead><tr><th>级别</th><th>代码</th><th>说明</th></tr></thead>
<tbody>{rows}</tbody>
</table>
</html>
"""
