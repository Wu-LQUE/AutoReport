from __future__ import annotations

import unittest

from reportgen.educoder.parser import parse_homework_snapshot


class EduCoderParserTests(unittest.TestCase):
    def test_parse_homework_links(self) -> None:
        html = """
        <html><body>
          <h1>离散数学编程实践</h1>
          <a href="/classrooms/abc/shixun_homework/1">推理与证明</a>
          <div>已完成 4/4</div>
          <a href="/tasks/2">图论最短路</a>
          <div>提交中 1/3</div>
        </body></html>
        """

        course, homeworks, text = parse_homework_snapshot(
            html,
            "https://www.educoder.net/classrooms/abc/shixun_homework",
        )

        self.assertIn("离散数学", course.name)
        self.assertEqual(len(homeworks), 2)
        self.assertEqual(homeworks[0].category, "数理逻辑")
        self.assertTrue(homeworks[0].completed)
        self.assertEqual(homeworks[1].category, "图论")
        self.assertIn("推理与证明", text)


if __name__ == "__main__":
    unittest.main()
