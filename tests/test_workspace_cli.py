from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reportgen.cli import main
from reportgen.jsonio import read_json
from reportgen.workspace import normalize_project_name


class WorkspaceCliTests(unittest.TestCase):
    def test_normalize_project_name_keeps_chinese(self) -> None:
        self.assertEqual(normalize_project_name("离散数学"), "离散数学")
        self.assertEqual(normalize_project_name("离散 数学/实验"), "离散-数学-实验")
        self.assertEqual(normalize_project_name("CON"), "CON-project")

    def test_project_create_select_and_run_tex(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            template = root / "template.docx"
            _write_minimal_template(template)

            config_output = io.StringIO()
            with redirect_stdout(config_output):
                config_code = main(
                    [
                        "--workspace",
                        str(workspace),
                        "projects",
                        "config",
                        "--educoder-username",
                        "student",
                        "--educoder-password",
                        "secret",
                        "--llm-api-key",
                        "test-key",
                        "--llm-base-url",
                        "https://llm.example/openai",
                        "--llm-model",
                        "test-model",
                    ]
                )
            self.assertEqual(config_code, 0)
            self.assertIn("educoder_password: secret", config_output.getvalue())
            self.assertIn("llm_api_key: test-key", config_output.getvalue())

            with patch("reportgen.cli.OpenAICompatibleClient", FakeLLMClient):
                create_code = main(
                    [
                        "--workspace",
                        str(workspace),
                        "projects",
                        "create",
                        "--name",
                        "Discrete Report",
                        "--template",
                        str(template),
                        "--url",
                        "https://www.educoder.net/classrooms/demo/announcement",
                        "--formats",
                        "tex",
                        "--out-dir",
                        "dist",
                    ]
                )
            self.assertEqual(create_code, 0)

            state = read_json(workspace / "workspace.json")
            self.assertEqual(state["active_project"], "Discrete-Report")
            self.assertEqual(state["credentials"]["educoder"]["username"], "student")
            self.assertEqual(state["credentials"]["educoder"]["password"], "secret")
            self.assertEqual(state["credentials"]["llm"]["api_key"], "test-key")
            self.assertEqual(state["credentials"]["llm"]["base_url"], "https://llm.example/openai")
            self.assertEqual(
                state["projects"]["Discrete-Report"]["url"],
                "https://www.educoder.net/classrooms/demo/shixun_homework",
            )
            project_root = Path(state["projects"]["Discrete-Report"]["root"])
            self.assertTrue((project_root / "project.json").exists())
            config = read_json(project_root / "project.json")
            self.assertEqual(config["url"], "https://www.educoder.net/classrooms/demo/shixun_homework")
            self.assertNotIn("password", config)
            self.assertNotIn("api_key", config)

            select_code = main(["--workspace", str(workspace), "projects", "select", "Discrete-Report"])
            self.assertEqual(select_code, 0)

            with patch("reportgen.tui.OpenAICompatibleClient", FakeLLMClient):
                run_code = main(
                    [
                        "--workspace",
                        str(workspace),
                        "projects",
                        "run",
                        "Discrete-Report",
                        "--skip-collect",
                        "--formats",
                        "tex",
                    ]
                )
            self.assertEqual(run_code, 0)
            self.assertTrue((project_root / "dist" / "final_report.tex").exists())


class FakeLLMClient:
    def __init__(self, **_: object) -> None:
        pass

    def complete_json(self, _system_prompt: str, user_prompt: str) -> dict[str, object]:
        if "DOCX 模板结构摘要" in user_prompt:
            return {
                "cover_fields": [],
                "required_chapters": ["数理逻辑", "总结与课程建议"],
                "styles": {"heading1": "Heading1"},
                "toc_rules": {"has_toc": True},
                "semantic_rules": {"chapter_aliases": {"数理逻辑": ["Template"]}},
            }
        if "summary" in user_prompt and "suggestions" in user_prompt:
            return {
                "summary": "本次实验报告由模型根据采集数据生成课程总结。",
                "suggestions": "后续需要继续复核截图和边界条件。",
            }
        if "章节级实验目的" in user_prompt:
            return {
                "purpose": "本章通过模型整理实验目的。",
                "content": "本章内容由模型根据作业数据生成。",
            }
        return {
            "purpose": "本关用于验证离散数学知识的程序实现。",
            "content": "本关根据题目要求完成判断和输出。",
            "thinking": "我先分析输入条件，再实现核心判断逻辑。",
            "process": "提交后在 EduCoder 上通过评测。",
            "complexity": "时间复杂度按输入规模线性估计。",
        }


def _write_minimal_template(path: Path) -> None:
    document_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>Template</w:t></w:r></w:p>
  </w:body>
</w:document>"""
    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
</w:styles>"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", "")
        package.writestr("word/document.xml", document_xml)
        package.writestr("word/styles.xml", styles_xml)


if __name__ == "__main__":
    unittest.main()
