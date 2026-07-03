from __future__ import annotations

import imghdr
import os
import subprocess
import zipfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..jsonio import ensure_parent
from ..models import ChapterReport, ReportData, SectionDraft, TemplateProfile


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
WP14_NS = "http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing"
WPS_NS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
WPG_NS = "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup"
O_NS = "urn:schemas-microsoft-com:office:office"
V_NS = "urn:schemas-microsoft-com:vml"
W = f"{{{W_NS}}}"
REL = f"{{{REL_NS}}}"
CONTENT = f"{{{CONTENT_NS}}}"
ET.register_namespace("w", W_NS)
ET.register_namespace("r", R_NS)
ET.register_namespace("wp", WP_NS)
ET.register_namespace("a", A_NS)
ET.register_namespace("pic", PIC_NS)

EMU_PER_INCH = 914400
MAX_IMAGE_WIDTH_EMU = int(5.8 * EMU_PER_INCH)


@dataclass
class Block:
    kind: str
    text: str = ""
    style: str = ""
    image_path: str = ""
    caption: str = ""


@dataclass
class ImageAsset:
    path: Path
    rel_id: str
    target: str
    content_type: str
    cx: int
    cy: int
    doc_pr_id: int


@dataclass(frozen=True)
class TocEntry:
    level: int
    number: str
    title: str
    anchor: str


def render_report_docx(
    report: ReportData,
    output_path: str | Path,
    template_path: str | Path | None = None,
    profile: TemplateProfile | None = None,
    refresh_fields: bool = False,
) -> Path:
    output = ensure_parent(output_path)
    template = Path(template_path) if template_path and Path(template_path).exists() else None
    if template is not None:
        profile = _profile_with_template_format_rules(profile, template)
    blocks = build_blocks(report, profile, include_cover=template is None)
    image_candidates = [Path(block.image_path) for block in blocks if block.kind == "image"]
    toc_page_numbers = report.toc_page_numbers or {}

    if template is not None:
        _write_from_template(template, output, blocks, image_candidates, profile, toc_page_numbers)
    else:
        _write_minimal_docx(output, blocks, image_candidates, profile)
    if refresh_fields:
        refresh_docx_fields(output)
    return output


def refresh_docx_fields(path: str | Path) -> bool:
    if os.name != "nt":
        return False
    target = str(Path(path).resolve())
    script = f"""
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {{
  $doc = $word.Documents.Open('{target.replace("'", "''")}')
  foreach ($field in $doc.Fields) {{ $null = $field.Update() }}
  foreach ($toc in $doc.TablesOfContents) {{ $toc.Update() }}
  $doc.Save()
  $doc.Close($false)
}} finally {{
  $word.Quit()
}}
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        return True
    except Exception:
        return False


def build_blocks(
    report: ReportData,
    profile: TemplateProfile | None = None,
    include_cover: bool = True,
) -> list[Block]:
    blocks: list[Block] = []
    body_style = _style(profile, "body", "Normal")
    if include_cover:
        blocks.append(Block("paragraph", "离散数学（一）课程实验报告", "Title"))
        blocks.append(Block("paragraph", f"课程：{report.course.name or '未填写'}", body_style))
        blocks.append(Block("paragraph", f"班级：{report.course.classroom or '未填写'}", body_style))
        blocks.append(Block("paragraph", f"完成日期：{report.generated_at[:10]}", body_style))
        blocks.append(Block("page_break"))
    blocks.append(Block("toc"))
    blocks.append(Block("page_break"))

    chapters = report.chapters or _chapters_from_submissions(report)
    for chapter in chapters:
        blocks.extend(_chapter_blocks(chapter, profile))

    blocks.append(Block("heading1", "总结与课程建议", _style(profile, "heading1", "Heading1")))
    blocks.append(Block("heading2", "课程总结", _style(profile, "heading2", "Heading2")))
    blocks.append(Block("paragraph", report.summary or "待补充：需要基于真实完成记录生成课程总结。", body_style))
    blocks.append(Block("heading2", "问题及建议", _style(profile, "heading2", "Heading2")))
    blocks.append(Block("paragraph", report.suggestions or "待补充：需要学生核验后补充课程建议。", body_style))

    return blocks


def _chapters_from_submissions(report: ReportData) -> list[ChapterReport]:
    grouped: dict[str, list[SectionDraft]] = {}
    for submission in report.submissions:
        chapter = submission.chapter or "未分类"
        for challenge in submission.challenges:
            grouped.setdefault(chapter, []).append(
                SectionDraft(
                    chapter=chapter,
                    homework_title=submission.homework_title,
                    challenge_title=challenge.challenge_title,
                    content=challenge.description or "待补充：未采集到题目说明。",
                    process="待补充：尚未生成实验过程。",
                    core_code=challenge.student_code,
                    screenshot_path=challenge.screenshot_path,
                    screenshot_caption=f"{challenge.challenge_title} 通过截图",
                    needs_attention=not challenge.screenshot_path,
                )
            )
    return [ChapterReport(title=title, sections=sections) for title, sections in grouped.items()]


def _chapter_blocks(chapter: ChapterReport, profile: TemplateProfile | None) -> list[Block]:
    body_style = _style(profile, "body", "Normal")
    blocks = [Block("heading1", chapter.title, _style(profile, "heading1", "Heading1"))]
    blocks.append(Block("heading2", "实验目的", _style(profile, "heading2", "Heading2")))
    blocks.append(Block("paragraph", chapter.purpose or "待补充：需要根据真实实验题目生成实验目的。", body_style))
    blocks.append(Block("heading2", "实验内容", _style(profile, "heading2", "Heading2")))
    blocks.append(Block("paragraph", chapter.content or "本章实验内容由下列 EduCoder 作业和关卡组成。", body_style))
    for homework_title, sections in _sections_by_homework(chapter.sections):
        blocks.append(Block("heading3", homework_title, _style(profile, "heading3", "Heading3")))
        for index, section in enumerate(sections, start=1):
            title = section.challenge_title or f"第 {index} 关"
            content = section.content or "未采集到题目说明，提交前需要人工补充。"
            blocks.append(Block("paragraph", f"（{index}）{title}。{content}", body_style))

    blocks.append(Block("heading2", "实验过程", _style(profile, "heading2", "Heading2")))
    for homework_title, sections in _sections_by_homework(chapter.sections):
        blocks.append(Block("process_heading3", homework_title, body_style))
        for index, section in enumerate(sections, start=1):
            title = section.challenge_title or f"第 {index} 关"
            thinking = section.thinking or section.process or "本关按照题目要求完成输入处理、核心判断和结果输出。"
            blocks.append(Block("paragraph", f"（{index}）{title}：{thinking}", body_style))
            if section.complexity:
                blocks.append(Block("paragraph", f"复杂度分析：{section.complexity}", body_style))
            if section.core_code:
                blocks.append(Block("paragraph", "核心代码片段：", body_style))
                blocks.append(Block("code", section.core_code, _style(profile, "code", "Code")))
            if section.screenshot_path and Path(section.screenshot_path).exists():
                blocks.append(Block("image", image_path=section.screenshot_path, caption=section.screenshot_caption))
                if section.screenshot_caption:
                    blocks.append(Block("caption", section.screenshot_caption, _style(profile, "caption", "Caption")))
            else:
                blocks.append(Block("paragraph", "通过截图需要提交前复核。", body_style))
    return blocks


def _sections_by_homework(sections: list[SectionDraft]) -> list[tuple[str, list[SectionDraft]]]:
    grouped: list[tuple[str, list[SectionDraft]]] = []
    index_by_title: dict[str, int] = {}
    for section in sections:
        title = section.homework_title or "未命名实验"
        if title not in index_by_title:
            index_by_title[title] = len(grouped)
            grouped.append((title, []))
        grouped[index_by_title[title]][1].append(section)
    return grouped


def _style(profile: TemplateProfile | None, semantic: str, fallback: str) -> str:
    if profile and semantic in profile.styles:
        return profile.styles[semantic]
    return fallback


def _write_from_template(
    template: Path,
    output: Path,
    blocks: list[Block],
    image_paths: list[Path],
    profile: TemplateProfile | None,
    toc_page_numbers: dict[str, int] | None = None,
) -> None:
    try:
        _write_from_template_with_python_docx(template, output, blocks, profile, toc_page_numbers or {})
        return
    except ImportError:
        pass

    with zipfile.ZipFile(template) as source:
        existing_rels = _read_or_default_rels(source)
        image_assets = _prepare_images(image_paths, existing_rels)
        prefix_xml = _template_front_matter(source)
        document_xml = _document_xml(blocks, image_assets, prefix_xml=prefix_xml)
        rels_xml = _relationships_xml(existing_rels, image_assets)
        content_types_xml = _content_types_with_images(source, image_assets)
        settings_xml = _settings_with_update_fields(source)

        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            written: set[str] = set()
            for info in source.infolist():
                if info.filename in {
                    "word/document.xml",
                    "word/_rels/document.xml.rels",
                    "word/settings.xml",
                    "[Content_Types].xml",
                }:
                    continue
                if info.filename in written:
                    continue
                target.writestr(info, source.read(info.filename))
                written.add(info.filename)

            target.writestr("[Content_Types].xml", content_types_xml)
            target.writestr("word/document.xml", document_xml)
            target.writestr("word/_rels/document.xml.rels", rels_xml)
            target.writestr("word/settings.xml", settings_xml)
            for asset in image_assets:
                target.write(asset.path, asset.target)


def _write_from_template_with_python_docx(
    template: Path,
    output: Path,
    blocks: list[Block],
    profile: TemplateProfile | None,
    toc_page_numbers: dict[str, int],
) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt

    doc = Document(str(template))
    _clear_template_body_after_cover(doc)
    toc_entries = _toc_entries_with_anchors(blocks)
    _append_native_toc_with_cache(doc, toc_entries, toc_page_numbers)
    _add_body_section_break(doc)

    heading_counts = [0, 0, 0]
    heading_entry_index = 0
    for block in blocks:
        if block.kind in {"toc", "page_break"}:
            continue
        if block.kind == "heading1":
            heading_counts[0] += 1
            heading_counts[1] = 0
            heading_counts[2] = 0
        elif block.kind == "heading2":
            heading_counts[1] += 1
            heading_counts[2] = 0
        elif block.kind == "heading3":
            heading_counts[2] += 1

        if block.kind == "image":
            image_path = Path(block.image_path)
            if image_path.exists():
                paragraph = doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                paragraph.add_run().add_picture(str(image_path), width=Inches(5.8))
            continue
        if block.kind == "code":
            style = _docx_style(doc, block.style or _style(profile, "code", "Code"))
            for line in (block.text.rstrip() or "待补充").splitlines():
                paragraph = doc.add_paragraph(line, style=style)
                _apply_profile_paragraph_format(paragraph, "code", block.style or _style(profile, "code", "Code"), profile)
            continue

        if block.kind == "process_heading3":
            heading_counts[2] += 1
            label = f"{heading_counts[0]}.{heading_counts[1]}.{heading_counts[2]}  {block.text}"
            paragraph = doc.add_paragraph(label, style=_docx_style(doc, _style(profile, "body", "Normal")))
            _format_process_heading(paragraph, preserve_style=False)
            continue

        style = _docx_style(doc, block.style or "Normal")
        for line in block.text.splitlines() or [""]:
            paragraph = doc.add_paragraph(line, style=style)
            _apply_profile_paragraph_format(paragraph, block.kind, block.style or "Normal", profile)
            if block.kind in {"heading1", "heading2", "heading3"} and heading_entry_index < len(toc_entries):
                entry = toc_entries[heading_entry_index]
                _add_bookmark(paragraph, entry.anchor, 1000 + heading_entry_index)
                heading_entry_index += 1
            if block.kind == "caption":
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if block.kind == "subheading":
                for run in paragraph.runs:
                    run.bold = True

    doc.save(str(output))


def _append_native_toc_with_cache(
    doc: Any,
    entries: list[TocEntry],
    toc_page_numbers: dict[str, int] | None,
) -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import qn

    body = doc._body._element
    toc_element = parse_xml(_native_toc_sdt_xml(entries, toc_page_numbers or {}))
    sect_pr = body.find(qn("w:sectPr"))
    if sect_pr is None:
        body.append(toc_element)
    else:
        body.insert(list(body).index(sect_pr), toc_element)


def _compact_toc_styles(doc: Any) -> None:
    from docx.enum.text import WD_LINE_SPACING
    from docx.shared import Pt

    settings = [
        ("TOC1", "toc 1", 10.5, True),
        ("TOC2", "toc 2", 10.0, False),
        ("TOC3", "toc 3", 9.5, False),
    ]
    for style_id, style_name, size, bold in settings:
        style = _docx_style(doc, style_id) or _docx_style(doc, style_name)
        if style is None:
            continue
        style.paragraph_format.space_before = Pt(0)
        style.paragraph_format.space_after = Pt(0)
        style.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        style.paragraph_format.line_spacing = Pt(13)
        style.font.size = Pt(size)
        style.font.bold = bold
        style.font.name = "宋体"
        style._element.rPr.rFonts.set("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}eastAsia", "宋体")


def _native_toc_sdt_xml(entries: list[TocEntry], toc_page_numbers: dict[str, int]) -> str:
    entry_xml = []
    for index, entry in enumerate(entries):
        entry_xml.append(_toc_entry_paragraph_xml(entry, str(toc_page_numbers.get(entry.number, "")), include_toc_field=index == 0))
    return (
        f'<w:sdt xmlns:w="{W_NS}" xmlns:w14="{W14_NS}">'
        "<w:sdtPr>"
        '<w:rPr><w:rFonts w:ascii="Times New Roman" w:eastAsia="宋体" '
        'w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:color w:val="auto"/>'
        '<w:kern w:val="2"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="zh-CN"/></w:rPr>'
        '<w:id w:val="-203720114"/>'
        '<w:docPartObj><w:docPartGallery w:val="Table of Contents"/><w:docPartUnique/></w:docPartObj>'
        "</w:sdtPr>"
        '<w:sdtEndPr><w:rPr><w:bCs/></w:rPr></w:sdtEndPr>'
        "<w:sdtContent>"
        '<w:p><w:pPr><w:pStyle w:val="TOC"/><w:jc w:val="center"/>'
        '<w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体" w:hint="eastAsia"/>'
        '<w:color w:val="auto"/></w:rPr></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/>'
        '<w:color w:val="auto"/><w:lang w:val="zh-CN"/></w:rPr><w:t>目</w:t></w:r>'
        '<w:r><w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体" w:hint="eastAsia"/>'
        '<w:color w:val="auto"/><w:lang w:val="zh-CN"/></w:rPr><w:t xml:space="preserve"> </w:t></w:r>'
        '<w:r><w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/>'
        '<w:color w:val="auto"/><w:lang w:val="zh-CN"/></w:rPr><w:t>录</w:t></w:r></w:p>'
        + "".join(entry_xml)
        + '<w:p><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        "</w:sdtContent></w:sdt>"
    )


def _toc_entry_paragraph_xml(entry: TocEntry, page: str, include_toc_field: bool) -> str:
    field_start = ""
    if include_toc_field:
        field_start = (
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" \\h \\z \\u </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        )
    return (
        f"<w:p>{_toc_entry_ppr_xml(entry.level)}"
        f"{field_start}"
        f'<w:hyperlink w:anchor="{entry.anchor}" w:history="1">'
        f"{_toc_text_run_xml(entry.number)}<w:r><w:tab/></w:r>{_toc_text_run_xml(entry.title)}"
        f'<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr><w:tab/></w:r>'
        f"{_toc_pageref_xml(entry.anchor, page)}"
        "</w:hyperlink></w:p>"
    )


def _toc_entry_ppr_xml(level: int) -> str:
    if level == 1:
        return (
            '<w:pPr><w:pStyle w:val="TOC1"/>'
            '<w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:eastAsiaTheme="minorEastAsia" '
            'w:hAnsiTheme="minorHAnsi" w:cstheme="minorBidi" w:hint="eastAsia"/>'
            '<w:b w:val="0"/><w:sz w:val="22"/><w:szCs w:val="24"/>'
            '<w14:ligatures w14:val="standardContextual"/></w:rPr></w:pPr>'
        )
    if level == 2:
        return (
            '<w:pPr><w:pStyle w:val="TOC2"/>'
            '<w:tabs><w:tab w:val="left" w:pos="1100"/>'
            '<w:tab w:val="right" w:leader="dot" w:pos="8296"/></w:tabs>'
            '<w:ind w:left="480"/>'
            '<w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:eastAsiaTheme="minorEastAsia" '
            'w:hAnsiTheme="minorHAnsi" w:cstheme="minorBidi" w:hint="eastAsia"/>'
            '<w:noProof/><w:sz w:val="22"/><w14:ligatures w14:val="standardContextual"/></w:rPr></w:pPr>'
        )
    return (
        '<w:pPr><w:pStyle w:val="TOC3"/>'
        '<w:tabs><w:tab w:val="left" w:pos="1760"/>'
        '<w:tab w:val="right" w:leader="dot" w:pos="8296"/></w:tabs>'
        '<w:ind w:left="960"/>'
        '<w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:eastAsiaTheme="minorEastAsia" '
        'w:hAnsiTheme="minorHAnsi" w:cstheme="minorBidi" w:hint="eastAsia"/>'
        '<w:noProof/><w:sz w:val="22"/><w14:ligatures w14:val="standardContextual"/></w:rPr></w:pPr>'
    )


def _toc_text_run_xml(text: str) -> str:
    value = escape(text, quote=False)
    return (
        '<w:r><w:rPr><w:rStyle w:val="a7"/><w:rFonts w:hint="eastAsia"/></w:rPr>'
        f"<w:t>{value}</w:t></w:r>"
    )


def _toc_pageref_xml(anchor: str, page: str) -> str:
    page_value = escape(page, quote=False)
    anchor_value = escape(anchor, quote=True)
    return (
        '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr>'
        '<w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr>'
        '<w:instrText xml:space="preserve"> </w:instrText></w:r>'
        '<w:r><w:rPr><w:webHidden/></w:rPr>'
        f'<w:instrText>PAGEREF {anchor_value} \\h</w:instrText></w:r>'
        '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr>'
        '<w:instrText xml:space="preserve"> </w:instrText></w:r>'
        '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr>'
        '<w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr>'
        f"<w:t>{page_value}</w:t></w:r>"
        '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:webHidden/></w:rPr>'
        '<w:fldChar w:fldCharType="end"/></w:r>'
    )


def _toc_entries_with_anchors(blocks: list[Block]) -> list[TocEntry]:
    return [
        TocEntry(level=level, number=number, title=title, anchor=f"_TocAuto{index:06d}")
        for index, (level, number, title) in enumerate(_toc_entries(blocks), start=1)
    ]


def _add_bookmark(paragraph: Any, name: str, bookmark_id: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bookmark_id))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bookmark_id))

    insert_at = 1 if paragraph._p.find(qn("w:pPr")) is not None else 0
    paragraph._p.insert(insert_at, start)
    paragraph._p.append(end)


def _enable_update_fields(doc: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    settings = doc.settings._element
    update = settings.find(qn("w:updateFields"))
    if update is None:
        update = OxmlElement("w:updateFields")
        settings.append(update)
    update.set(qn("w:val"), "true")


def _add_body_section_break(doc: Any) -> None:
    from docx.enum.section import WD_SECTION
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    section = doc.add_section(WD_SECTION.NEW_PAGE)
    sect_pr = section._sectPr
    pg_num_type = sect_pr.find(qn("w:pgNumType"))
    if pg_num_type is None:
        pg_num_type = OxmlElement("w:pgNumType")
        sect_pr.append(pg_num_type)
    pg_num_type.set(qn("w:start"), "1")


def _profile_with_template_format_rules(profile: TemplateProfile | None, template: Path) -> TemplateProfile | None:
    existing_rules = _paragraph_format_rules(profile)
    if existing_rules:
        return profile
    try:
        from .template import analyze_template

        template_profile = analyze_template(template)
    except Exception:
        return profile
    if profile is None:
        return template_profile
    inferred_rules = _paragraph_format_rules(template_profile)
    if not inferred_rules:
        return profile
    profile.visual_rules = {
        **profile.visual_rules,
        "paragraph_format_rules": inferred_rules,
    }
    for semantic in ["body", "code", "caption"]:
        if semantic not in profile.styles and semantic in template_profile.styles:
            profile.styles[semantic] = template_profile.styles[semantic]
    return profile


def _apply_profile_paragraph_format(
    paragraph: Any,
    kind: str,
    style_id: str,
    profile: TemplateProfile | None,
) -> None:
    rule = _format_rule_for_block(kind, style_id, profile)
    if not rule:
        return
    spacing = rule.get("spacing") if isinstance(rule.get("spacing"), dict) else {}
    indent = rule.get("indent") if isinstance(rule.get("indent"), dict) else {}
    if spacing:
        _apply_spacing_rule(paragraph, spacing)
    if indent:
        _apply_indent_rule(paragraph, indent)


def _format_rule_for_block(kind: str, style_id: str, profile: TemplateProfile | None) -> dict[str, Any]:
    rules = _paragraph_format_rules(profile)
    if not rules:
        return {}
    semantic = {
        "paragraph": "body",
        "code": "code",
        "caption": "caption",
        "heading1": "heading1",
        "heading2": "heading2",
        "heading3": "heading3",
    }.get(kind, "")
    if not semantic and profile:
        for key, value in profile.styles.items():
            if value == style_id:
                semantic = key
                break
    value = rules.get(semantic)
    return value if isinstance(value, dict) else {}


def _paragraph_format_rules(profile: TemplateProfile | None) -> dict[str, Any]:
    if profile is None or not isinstance(profile.visual_rules, dict):
        return {}
    rules = profile.visual_rules.get("paragraph_format_rules")
    return rules if isinstance(rules, dict) else {}


def _apply_spacing_rule(paragraph: Any, spacing: dict[str, Any]) -> None:
    from docx.enum.text import WD_LINE_SPACING
    from docx.shared import Pt

    paragraph_format = paragraph.paragraph_format
    line_rule = str(spacing.get("line_rule") or "")
    if line_rule == "auto" and isinstance(spacing.get("line_multiple"), (int, float)):
        paragraph_format.line_spacing = float(spacing["line_multiple"])
    elif isinstance(spacing.get("line_pt"), (int, float)):
        paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY if line_rule == "exact" else WD_LINE_SPACING.AT_LEAST
        paragraph_format.line_spacing = Pt(float(spacing["line_pt"]))
    if isinstance(spacing.get("space_before_pt"), (int, float)):
        paragraph_format.space_before = Pt(float(spacing["space_before_pt"]))
    if isinstance(spacing.get("space_after_pt"), (int, float)):
        paragraph_format.space_after = Pt(float(spacing["space_after_pt"]))


def _apply_indent_rule(paragraph: Any, indent: dict[str, Any]) -> None:
    from docx.shared import Pt

    if isinstance(indent.get("first_line_pt"), (int, float)):
        paragraph.paragraph_format.first_line_indent = Pt(float(indent["first_line_pt"]))
    elif isinstance(indent.get("first_line_chars"), (int, float)):
        paragraph.paragraph_format.first_line_indent = Pt(float(indent["first_line_chars"]) * 10.5)
    if isinstance(indent.get("left_pt"), (int, float)):
        paragraph.paragraph_format.left_indent = Pt(float(indent["left_pt"]))


def _format_process_heading(paragraph: Any, preserve_style: bool = False) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.space_before = Pt(12)
    paragraph.paragraph_format.space_after = Pt(6)
    paragraph.paragraph_format.line_spacing = 1.5
    if not preserve_style:
        paragraph.paragraph_format.first_line_indent = Pt(0)
        paragraph.paragraph_format.left_indent = Pt(0)
    for run in paragraph.runs:
        run.bold = True
        if not preserve_style:
            run.font.size = Pt(12)
            _set_run_east_asia(run, "黑体", ascii_font="Arial")


def _set_run_east_asia(run: Any, font_name: str, ascii_font: str | None = None) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ascii_name = ascii_font or font_name
    run.font.name = ascii_name
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.rFonts
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.append(r_fonts)
    r_fonts.set(qn("w:ascii"), ascii_name)
    r_fonts.set(qn("w:hAnsi"), ascii_name)
    r_fonts.set(qn("w:eastAsia"), font_name)


def _clear_template_body_after_cover(doc: Any) -> None:
    body = doc._body._element
    children = list(body)
    cutoff = len(children)
    for index, child in enumerate(children):
        local_name = child.tag.rsplit("}", 1)[-1]
        if local_name in {"bookmarkStart", "sdt"} or _looks_like_template_body_start(child):
            cutoff = index
            break
    for child in children[cutoff:]:
        if child.tag == f"{W}sectPr":
            continue
        body.remove(child)


def _append_static_toc(
    doc: Any,
    blocks: list[Block],
    profile: TemplateProfile | None,
    toc_page_numbers: dict[str, int] | None = None,
) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
    from docx.shared import Inches, Pt

    page_numbers = toc_page_numbers or {}
    title_style = _docx_style(doc, _style(profile, "body", "Normal"))
    title_para = doc.add_paragraph(style=title_style)
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_para.paragraph_format.space_before = Pt(0)
    title_para.paragraph_format.space_after = Pt(10)
    title_para.paragraph_format.line_spacing = 1
    title_run = title_para.add_run("目 录")
    title_run.bold = True
    title_run.font.size = Pt(16)
    _set_run_east_asia(title_run, "黑体")

    body_style = _docx_style(doc, _style(profile, "body", "Normal"))
    for level, number, entry_title in _toc_entries(blocks):
        page = page_numbers.get(number, "")
        paragraph = doc.add_paragraph(style=body_style)
        paragraph.paragraph_format.left_indent = Inches({1: 0.0, 2: 0.28, 3: 0.55}.get(level, 0.0))
        paragraph.paragraph_format.first_line_indent = Pt(0)
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = 1
        paragraph.paragraph_format.tab_stops.add_tab_stop(
            Inches(6.0),
            WD_TAB_ALIGNMENT.RIGHT,
            WD_TAB_LEADER.DOTS,
        )
        prefix = f"{number}    {entry_title}" if level == 1 else f"{number}    {entry_title}"
        text_run = paragraph.add_run(prefix)
        text_run.font.size = Pt(10.5 if level == 1 else 10.0)
        text_run.bold = level == 1
        _set_run_east_asia(text_run, "黑体" if level == 1 else "宋体")
        paragraph.add_run("\t")
        page_run = paragraph.add_run(str(page) if page else "")
        page_run.font.size = Pt(10.5 if level == 1 else 10.0)
        page_run.bold = level == 1
        _set_run_east_asia(page_run, "宋体")


def _toc_entries(blocks: list[Block]) -> list[tuple[int, str, str]]:
    entries: list[tuple[int, str, str]] = []
    counters = [0, 0, 0]
    for block in blocks:
        if block.kind == "heading1":
            counters[0] += 1
            counters[1] = 0
            counters[2] = 0
            entries.append((1, str(counters[0]), block.text))
        elif block.kind == "heading2":
            counters[1] += 1
            counters[2] = 0
            entries.append((2, f"{counters[0]}.{counters[1]}", block.text))
        elif block.kind == "heading3":
            counters[2] += 1
            entries.append((3, f"{counters[0]}.{counters[1]}.{counters[2]}", block.text))
    return entries


def _docx_style(doc: Any, style_id_or_name: str) -> Any:
    if not style_id_or_name:
        return None
    for style in doc.styles:
        if style.style_id == style_id_or_name or style.name == style_id_or_name:
            return style
    return None


def _template_front_matter(package: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(package.read("word/document.xml"))
    except (KeyError, ET.ParseError):
        return []
    body = root.find(f"{W}body")
    if body is None:
        return []

    prefix: list[str] = []
    for child in list(body):
        local_name = child.tag.rsplit("}", 1)[-1]
        if local_name in {"bookmarkStart", "sdt"}:
            break
        if _looks_like_template_body_start(child):
            break
        prefix.append(ET.tostring(child, encoding="unicode"))
    return prefix


def _looks_like_template_body_start(element: ET.Element) -> bool:
    text = "".join(node.text or "" for node in element.iter() if node.tag == f"{W}t")
    if any(token in text for token in ["数理逻辑", "集合、关系及函数", "总结与课程建议"]):
        return True
    style = element.find(f"{W}pPr/{W}pStyle")
    return bool(style is not None and style.attrib.get(f"{W}val") in {"1", "Heading1"})


def _settings_with_update_fields(package: zipfile.ZipFile) -> bytes:
    try:
        root = ET.fromstring(package.read("word/settings.xml"))
    except (KeyError, ET.ParseError):
        root = ET.Element(f"{W}settings")
    update = root.find(f"{W}updateFields")
    if update is None:
        update = ET.SubElement(root, f"{W}updateFields")
    update.set(f"{W}val", "true")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _write_minimal_docx(
    output: Path,
    blocks: list[Block],
    image_paths: list[Path],
    profile: TemplateProfile | None,
) -> None:
    existing_rels = ET.Element(f"{REL}Relationships")
    image_assets = _prepare_images(image_paths, existing_rels)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr("[Content_Types].xml", _minimal_content_types(image_assets))
        target.writestr("_rels/.rels", _package_rels())
        target.writestr("word/document.xml", _document_xml(blocks, image_assets))
        target.writestr("word/_rels/document.xml.rels", _relationships_xml(existing_rels, image_assets))
        target.writestr("word/styles.xml", _minimal_styles())
        for asset in image_assets:
            target.write(asset.path, asset.target)


def _document_xml(
    blocks: list[Block],
    image_assets: list[ImageAsset],
    prefix_xml: list[str] | None = None,
) -> str:
    assets_by_path = {str(asset.path): asset for asset in image_assets}
    body_parts: list[str] = list(prefix_xml or [])
    for block in blocks:
        if block.kind == "page_break":
            body_parts.append("<w:p><w:r><w:br w:type=\"page\"/></w:r></w:p>")
        elif block.kind == "toc":
            body_parts.append(_toc_xml())
        elif block.kind == "image":
            asset = assets_by_path.get(str(Path(block.image_path).resolve()))
            if asset:
                body_parts.append(_image_paragraph_xml(asset))
        elif block.kind == "code":
            body_parts.extend(_code_xml(block.text, block.style or "Code"))
        elif block.kind in {"heading1", "heading2", "heading3", "caption", "paragraph", "subheading", "process_heading3"}:
            body_parts.extend(_text_blocks(block.text, block.style or "Body", block.kind))

    body_parts.append(
        "<w:sectPr>"
        "<w:pgSz w:w=\"11906\" w:h=\"16838\"/>"
        "<w:pgMar w:top=\"1440\" w:right=\"1416\" w:bottom=\"1440\" w:left=\"1800\" "
        "w:header=\"851\" w:footer=\"992\" w:gutter=\"0\"/>"
        "<w:cols w:space=\"720\"/>"
        "<w:docGrid w:type=\"lines\" w:linePitch=\"326\"/>"
        "</w:sectPr>"
    )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{WP_NS}" '
        f'xmlns:a="{A_NS}" xmlns:pic="{PIC_NS}" xmlns:mc="{MC_NS}" '
        f'xmlns:w14="{W14_NS}" xmlns:wp14="{WP14_NS}" xmlns:wps="{WPS_NS}" '
        f'xmlns:wpg="{WPG_NS}" xmlns:o="{O_NS}" xmlns:v="{V_NS}" '
        'mc:Ignorable="w14 wp14"><w:body>'
        + "".join(body_parts)
        + "</w:body></w:document>"
    )


def _text_blocks(text: str, style: str, kind: str) -> list[str]:
    lines = text.splitlines() or [""]
    return [_paragraph_xml(line, style, kind) for line in lines]


def _paragraph_xml(text: str, style: str = "Body", kind: str = "paragraph") -> str:
    text = escape(text)
    ppr = f'<w:pPr><w:pStyle w:val="{escape(style)}"/>'
    if kind == "caption":
        ppr += '<w:jc w:val="center"/>'
    elif kind in {"subheading", "process_heading3"}:
        ppr += '<w:spacing w:before="120" w:after="80" w:line="360" w:lineRule="auto"/>'
    elif kind == "paragraph":
        ppr += '<w:spacing w:line="360" w:lineRule="auto"/><w:ind w:firstLineChars="200"/>'
    ppr += "</w:pPr>"

    run_props = ""
    if kind == "caption":
        run_props = '<w:rPr><w:rFonts w:ascii="宋体" w:eastAsia="宋体" w:hAnsi="宋体"/><w:sz w:val="21"/></w:rPr>'
    elif kind in {"subheading", "process_heading3"}:
        run_props = '<w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:b/><w:sz w:val="24"/></w:rPr>'
    elif style == "Title":
        run_props = '<w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:b/><w:sz w:val="36"/></w:rPr>'

    return f'<w:p>{ppr}<w:r>{run_props}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _toc_xml() -> str:
    return (
        _paragraph_xml("目 录", "TOC")
        + "<w:p><w:fldSimple w:instr='TOC \\o &quot;1-3&quot; \\h \\z \\u'>"
        "<w:r><w:t>目录将在 Word 中自动更新；如未更新，请右键选择“更新域”。</w:t></w:r>"
        "</w:fldSimple></w:p>"
    )


def _code_xml(text: str, style: str) -> list[str]:
    code = text.rstrip() or "待补充"
    paragraphs: list[str] = []
    for line in code.splitlines():
        paragraphs.append(
            f'<w:p><w:pPr><w:pStyle w:val="{escape(style)}"/>'
            '<w:spacing w:line="240" w:lineRule="auto"/></w:pPr>'
            '<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/>'
            '<w:sz w:val="24"/></w:rPr>'
            f'<w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>'
        )
    return paragraphs


def _image_paragraph_xml(asset: ImageAsset) -> str:
    return (
        "<w:p><w:pPr><w:jc w:val=\"center\"/></w:pPr><w:r><w:drawing>"
        f"<wp:inline distT=\"0\" distB=\"0\" distL=\"0\" distR=\"0\">"
        f"<wp:extent cx=\"{asset.cx}\" cy=\"{asset.cy}\"/>"
        f"<wp:docPr id=\"{asset.doc_pr_id}\" name=\"Picture {asset.doc_pr_id}\"/>"
        "<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect=\"1\"/>"
        "</wp:cNvGraphicFramePr><a:graphic><a:graphicData "
        "uri=\"http://schemas.openxmlformats.org/drawingml/2006/picture\">"
        "<pic:pic><pic:nvPicPr>"
        f"<pic:cNvPr id=\"{asset.doc_pr_id}\" name=\"{escape(asset.path.name)}\"/>"
        "<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill>"
        f"<a:blip r:embed=\"{asset.rel_id}\"/>"
        "<a:stretch><a:fillRect/></a:stretch></pic:blipFill>"
        "<pic:spPr><a:xfrm><a:off x=\"0\" y=\"0\"/>"
        f"<a:ext cx=\"{asset.cx}\" cy=\"{asset.cy}\"/>"
        "</a:xfrm><a:prstGeom prst=\"rect\"><a:avLst/></a:prstGeom>"
        "</pic:spPr></pic:pic></a:graphicData></a:graphic>"
        "</wp:inline></w:drawing></w:r></w:p>"
    )


def _read_or_default_rels(package: zipfile.ZipFile) -> ET.Element:
    try:
        return ET.fromstring(package.read("word/_rels/document.xml.rels"))
    except (KeyError, ET.ParseError):
        return ET.Element(f"{REL}Relationships")


def _prepare_images(image_paths: list[Path], existing_rels: ET.Element) -> list[ImageAsset]:
    existing_ids = [
        rel.attrib.get("Id", "")
        for rel in existing_rels.findall(f"{REL}Relationship")
        if rel.attrib.get("Id", "").startswith("rId")
    ]
    max_id = 0
    for rel_id in existing_ids:
        suffix = rel_id[3:]
        if suffix.isdigit():
            max_id = max(max_id, int(suffix))

    assets: list[ImageAsset] = []
    seen: set[Path] = set()
    for image_path in image_paths:
        path = image_path.resolve()
        if path in seen or not path.exists():
            continue
        seen.add(path)
        max_id += 1
        ext = path.suffix.lower().lstrip(".") or imghdr.what(path) or "png"
        content_type = _content_type_for_ext(ext)
        width, height = _image_size(path)
        cx, cy = _image_emu_size(width, height)
        assets.append(
            ImageAsset(
                path=path,
                rel_id=f"rId{max_id}",
                target=f"word/media/report_image_{len(assets) + 1}.{ext}",
                content_type=content_type,
                cx=cx,
                cy=cy,
                doc_pr_id=1000 + len(assets) + 1,
            )
        )
    return assets


def _relationships_xml(existing_rels: ET.Element, image_assets: list[ImageAsset]) -> bytes:
    root = ET.fromstring(ET.tostring(existing_rels))
    for asset in image_assets:
        rel = ET.SubElement(root, f"{REL}Relationship")
        rel.set("Id", asset.rel_id)
        rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
        rel.set("Target", asset.target.removeprefix("word/"))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _content_types_with_images(package: zipfile.ZipFile, image_assets: list[ImageAsset]) -> bytes:
    try:
        root = ET.fromstring(package.read("[Content_Types].xml"))
    except (KeyError, ET.ParseError):
        return _minimal_content_types(image_assets)

    existing_defaults = {
        item.attrib.get("Extension", "")
        for item in root.findall(f"{CONTENT}Default")
    }
    for asset in image_assets:
        ext = Path(asset.target).suffix.lower().lstrip(".")
        if ext not in existing_defaults:
            default = ET.SubElement(root, f"{CONTENT}Default")
            default.set("Extension", ext)
            default.set("ContentType", asset.content_type)
            existing_defaults.add(ext)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _minimal_content_types(image_assets: list[ImageAsset]) -> bytes:
    defaults = {
        "rels": "application/vnd.openxmlformats-package.relationships+xml",
        "xml": "application/xml",
    }
    for asset in image_assets:
        defaults[Path(asset.target).suffix.lower().lstrip(".")] = asset.content_type
    default_xml = "".join(
        f'<Default Extension="{ext}" ContentType="{ctype}"/>' for ext, ctype in sorted(defaults.items())
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{CONTENT_NS}">'
        f"{default_xml}"
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    return xml.encode("utf-8")


def _package_rels() -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{REL_NS}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    return xml.encode("utf-8")


def _minimal_styles() -> bytes:
    xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="宋体" w:eastAsia="宋体" w:hAnsi="宋体"/><w:sz w:val="24"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Title">
    <w:name w:val="Title"/>
    <w:basedOn w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:b/><w:sz w:val="36"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:outlineLvl w:val="0"/></w:pPr>
    <w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:b/><w:sz w:val="32"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:outlineLvl w:val="1"/></w:pPr>
    <w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:sz w:val="28"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading3">
    <w:name w:val="heading 3"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:outlineLvl w:val="2"/></w:pPr>
    <w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:sz w:val="24"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Code">
    <w:name w:val="Code"/>
    <w:basedOn w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="24"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Caption">
    <w:name w:val="caption"/>
    <w:basedOn w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="宋体" w:eastAsia="宋体" w:hAnsi="宋体"/><w:sz w:val="21"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="TOC">
    <w:name w:val="TOC Heading"/>
    <w:basedOn w:val="Normal"/>
    <w:rPr><w:rFonts w:ascii="黑体" w:eastAsia="黑体" w:hAnsi="黑体"/><w:b/><w:sz w:val="32"/></w:rPr>
  </w:style>
</w:styles>"""
    return xml.encode("utf-8")


def _image_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data.startswith(b"\xff\xd8"):
        index = 2
        while index < len(data) - 9:
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            index += 2
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                return int.from_bytes(data[index + 3:index + 5], "big"), int.from_bytes(data[index + 1:index + 3], "big")
            block_length = int.from_bytes(data[index:index + 2], "big")
            index += max(block_length, 2)
    return 960, 540


def _image_emu_size(width_px: int, height_px: int) -> tuple[int, int]:
    if width_px <= 0 or height_px <= 0:
        return MAX_IMAGE_WIDTH_EMU, int(MAX_IMAGE_WIDTH_EMU * 9 / 16)
    cx = int(width_px / 96 * EMU_PER_INCH)
    cy = int(height_px / 96 * EMU_PER_INCH)
    if cx > MAX_IMAGE_WIDTH_EMU:
        ratio = MAX_IMAGE_WIDTH_EMU / cx
        cx = MAX_IMAGE_WIDTH_EMU
        cy = int(cy * ratio)
    return cx, cy


def _content_type_for_ext(ext: str) -> str:
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "bmp": "image/bmp",
    }.get(ext.lower(), "application/octet-stream")
