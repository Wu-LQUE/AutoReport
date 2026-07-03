from __future__ import annotations

import unittest

from reportgen.educoder.urls import normalize_educoder_course_url


class EduCoderUrlTests(unittest.TestCase):
    def test_normalize_classroom_subpages_to_homework_list(self) -> None:
        self.assertEqual(
            normalize_educoder_course_url("https://www.educoder.net/classrooms/aimfyw6z/announcement"),
            "https://www.educoder.net/classrooms/aimfyw6z/shixun_homework",
        )
        self.assertEqual(
            normalize_educoder_course_url("https://www.educoder.net/classrooms/aimfyw6z/"),
            "https://www.educoder.net/classrooms/aimfyw6z/shixun_homework",
        )
        self.assertEqual(
            normalize_educoder_course_url("www.educoder.net/classrooms/aimfyw6z/announcement?tab=1"),
            "https://www.educoder.net/classrooms/aimfyw6z/shixun_homework",
        )


if __name__ == "__main__":
    unittest.main()
