from __future__ import annotations

import base64
import tempfile
import unittest
import zipfile
from pathlib import Path

from reportgen.docx.render import render_report_docx
from reportgen.docx.template import analyze_template, extract_text
from reportgen.docx.validate import validate_docx
from reportgen.jsonio import save_model
from reportgen.models import (
    ChapterReport,
    CourseInfo,
    ReportData,
    SectionDraft,
    TemplateProfile,
)


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lctodwAAAABJRU5ErkJggg=="
)


class TemplateAndDocxTests(unittest.TestCase):
    def test_analyze_template_extracts_fields_and_styles(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            template = Path(temp) / "template.docx"
            _write_minimal_template(template)

            profile = analyze_template(template)
            self.assertEqual(profile.source_type, "docx")

            self.assertIn("专业", profile.cover_fields)
            self.assertIn("数理逻辑", profile.required_chapters)
            self.assertEqual(profile.styles["heading1"], "Heading1")
            self.assertEqual(profile.visual_rules["paragraph_format_rules"]["body"]["spacing"]["line_multiple"], 1.5)

    def test_analyze_template_merges_llm_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            template = Path(temp) / "template.docx"
            _write_minimal_template(template)

            profile = analyze_template(template, llm_client=FakeTemplateLLM(), require_llm=True)

            self.assertEqual(profile.semantic_rules["analyzer"], "ooxml+llm")
            self.assertEqual(profile.visual_rules["llm_semantic_analysis"], "accepted")
            self.assertIn("姓名", profile.cover_fields)
            self.assertEqual(profile.styles["heading2"], "Heading2")
            self.assertEqual(profile.toc_rules["body_start_paragraph_index"], 5)
            self.assertIn("chapter_aliases", profile.semantic_rules["llm_docx_semantics"]["semantic_rules"])

    def test_analyze_pdf_template_uses_visual_profile(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            template = Path(temp) / "template.pdf"
            _write_minimal_pdf(template)

            profile = analyze_template(template)

            self.assertEqual(profile.source_type, "pdf")
            self.assertEqual(profile.page_size["width_pt"], 612.0)
            self.assertFalse(profile.toc_rules["native_word_toc"])
            self.assertEqual(profile.visual_rules["template_fidelity"], "pdf-visual-approximation")

    def test_render_and_validate_docx(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            screenshot = root / "pass.png"
            screenshot.write_bytes(PNG_1X1)
            report = ReportData(
                course=CourseInfo(name="离散数学编程实践", classroom="计算机类"),
                chapters=[
                    ChapterReport(
                        title="数理逻辑",
                        purpose="练习命题逻辑推理。",
                        content="包含推理与证明实验。",
                        process="依据提交代码和通过截图整理。",
                        sections=[
                            SectionDraft(
                                chapter="数理逻辑",
                                homework_title="推理与证明",
                                challenge_title="构造二难推理",
                                content="验证构造二难推理形式。",
                                thinking="枚举前提组合并验证结论。",
                                core_code="def solve():\n    return True",
                                screenshot_path=str(screenshot),
                                screenshot_caption="构造二难推理 100% 通过截图",
                                evidence_paths=[str(screenshot)],
                            )
                        ],
                    )
                ],
                summary="已根据证据整理。",
                suggestions="提交前复核截图。",
            )
            profile = TemplateProfile(required_chapters=["数理逻辑", "总结与课程建议"])
            data_path = root / "normalized" / "report_data.json"
            profile_path = root / "normalized" / "template_profile.json"
            save_model(data_path, report)
            save_model(profile_path, profile)

            output = root / "final.docx"
            render_report_docx(report, output, profile=profile)
            text = extract_text(output)
            validation = validate_docx(output, data_path, profile_path)

            self.assertIn("数理逻辑", text)
            self.assertIn("构造二难推理", text)
            self.assertTrue(validation.ok, [issue.to_dict() for issue in validation.issues])


class FakeTemplateLLM:
    def complete_json(self, _system_prompt: str, _user_prompt: str) -> dict[str, object]:
        return {
            "cover_fields": ["专业", "姓名"],
            "required_chapters": ["数理逻辑", "总结与课程建议"],
            "styles": {"heading2": "heading 2"},
            "toc_rules": {"has_toc": True, "body_start_paragraph_index": 5},
            "semantic_rules": {
                "chapter_aliases": {"数理逻辑": ["命题逻辑实验"]},
                "cover_field_aliases": {"姓名": ["学生姓名", "报告人"]},
            },
        }


def _write_minimal_template(path: Path) -> None:
    document_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:pPr><w:pStyle w:val="a1"/><w:spacing w:line="360" w:lineRule="auto"/></w:pPr><w:r><w:t>Body sample</w:t></w:r></w:p>
    <w:p><w:r><w:t>专    业：</w:t></w:r></w:p>
    <w:p><w:r><w:t>班    级：</w:t></w:r></w:p>
    <w:p><w:r><w:t>学    号：</w:t></w:r></w:p>
    <w:p><w:r><w:t>姓    名：</w:t></w:r></w:p>
    <w:p><w:r><w:t>完成日期：</w:t></w:r></w:p>
    <w:p><w:r><w:t>数理逻辑</w:t></w:r></w:p>
    <w:p><w:r><w:t>集合、关系及函数</w:t></w:r></w:p>
    <w:p><w:r><w:t>总结与课程建议</w:t></w:r></w:p>
  </w:body>
</w:document>"""
    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>
  <w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/></w:style>
  <w:style w:type="paragraph" w:styleId="a1"><w:name w:val="Normal Indent"/></w:style>
  <w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
</w:styles>"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", "")
        package.writestr("word/document.xml", document_xml)
        package.writestr("word/styles.xml", styles_xml)


def _write_minimal_pdf(path: Path) -> None:
    path.write_bytes(
        b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >> endobj
4 0 obj << /Length 67 >> stream
BT /F1 12 Tf 72 720 Td (Discrete Math Template) Tj ET
endstream endobj
trailer << /Root 1 0 R >>
%%EOF
"""
    )


if __name__ == "__main__":
    unittest.main()
