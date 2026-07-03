from __future__ import annotations

from pathlib import Path

from .docx.render import render_report_docx
from .latex.render import render_report_pdf, render_report_tex
from .models import ReportData, TemplateProfile


SUPPORTED_FORMATS = {"docx", "tex", "pdf"}


def parse_formats(value: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if value is None:
        items = ["docx"]
    elif isinstance(value, str):
        items = [item.strip().lower() for item in value.split(",")]
    else:
        items = [str(item).strip().lower() for item in value]

    result: list[str] = []
    invalid: list[str] = []
    for item in items:
        if not item:
            continue
        if item not in SUPPORTED_FORMATS:
            invalid.append(item)
            continue
        if item not in result:
            result.append(item)

    if invalid:
        raise ValueError(f"unsupported output format(s): {', '.join(invalid)}")
    if not result:
        raise ValueError("at least one output format is required")
    return result


def export_report(
    report: ReportData,
    profile: TemplateProfile | None,
    formats: str | list[str] | tuple[str, ...] | None = None,
    output_dir: str | Path = "artifacts/output",
    template_path: str | Path | None = None,
    refresh_fields: bool = False,
    pdf_timeout: int = 180,
) -> dict[str, Path]:
    requested = parse_formats(formats)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    outputs: dict[str, Path] = {}
    if "docx" in requested:
        docx_path = out_dir / "final_report.docx"
        render_report_docx(
            report,
            docx_path,
            template_path=_docx_template_path(template_path, profile),
            profile=profile,
            refresh_fields=refresh_fields,
        )
        outputs["docx"] = docx_path

    tex_path = out_dir / "final_report.tex"
    if "tex" in requested:
        render_report_tex(report, tex_path, profile=profile)
        outputs["tex"] = tex_path

    if "pdf" in requested:
        pdf_path = out_dir / "final_report.pdf"
        render_report_pdf(
            report,
            pdf_path,
            profile=profile,
            tex_path=tex_path if "tex" in requested else None,
            timeout=pdf_timeout,
        )
        outputs["pdf"] = pdf_path

    return outputs


def _docx_template_path(
    template_path: str | Path | None,
    profile: TemplateProfile | None,
) -> Path | None:
    raw = template_path or (profile.template_path if profile else "")
    if not raw:
        return None
    path = Path(raw)
    if path.suffix.lower() != ".docx" or not path.exists():
        return None
    return path
