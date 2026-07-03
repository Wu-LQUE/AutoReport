from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..docx.render import Block, build_blocks
from ..jsonio import ensure_parent
from ..models import ReportData, TemplateProfile


def render_report_tex(
    report: ReportData,
    output_path: str | Path,
    profile: TemplateProfile | None = None,
) -> Path:
    output = ensure_parent(output_path)
    blocks = build_blocks(report, profile, include_cover=True)
    asset_dir = output.parent / "assets"
    image_paths = _copy_image_assets(blocks, asset_dir)
    output.write_text(_document_tex(blocks, image_paths, profile), encoding="utf-8")
    return output


def render_report_pdf(
    report: ReportData,
    output_path: str | Path,
    profile: TemplateProfile | None = None,
    tex_path: str | Path | None = None,
    timeout: int = 180,
) -> Path:
    output = ensure_parent(output_path)
    tex = Path(tex_path) if tex_path else output.parent / "_latex_build" / f"{output.stem}.tex"
    render_report_tex(report, tex, profile=profile)
    compiled = compile_xelatex(tex, timeout=timeout)
    if compiled.resolve() != output.resolve():
        shutil.copy2(compiled, output)
    return output


def compile_xelatex(tex_path: str | Path, timeout: int = 180) -> Path:
    tex = Path(tex_path).resolve()
    if not tex.exists():
        raise FileNotFoundError(tex)

    commands = _latex_commands(tex.name)
    if not commands:
        log_path = tex.with_suffix(".log")
        log_path.write_text(
            "Neither latexmk nor xelatex was found on PATH. Install a XeLaTeX toolchain to export PDF.\n",
            encoding="utf-8",
        )
        raise RuntimeError(f"XeLaTeX toolchain not found; log saved to {log_path}")

    last_result: subprocess.CompletedProcess[str] | None = None
    for command in commands:
        last_result = subprocess.run(
            command,
            cwd=tex.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if last_result.returncode != 0:
            _write_compile_log(tex, last_result)
            raise RuntimeError(f"LaTeX compile failed; log saved to {tex.with_suffix('.log')}")

    pdf = tex.with_suffix(".pdf")
    if not pdf.exists() or pdf.stat().st_size == 0:
        if last_result is not None:
            _write_compile_log(tex, last_result)
        raise RuntimeError(f"LaTeX compile did not produce a non-empty PDF; log saved to {tex.with_suffix('.log')}")
    return pdf


def _latex_commands(tex_name: str) -> list[list[str]]:
    latexmk = shutil.which("latexmk")
    if latexmk:
        return [[latexmk, "-xelatex", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", tex_name]]

    xelatex = shutil.which("xelatex")
    if xelatex:
        command = [xelatex, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", tex_name]
        return [command, command]

    return []


def _write_compile_log(tex: Path, result: subprocess.CompletedProcess[str]) -> None:
    existing = tex.with_suffix(".log")
    details = "\n\n--- stdout ---\n" + (result.stdout or "") + "\n\n--- stderr ---\n" + (result.stderr or "")
    if existing.exists():
        existing.write_text(existing.read_text(encoding="utf-8", errors="replace") + details, encoding="utf-8")
    else:
        existing.write_text(details, encoding="utf-8")


def _document_tex(
    blocks: list[Block],
    image_paths: dict[str, Path],
    profile: TemplateProfile | None,
) -> str:
    parts = [_preamble(profile), r"\begin{document}", ""]
    for block in blocks:
        rendered = _block_tex(block, image_paths)
        if rendered:
            parts.append(rendered)
            parts.append("")
    parts.append(r"\end{document}")
    parts.append("")
    return "\n".join(parts)


def _preamble(profile: TemplateProfile | None) -> str:
    geometry = _geometry_options(profile)
    return "\n".join(
        [
            r"\documentclass[UTF8,zihao=-4]{ctexart}",
            rf"\usepackage[{geometry}]{{geometry}}",
            r"\usepackage{graphicx}",
            r"\usepackage{float}",
            r"\usepackage{fancyvrb}",
            r"\usepackage{hyperref}",
            r"\hypersetup{unicode=true,colorlinks=false,pdfborder={0 0 0}}",
            r"\setlength{\parindent}{2em}",
            r"\linespread{1.35}",
            r"\fvset{fontsize=\small,frame=single,framesep=2mm}",
            r"\ctexset{section={format={\heiti\zihao{3}\bfseries}},subsection={format={\heiti\zihao{4}}},subsubsection={format={\heiti\zihao{-4}}}}",
        ]
    )


def _geometry_options(profile: TemplateProfile | None) -> str:
    options: list[str] = []
    page_size = profile.page_size if profile else {}
    width_pt = _number(page_size.get("width_pt")) if page_size else None
    height_pt = _number(page_size.get("height_pt")) if page_size else None
    width_in = _number(page_size.get("width_in")) if page_size else None
    height_in = _number(page_size.get("height_in")) if page_size else None
    if width_pt and height_pt:
        options.extend([f"paperwidth={width_pt}bp", f"paperheight={height_pt}bp"])
    elif width_in and height_in:
        options.extend([f"paperwidth={width_in}in", f"paperheight={height_in}in"])
    else:
        options.append("a4paper")

    margins = profile.margins if profile else {}
    options.extend(
        [
            f"top={_number(margins.get('top_in'), 1.0)}in",
            f"right={_number(margins.get('right_in'), 1.0)}in",
            f"bottom={_number(margins.get('bottom_in'), 1.0)}in",
            f"left={_number(margins.get('left_in'), 1.0)}in",
        ]
    )
    return ",".join(options)


def _block_tex(block: Block, image_paths: dict[str, Path]) -> str:
    if block.kind == "toc":
        return r"\tableofcontents"
    if block.kind == "page_break":
        return r"\clearpage"
    if block.kind == "heading1":
        return rf"\section{{{_escape_latex(block.text)}}}"
    if block.kind == "heading2":
        return rf"\subsection{{{_escape_latex(block.text)}}}"
    if block.kind == "heading3":
        return rf"\subsubsection{{{_escape_latex(block.text)}}}"
    if block.kind == "process_heading3":
        return rf"\paragraph{{{_escape_latex(block.text)}}}"
    if block.kind == "caption":
        return rf"\begin{{center}}\small {_escape_latex(block.text)}\end{{center}}"
    if block.kind == "code":
        return "\n".join([r"\begin{Verbatim}", _verbatim_text(block.text), r"\end{Verbatim}"])
    if block.kind == "image":
        return _image_tex(block, image_paths)
    if block.kind in {"paragraph", "subheading"}:
        return _paragraphs_tex(block.text)
    return ""


def _paragraphs_tex(text: str) -> str:
    lines = text.splitlines() or [""]
    return "\n\n".join(_escape_latex(_clean_plain_text(line)) for line in lines if _clean_plain_text(line))


def _image_tex(block: Block, image_paths: dict[str, Path]) -> str:
    source = str(Path(block.image_path).resolve())
    asset = image_paths.get(source)
    if not asset:
        return ""
    return "\n".join(
        [
            r"\begin{figure}[H]",
            r"\centering",
            rf"\includegraphics[width=0.95\linewidth]{{{asset.as_posix()}}}",
            r"\end{figure}",
        ]
    )


def _copy_image_assets(blocks: list[Block], asset_dir: Path) -> dict[str, Path]:
    copied: dict[str, Path] = {}
    image_blocks = [block for block in blocks if block.kind == "image" and block.image_path]
    if not image_blocks:
        return copied
    asset_dir.mkdir(parents=True, exist_ok=True)
    for index, block in enumerate(image_blocks, start=1):
        source = Path(block.image_path).resolve()
        if not source.exists() or str(source) in copied:
            continue
        suffix = source.suffix.lower() or ".png"
        target = asset_dir / f"image_{index:03d}{suffix}"
        shutil.copy2(source, target)
        copied[str(source)] = target.relative_to(asset_dir.parent)
    return copied


def _escape_latex(text: str) -> str:
    cleaned = _clean_plain_text(text)
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in cleaned)


def _clean_plain_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n")
    cleaned = re.sub(r"\[TOC\]", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"^\s*#{1,6}\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.replace("**", "").replace("__", "")
    return re.sub(r"[ \t]+", " ", cleaned).strip()


def _verbatim_text(text: str) -> str:
    code = text.rstrip() or "TODO"
    return code.replace(r"\end{Verbatim}", r"\textbackslash{}end{Verbatim}")


def _number(value: object, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
