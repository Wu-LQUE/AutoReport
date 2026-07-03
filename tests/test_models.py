from __future__ import annotations

import unittest

from reportgen.models import (
    ChallengeSubmission,
    CourseInfo,
    ExperimentSubmission,
    ReportData,
    TemplateProfile,
)


class ModelTests(unittest.TestCase):
    def test_nested_roundtrip(self) -> None:
        report = ReportData(
            course=CourseInfo(name="离散数学"),
            submissions=[
                ExperimentSubmission(
                    homework_title="推理与证明",
                    chapter="数理逻辑",
                    challenges=[
                        ChallengeSubmission(
                            challenge_title="构造二难推理",
                            pass_status="100%",
                        )
                    ],
                )
            ],
        )

        restored = ReportData.from_dict(report.to_dict())

        self.assertIsInstance(restored.course, CourseInfo)
        self.assertIsInstance(restored.submissions[0], ExperimentSubmission)
        self.assertIsInstance(restored.submissions[0].challenges[0], ChallengeSubmission)
        self.assertEqual(restored.submissions[0].challenges[0].pass_status, "100%")

    def test_template_profile_extended_fields_roundtrip(self) -> None:
        profile = TemplateProfile(
            template_path="template.pdf",
            source_type="pdf",
            page_size={"width_pt": 612, "height_pt": 792},
            margins={"top_in": 1.0},
            toc_rules={"native_word_toc": False},
            latex_style_rules={"engine": "xelatex"},
            visual_rules={"template_fidelity": "pdf-visual-approximation"},
        )

        restored = TemplateProfile.from_dict(profile.to_dict())

        self.assertEqual(restored.source_type, "pdf")
        self.assertEqual(restored.page_size["width_pt"], 612)
        self.assertFalse(restored.toc_rules["native_word_toc"])


if __name__ == "__main__":
    unittest.main()
