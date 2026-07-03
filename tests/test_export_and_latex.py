from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from reportgen.export import export_report, parse_formats
from reportgen.latex.render import render_report_tex
from reportgen.models import ChapterReport, CourseInfo, ReportData, SectionDraft, TemplateProfile
from reportgen.section_writer import _clean_generated_text


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lctodwAAAABJRU5ErkJggg=="
)


class ExportAndLatexTests(unittest.TestCase):
    def test_parse_formats_defaults_and_deduplicates(self) -> None:
        self.assertEqual(parse_formats(None), ["docx"])
        self.assertEqual(parse_formats("tex,pdf,tex"), ["tex", "pdf"])
        with self.assertRaises(ValueError):
            parse_formats("docx,html")

    def test_export_default_only_writes_docx(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            outputs = export_report(_sample_report(), TemplateProfile(), output_dir=root)

            self.assertEqual(list(outputs), ["docx"])
            self.assertTrue((root / "final_report.docx").exists())
            self.assertFalse((root / "final_report.tex").exists())
            self.assertFalse((root / "final_report.pdf").exists())

    def test_export_tex_does_not_force_docx(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            outputs = export_report(_sample_report(), TemplateProfile(), formats="tex", output_dir=root)

            self.assertEqual(list(outputs), ["tex"])
            self.assertTrue((root / "final_report.tex").exists())
            self.assertFalse((root / "final_report.docx").exists())

    def test_latex_escapes_text_and_keeps_code_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            screenshot = root / "pass.png"
            screenshot.write_bytes(PNG_1X1)
            report = _sample_report(screenshot)

            tex_path = render_report_tex(report, root / "final_report.tex", TemplateProfile())
            text = tex_path.read_text(encoding="utf-8")

            self.assertIn(r"A\&B\_100\%", text)
            self.assertNotIn("[TOC]", text)
            self.assertNotIn("###", text)
            self.assertNotIn("**", text)
            self.assertIn(r"\begin{Verbatim}", text)
            self.assertIn("a_b%2", text)
            self.assertIn("assets/image_001.png", text)

    def test_generated_text_cleaning_removes_markdown_residue(self) -> None:
        cleaned = _clean_generated_text("[TOC]\n### Title\n**bold**\n```python\nprint(1)\n```", 200)

        self.assertNotIn("[TOC]", cleaned)
        self.assertNotIn("###", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("```", cleaned)


def _sample_report(screenshot: Path | None = None) -> ReportData:
    section = SectionDraft(
        chapter="Logic",
        homework_title="Homework A",
        challenge_title="A&B_100%",
        content="[TOC]\n### **Use A&B_100%**",
        thinking="Check $x#1$ and {set}.",
        core_code="if a_b%2 == 0:\n    return '#'",
        screenshot_path=str(screenshot) if screenshot else "",
        screenshot_caption="A&B_100% pass image",
    )
    return ReportData(
        course=CourseInfo(name="Discrete Math", classroom="CS"),
        chapters=[
            ChapterReport(
                title="Logic",
                purpose="Practice A&B_100%.",
                content="Use sets {A} and $x#1$.",
                sections=[section],
            )
        ],
        summary="Summary with A&B_100%.",
        suggestions="Review edge cases.",
    )


if __name__ == "__main__":
    unittest.main()
