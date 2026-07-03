from __future__ import annotations

import unittest

from reportgen.models import ChallengeSubmission, CourseInfo, ExperimentSubmission, ReportData
from reportgen.section_writer import write_sections


class SectionWriterLlmTests(unittest.TestCase):
    def test_write_sections_requires_llm_client(self) -> None:
        with self.assertRaises(ValueError):
            write_sections(_sample_report())

    def test_write_sections_uses_required_llm_fields(self) -> None:
        report = write_sections(_sample_report(), llm_client=FakeLLMClient())

        self.assertEqual(report.chapters[0].purpose, "模型生成章节目的。")
        self.assertEqual(report.chapters[0].sections[0].thinking, "模型生成解题思路。")
        self.assertEqual(report.summary, "模型生成课程总结。")
        self.assertEqual(report.suggestions, "模型生成课程建议。")


    def test_write_sections_reports_progress(self) -> None:
        events = []

        write_sections(
            _sample_report(),
            llm_client=FakeLLMClient(),
            progress=events.append,
            llm_workers=2,
        )

        stages = [event.stage for event in events]
        self.assertIn("llm:sections", stages)
        self.assertIn("llm:chapters", stages)
        self.assertIn("llm:summary", stages)
        self.assertTrue(any(event.current == event.total == 1 for event in events if event.stage == "llm:summary"))


class FakeLLMClient:
    def complete_json(self, _system_prompt: str, user_prompt: str) -> dict[str, str]:
        if "summary" in user_prompt and "suggestions" in user_prompt:
            return {"summary": "模型生成课程总结", "suggestions": "模型生成课程建议"}
        if "章节级实验目的" in user_prompt:
            return {"purpose": "模型生成章节目的", "content": "模型生成章节内容"}
        return {
            "purpose": "模型生成小节目的",
            "content": "模型生成实验内容",
            "thinking": "模型生成解题思路",
            "process": "模型生成实验过程",
            "complexity": "模型生成复杂度",
        }


def _sample_report() -> ReportData:
    return ReportData(
        course=CourseInfo(name="离散数学"),
        submissions=[
            ExperimentSubmission(
                homework_title="推理实验",
                chapter="数理逻辑",
                challenges=[
                    ChallengeSubmission(
                        challenge_title="命题判断",
                        description="判断命题公式是否满足要求。",
                        pass_status="100%",
                        student_code="def solve():\n    return True",
                    )
                ],
            )
        ],
    )


if __name__ == "__main__":
    unittest.main()
