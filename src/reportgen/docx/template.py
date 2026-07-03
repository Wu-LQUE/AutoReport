from __future__ import annotations

import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..models import TemplateProfile


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
NS = {"w": W_NS}

DEFAULT_CHAPTERS = [
    "数理逻辑",
    "集合、关系及函数",
    "初等数论及组合数学",
    "图论",
    "总结与课程建议",
]

DEFAULT_FORMAT_RULES = {
    "heading1": "黑体 三号 加粗",
    "heading2": "黑体 四号",
    "heading3": "黑体 小四",
    "body": "宋体 小四 1.5倍行距 首行缩进2字符",
    "code": "Times New Roman 小四 单倍行距",
    "caption": "宋体 五号 居中",
}

LLM_TEMPLATE_SYSTEM_PROMPT = """你是 DOCX 实验报告模板语义分析助手。
你只能根据提供的 DOCX 结构摘要判断封面字段、目录位置、正文起点、章节层级和样式语义。
不要猜测未出现在摘要中的 Word 样式 ID。输出必须是 JSON，不要 Markdown。"""


def analyze_template(
    path: str | Path,
    *,
    llm_client: Any | None = None,
    require_llm: bool = False,
) -> TemplateProfile:
    template_path = Path(path)
    suffix = template_path.suffix.lower()
    if suffix == ".pdf":
        return _analyze_pdf_template(template_path)
    if suffix != ".docx":
        raise ValueError(f"unsupported template type: {template_path.suffix or template_path}")
    return _analyze_docx_template(template_path, llm_client=llm_client, require_llm=require_llm)


def _analyze_docx_template(
    template_path: Path,
    *,
    llm_client: Any | None = None,
    require_llm: bool = False,
) -> TemplateProfile:
    warnings: list[str] = []

    if not template_path.exists():
        raise FileNotFoundError(template_path)

    with zipfile.ZipFile(template_path) as package:
        text = extract_text_from_package(package)
        style_ids, style_names = extract_styles_from_package(package)
        style_format_rules = extract_style_format_rules_from_package(package)
        page_size, margins = extract_page_layout_from_package(package)
        paragraphs = extract_paragraphs_from_package(package, style_names)

    normalized_text = "".join(text.split())
    cover_fields = [
        field
        for field in ["专业", "班级", "学号", "姓名", "完成日期"]
        if field in normalized_text
    ]
    if not cover_fields:
        warnings.append("未能从模板中识别封面字段。")

    required_chapters = [chapter for chapter in DEFAULT_CHAPTERS if chapter in normalized_text]
    if not required_chapters:
        required_chapters = DEFAULT_CHAPTERS.copy()
        warnings.append("未能从模板中识别章节名，已使用默认五大章节。")

    styles = resolve_semantic_styles(style_ids)
    paragraph_format_rules = infer_paragraph_format_rules(paragraphs, styles, style_format_rules)
    for key in ["heading1", "heading2", "heading3"]:
        if key not in styles:
            warnings.append(f"未能识别 {key} 对应的 Word 样式，将使用内置样式名。")

    profile = TemplateProfile(
        template_path=str(template_path),
        source_type="docx",
        page_size=page_size,
        margins=margins,
        toc_rules={
            "native_word_toc": True,
            "levels": "1-3",
            "leader": "dot",
        },
        latex_style_rules=DEFAULT_FORMAT_RULES.copy(),
        visual_rules={
            "template_fidelity": "docx-native",
            **({"paragraph_format_rules": paragraph_format_rules} if paragraph_format_rules else {}),
        },
        semantic_rules={
            "analyzer": "ooxml",
            "paragraph_count": len(paragraphs),
        },
        cover_fields=cover_fields,
        required_chapters=required_chapters,
        styles=styles,
        style_names=style_names,
        format_rules=DEFAULT_FORMAT_RULES.copy(),
        raw_text_preview=text[:2000],
        warnings=warnings,
    )
    if llm_client is not None:
        _apply_llm_docx_semantics(
            profile,
            paragraphs=paragraphs,
            styles_by_name=style_ids,
            styles_by_id=style_names,
            llm_client=llm_client,
            require_llm=require_llm,
        )
    elif require_llm:
        raise ValueError("LLM client is required for DOCX template semantic analysis")
    return profile


def _analyze_pdf_template(template_path: Path) -> TemplateProfile:
    if not template_path.exists():
        raise FileNotFoundError(template_path)

    warnings = [
        "PDF template uses visual approximation only; provide a DOCX template for native Word styles and TOC fields."
    ]
    text = extract_pdf_text(template_path)
    page_size = extract_pdf_page_size(template_path)
    normalized_text = "".join(text.split())

    cover_fields = [
        field
        for field in ["专业", "班级", "学号", "姓名", "完成日期"]
        if field in normalized_text
    ]
    required_chapters = [chapter for chapter in DEFAULT_CHAPTERS if chapter in normalized_text]
    if not required_chapters:
        required_chapters = DEFAULT_CHAPTERS.copy()
        warnings.append("Could not infer chapter names from PDF text; using default chapter order.")
    if not page_size:
        warnings.append("Could not infer PDF page size; using A4 defaults for generated output.")

    return TemplateProfile(
        template_path=str(template_path),
        source_type="pdf",
        page_size=page_size or {"width_pt": 595.28, "height_pt": 841.89, "unit": "pt"},
        margins={"top_in": 1.0, "right_in": 1.0, "bottom_in": 1.0, "left_in": 1.0},
        toc_rules={
            "native_word_toc": False,
            "levels": "1-3",
            "leader": "dot",
            "mode": "visual-approximation",
        },
        latex_style_rules={
            "document_class": "ctexart",
            "engine": "xelatex",
            "heading1": "section",
            "heading2": "subsection",
            "heading3": "subsubsection",
        },
        visual_rules={
            "template_fidelity": "pdf-visual-approximation",
            "source": "text-and-page-size",
        },
        cover_fields=cover_fields,
        required_chapters=required_chapters,
        styles={},
        style_names={},
        format_rules=DEFAULT_FORMAT_RULES.copy(),
        raw_text_preview=text[:2000],
        warnings=warnings,
    )


def extract_text(path: str | Path) -> str:
    with zipfile.ZipFile(path) as package:
        return extract_text_from_package(package)


def extract_text_from_package(package: zipfile.ZipFile) -> str:
    try:
        document_xml = package.read("word/document.xml")
    except KeyError:
        return ""
    root = ET.fromstring(document_xml)
    paragraphs: list[str] = []
    for para in root.findall(".//w:p", NS):
        parts: list[str] = []
        for node in para.iter():
            if node.tag == f"{W}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{W}tab":
                parts.append("\t")
            elif node.tag == f"{W}br":
                parts.append("\n")
        paragraph = "".join(parts).strip()
        if paragraph:
            paragraphs.append(paragraph)
    return "\n".join(paragraphs)


def extract_paragraphs_from_package(
    package: zipfile.ZipFile,
    style_names_by_id: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    style_names_by_id = style_names_by_id or {}
    try:
        document_xml = package.read("word/document.xml")
    except KeyError:
        return []
    root = ET.fromstring(document_xml)
    paragraphs: list[dict[str, Any]] = []
    for index, para in enumerate(root.findall(".//w:p", NS)):
        text = _paragraph_text(para)
        if not text:
            continue
        style_id = ""
        outline_level: int | None = None
        p_pr = para.find("w:pPr", NS)
        if p_pr is not None:
            p_style = p_pr.find("w:pStyle", NS)
            if p_style is not None:
                style_id = p_style.attrib.get(f"{W}val", "")
            outline = p_pr.find("w:outlineLvl", NS)
            if outline is not None:
                try:
                    outline_level = int(outline.attrib.get(f"{W}val", ""))
                except ValueError:
                    outline_level = None
            spacing = _spacing_rule(p_pr.find("w:spacing", NS))
            if spacing:
                item_spacing = spacing
            else:
                item_spacing = {}
            indent = _indent_rule(p_pr.find("w:ind", NS))
            if indent:
                item_indent = indent
            else:
                item_indent = {}
        item: dict[str, Any] = {
            "index": index,
            "text": text[:500],
        }
        if style_id:
            item["style_id"] = style_id
            item["style_name"] = style_names_by_id.get(style_id, "")
        if outline_level is not None:
            item["outline_level"] = outline_level
        if p_pr is not None and item_spacing:
            item["spacing"] = item_spacing
        if p_pr is not None and item_indent:
            item["indent"] = item_indent
        paragraphs.append(item)
    return paragraphs


def _paragraph_text(para: ET.Element) -> str:
    parts: list[str] = []
    for node in para.iter():
        if node.tag == f"{W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag == f"{W}br":
            parts.append("\n")
    return "".join(parts).strip()


def extract_styles_from_package(
    package: zipfile.ZipFile,
) -> tuple[dict[str, str], dict[str, str]]:
    try:
        styles_xml = package.read("word/styles.xml")
    except KeyError:
        return {}, {}

    root = ET.fromstring(styles_xml)
    by_name: dict[str, str] = {}
    by_id: dict[str, str] = {}
    for style in root.findall(".//w:style", NS):
        style_id = style.attrib.get(f"{W}styleId", "")
        name_el = style.find("w:name", NS)
        if not style_id or name_el is None:
            continue
        name = name_el.attrib.get(f"{W}val", "")
        if not name:
            continue
        by_name[name] = style_id
        by_id[style_id] = name
    return by_name, by_id


def extract_style_format_rules_from_package(package: zipfile.ZipFile) -> dict[str, dict[str, Any]]:
    try:
        styles_xml = package.read("word/styles.xml")
    except KeyError:
        return {}

    root = ET.fromstring(styles_xml)
    result: dict[str, dict[str, Any]] = {}
    for style in root.findall(".//w:style", NS):
        style_id = style.attrib.get(f"{W}styleId", "")
        if not style_id:
            continue
        rule: dict[str, Any] = {}
        based_on = style.find("w:basedOn", NS)
        if based_on is not None:
            value = based_on.attrib.get(f"{W}val", "")
            if value:
                rule["based_on"] = value
        p_pr = style.find("w:pPr", NS)
        if p_pr is not None:
            spacing = _spacing_rule(p_pr.find("w:spacing", NS))
            if spacing:
                rule["spacing"] = spacing
            indent = _indent_rule(p_pr.find("w:ind", NS))
            if indent:
                rule["indent"] = indent
        if rule:
            result[style_id] = rule
    return result


def infer_paragraph_format_rules(
    paragraphs: list[dict[str, Any]],
    semantic_styles: dict[str, str],
    style_format_rules: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for semantic, style_id in semantic_styles.items():
        rule = _resolved_style_format_rule(style_id, style_format_rules)
        direct = _most_common_direct_paragraph_rule(paragraphs, style_id)
        rule = _merge_format_rule(rule, direct)
        public_rule = {
            key: value
            for key, value in rule.items()
            if key in {"spacing", "indent"} and isinstance(value, dict) and value
        }
        if public_rule:
            result[semantic] = public_rule
    return result


def _resolved_style_format_rule(
    style_id: str,
    style_format_rules: dict[str, dict[str, Any]],
    seen: set[str] | None = None,
) -> dict[str, Any]:
    if not style_id or style_id not in style_format_rules:
        return {}
    seen = seen or set()
    if style_id in seen:
        return {}
    seen.add(style_id)
    current = style_format_rules.get(style_id, {})
    inherited = _resolved_style_format_rule(str(current.get("based_on", "")), style_format_rules, seen)
    return _merge_format_rule(inherited, current)


def _most_common_direct_paragraph_rule(paragraphs: list[dict[str, Any]], style_id: str) -> dict[str, Any]:
    spacings = [
        item["spacing"]
        for item in paragraphs
        if item.get("style_id") == style_id and isinstance(item.get("spacing"), dict) and item["spacing"]
    ]
    indents = [
        item["indent"]
        for item in paragraphs
        if item.get("style_id") == style_id and isinstance(item.get("indent"), dict) and item["indent"]
    ]
    rule: dict[str, Any] = {}
    spacing = _most_common_dict(spacings)
    if spacing:
        rule["spacing"] = spacing
    indent = _most_common_dict(indents)
    if indent:
        rule["indent"] = indent
    return rule


def _most_common_dict(values: list[dict[str, Any]]) -> dict[str, Any]:
    if not values:
        return {}
    counter = Counter(json.dumps(value, sort_keys=True, ensure_ascii=False) for value in values)
    raw, _count = counter.most_common(1)[0]
    loaded = json.loads(raw)
    return loaded if isinstance(loaded, dict) else {}


def _merge_format_rule(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = {key: value for key, value in base.items() if key != "based_on"}
    for key, value in override.items():
        if key == "based_on":
            continue
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def _spacing_rule(spacing: ET.Element | None) -> dict[str, Any]:
    if spacing is None:
        return {}
    rule: dict[str, Any] = {}
    line = _int_attr(spacing, "line")
    line_rule = spacing.attrib.get(f"{W}lineRule", "")
    if line is not None:
        rule["line"] = line
        rule["line_rule"] = line_rule or "auto"
        if rule["line_rule"] == "auto":
            rule["line_multiple"] = round(line / 240, 3)
        else:
            rule["line_pt"] = round(line / 20, 2)
    for attr, key in [("before", "space_before_pt"), ("after", "space_after_pt")]:
        value = _int_attr(spacing, attr)
        if value is not None:
            rule[key] = round(value / 20, 2)
    return rule


def _indent_rule(indent: ET.Element | None) -> dict[str, Any]:
    if indent is None:
        return {}
    rule: dict[str, Any] = {}
    first_line_chars = _int_attr(indent, "firstLineChars")
    if first_line_chars is not None:
        rule["first_line_chars"] = round(first_line_chars / 100, 2)
    first_line = _int_attr(indent, "firstLine")
    if first_line is not None:
        rule["first_line_pt"] = round(first_line / 20, 2)
    left = _int_attr(indent, "left")
    if left is not None:
        rule["left_pt"] = round(left / 20, 2)
    return rule


def _int_attr(element: ET.Element, local_name: str) -> int | None:
    value = element.attrib.get(f"{W}{local_name}")
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def extract_page_layout_from_package(package: zipfile.ZipFile) -> tuple[dict[str, float | str], dict[str, float]]:
    try:
        root = ET.fromstring(package.read("word/document.xml"))
    except (KeyError, ET.ParseError):
        return {}, {}

    sect_pr = root.find(f".//{W}sectPr")
    if sect_pr is None:
        return {}, {}

    page_size: dict[str, float | str] = {}
    margins: dict[str, float] = {}
    pg_sz = sect_pr.find(f"{W}pgSz")
    if pg_sz is not None:
        width = _twips_to_inches(pg_sz.attrib.get(f"{W}w"))
        height = _twips_to_inches(pg_sz.attrib.get(f"{W}h"))
        if width and height:
            page_size = {"width_in": width, "height_in": height, "unit": "in"}

    pg_mar = sect_pr.find(f"{W}pgMar")
    if pg_mar is not None:
        for name in ["top", "right", "bottom", "left", "header", "footer", "gutter"]:
            value = _twips_to_inches(pg_mar.attrib.get(f"{W}{name}"))
            if value is not None:
                margins[f"{name}_in"] = value
    return page_size, margins


def _apply_llm_docx_semantics(
    profile: TemplateProfile,
    *,
    paragraphs: list[dict[str, Any]],
    styles_by_name: dict[str, str],
    styles_by_id: dict[str, str],
    llm_client: Any,
    require_llm: bool,
) -> None:
    payload = {
        "known_report_chapters": DEFAULT_CHAPTERS,
        "style_options": [
            {"style_id": style_id, "style_name": style_name}
            for style_id, style_name in sorted(styles_by_id.items())
        ][:120],
        "paragraphs": _paragraphs_for_llm(paragraphs),
        "current_profile": {
            "cover_fields": profile.cover_fields,
            "required_chapters": profile.required_chapters,
            "styles": profile.styles,
            "toc_rules": profile.toc_rules,
        },
        "expected_json_shape": {
            "cover_fields": ["模板中实际出现的封面字段标签，如 姓名、学号"],
            "required_chapters": ["报告最终应该使用的章节标题，优先使用 known_report_chapters 中的规范名"],
            "styles": {"heading1": "实际存在的 style_id 或 style_name"},
            "toc_rules": {
                "has_toc": True,
                "toc_paragraph_index": 0,
                "body_start_paragraph_index": 0,
                "levels": "1-3",
                "leader": "dot",
            },
            "semantic_rules": {
                "cover_field_aliases": {"姓名": ["学生姓名", "报告人"]},
                "chapter_aliases": {"数理逻辑": ["命题逻辑实验"]},
                "body_start_hint": "正文开始处附近的原文",
            },
        },
    }
    user_prompt = (
        "请分析以下 DOCX 模板结构摘要，输出模板语义 profile 补充信息。"
        "styles 里的值必须来自 style_options 的 style_id 或 style_name；"
        "required_chapters 优先使用 known_report_chapters 的规范章节名；"
        "不要输出未在模板摘要或 known_report_chapters 中有依据的章节。只返回 JSON。\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    try:
        data = llm_client.complete_json(LLM_TEMPLATE_SYSTEM_PROMPT, user_prompt)
    except Exception as exc:
        message = f"LLM template semantic analysis failed: {exc}"
        if require_llm:
            raise RuntimeError(message) from exc
        profile.warnings.append(message)
        profile.visual_rules["llm_semantic_analysis"] = "failed"
        return

    accepted = _validate_llm_docx_semantics(
        data,
        template_text="".join(str(item.get("text", "")) for item in paragraphs),
        paragraph_count=len(paragraphs),
        styles_by_name=styles_by_name,
        styles_by_id=styles_by_id,
    )
    if not accepted:
        message = "LLM template semantic analysis returned no usable fields."
        if require_llm:
            raise RuntimeError(message)
        profile.warnings.append(message)
        profile.visual_rules["llm_semantic_analysis"] = "rejected"
        return

    if accepted.get("cover_fields"):
        profile.cover_fields = accepted["cover_fields"]
    if accepted.get("required_chapters"):
        profile.required_chapters = accepted["required_chapters"]
    if accepted.get("styles"):
        profile.styles.update(accepted["styles"])
    if accepted.get("toc_rules"):
        profile.toc_rules.update(accepted["toc_rules"])
    profile.semantic_rules.update(
        {
            "analyzer": "ooxml+llm",
            "llm_docx_semantics": accepted,
        }
    )
    profile.visual_rules["llm_semantic_analysis"] = "accepted"


def _paragraphs_for_llm(paragraphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact: list[dict[str, Any]] = []
    for item in paragraphs[:120]:
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        out = {"index": item.get("index", len(compact)), "text": text[:220]}
        for key in ["style_id", "style_name", "outline_level"]:
            if item.get(key) not in ("", None):
                out[key] = item[key]
        compact.append(out)
    return compact


def _validate_llm_docx_semantics(
    data: dict[str, Any],
    *,
    template_text: str,
    paragraph_count: int,
    styles_by_name: dict[str, str],
    styles_by_id: dict[str, str],
) -> dict[str, Any]:
    accepted: dict[str, Any] = {}
    normalized_template_text = "".join(template_text.split())

    cover_fields = _validated_text_list(data.get("cover_fields"), max_items=20, max_chars=40)
    cover_fields = [
        field
        for field in cover_fields
        if _appears_in_template(field, normalized_template_text)
    ]
    if cover_fields:
        accepted["cover_fields"] = cover_fields

    required_chapters = _validated_text_list(data.get("required_chapters"), max_items=20, max_chars=80)
    required_chapters = [
        chapter
        for chapter in required_chapters
        if chapter in DEFAULT_CHAPTERS or _appears_in_template(chapter, normalized_template_text)
    ]
    if required_chapters:
        accepted["required_chapters"] = required_chapters

    styles = _validated_style_map(data.get("styles"), styles_by_name, styles_by_id)
    if styles:
        accepted["styles"] = styles

    toc_rules = _validated_toc_rules(data.get("toc_rules"), paragraph_count)
    if toc_rules:
        accepted["toc_rules"] = toc_rules

    semantic_rules = _validated_semantic_rules(data.get("semantic_rules"), paragraph_count)
    if semantic_rules:
        accepted["semantic_rules"] = semantic_rules
    return accepted


def _validated_text_list(value: Any, *, max_items: int, max_chars: int) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        text = _clean_template_label(item, max_chars=max_chars)
        if text and text not in result:
            result.append(text)
        if len(result) >= max_items:
            break
    return result


def _clean_template_label(value: str, *, max_chars: int) -> str:
    text = re.sub(r"[\r\n\t]+", " ", value)
    text = re.sub(r"\s+", " ", text).strip(" ：:;；-—_")
    return text[:max_chars].strip()


def _appears_in_template(label: str, normalized_template_text: str) -> bool:
    compact = "".join(label.split())
    return bool(compact and compact in normalized_template_text)


def _validated_style_map(
    value: Any,
    styles_by_name: dict[str, str],
    styles_by_id: dict[str, str],
) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    allowed_semantics = {"heading1", "heading2", "heading3", "body", "code", "caption"}
    resolved: dict[str, str] = {}
    for semantic, raw_style in value.items():
        if semantic not in allowed_semantics or not isinstance(raw_style, str):
            continue
        style_id = _resolve_style_reference(raw_style, styles_by_name, styles_by_id)
        if style_id:
            resolved[semantic] = style_id
    return resolved


def _resolve_style_reference(
    value: str,
    styles_by_name: dict[str, str],
    styles_by_id: dict[str, str],
) -> str:
    candidate = value.strip()
    if candidate in styles_by_id:
        return candidate
    normalized = _normalize_style_name(candidate)
    for name, style_id in styles_by_name.items():
        if _normalize_style_name(name) == normalized:
            return style_id
    for style_id, name in styles_by_id.items():
        if _normalize_style_name(name) == normalized:
            return style_id
    return ""


def _validated_toc_rules(value: Any, paragraph_count: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    accepted: dict[str, Any] = {}
    for key in ["has_toc", "native_word_toc"]:
        if isinstance(value.get(key), bool):
            accepted[key] = value[key]
    for key in ["levels", "leader", "body_start_hint", "toc_hint"]:
        if isinstance(value.get(key), str):
            text = _clean_template_label(value[key], max_chars=120)
            if text:
                accepted[key] = text
    for key in ["toc_paragraph_index", "body_start_paragraph_index"]:
        if isinstance(value.get(key), int) and 0 <= value[key] < max(paragraph_count, 1):
            accepted[key] = value[key]
    return accepted


def _validated_semantic_rules(value: Any, paragraph_count: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    accepted: dict[str, Any] = {}
    for key in ["cover_field_aliases", "chapter_aliases"]:
        mapping = _validated_alias_map(value.get(key))
        if mapping:
            accepted[key] = mapping
    if isinstance(value.get("body_start_hint"), str):
        hint = _clean_template_label(value["body_start_hint"], max_chars=160)
        if hint:
            accepted["body_start_hint"] = hint
    if isinstance(value.get("body_start_paragraph_index"), int) and 0 <= value["body_start_paragraph_index"] < max(paragraph_count, 1):
        accepted["body_start_paragraph_index"] = value["body_start_paragraph_index"]
    return accepted


def _validated_alias_map(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[str]] = {}
    for raw_key, raw_aliases in value.items():
        if not isinstance(raw_key, str):
            continue
        key = _clean_template_label(raw_key, max_chars=80)
        aliases = _validated_text_list(raw_aliases, max_items=12, max_chars=80)
        if key and aliases:
            result[key] = aliases
    return result


def extract_pdf_text(path: str | Path) -> str:
    target = Path(path)
    try:
        import pdfplumber  # type: ignore[import-not-found]

        with pdfplumber.open(target) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception:
        pass

    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        reader = PdfReader(str(target))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        pass

    return _extract_pdf_text_fallback(target.read_bytes())


def extract_pdf_page_size(path: str | Path) -> dict[str, float | str]:
    target = Path(path)
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        reader = PdfReader(str(target))
        if reader.pages:
            box = reader.pages[0].mediabox
            return {
                "width_pt": round(float(box.width), 2),
                "height_pt": round(float(box.height), 2),
                "unit": "pt",
            }
    except Exception:
        pass

    text = target.read_bytes().decode("latin-1", errors="ignore")
    match = re.search(
        r"/MediaBox\s*\[\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\]",
        text,
    )
    if not match:
        return {}
    x0, y0, x1, y1 = (float(item) for item in match.groups())
    return {
        "width_pt": round(abs(x1 - x0), 2),
        "height_pt": round(abs(y1 - y0), 2),
        "unit": "pt",
    }


def _extract_pdf_text_fallback(data: bytes) -> str:
    text = data.decode("latin-1", errors="ignore")
    parts = re.findall(r"\(([^()]*)\)\s*Tj", text)
    for tj_array in re.findall(r"\[(.*?)\]\s*TJ", text, flags=re.S):
        parts.extend(re.findall(r"\(([^()]*)\)", tj_array))
    return "\n".join(_pdf_unescape(part) for part in parts)


def _pdf_unescape(text: str) -> str:
    return (
        text.replace(r"\(", "(")
        .replace(r"\)", ")")
        .replace(r"\\", "\\")
        .replace(r"\n", "\n")
        .replace(r"\r", "\r")
        .replace(r"\t", "\t")
    )


def _twips_to_inches(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return round(int(value) / 1440, 3)
    except ValueError:
        return None


def resolve_semantic_styles(style_ids_by_name: dict[str, str]) -> dict[str, str]:
    normalized = {_normalize_style_name(name): style_id for name, style_id in style_ids_by_name.items()}

    semantic_aliases = {
        "heading1": ["标题1", "标题一", "heading1", "heading 1", "1"],
        "heading2": ["标题2", "标题二", "heading2", "heading 2", "2"],
        "heading3": ["标题3", "标题三", "heading3", "heading 3", "3"],
        "body": ["正文缩进", "normalindent", "论文正文", "正文", "bodytext", "normal"],
        "code": ["代码", "code", "源代码"],
        "caption": ["题注", "caption"],
    }
    resolved: dict[str, str] = {}
    for semantic, aliases in semantic_aliases.items():
        for alias in aliases:
            key = _normalize_style_name(alias)
            if key in normalized:
                resolved[semantic] = normalized[key]
                break
    return resolved


def _normalize_style_name(name: str) -> str:
    return "".join(name.lower().split())
