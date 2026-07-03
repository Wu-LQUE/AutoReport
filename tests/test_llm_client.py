from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout

from reportgen.cli import main
from reportgen.llm.client import chat_completions_url


class LlmClientTests(unittest.TestCase):
    def test_chat_completions_url_accepts_common_base_urls(self) -> None:
        cases = {
            "https://api.openai.com": "https://api.openai.com/v1/chat/completions",
            "https://api.openai.com/v1": "https://api.openai.com/v1/chat/completions",
            "https://api.openai.com/v1/chat/completions": "https://api.openai.com/v1/chat/completions",
            "https://api.ppio.com/openai": "https://api.ppio.com/openai/v1/chat/completions",
            "https://api.ppio.com/openai/v1": "https://api.ppio.com/openai/v1/chat/completions",
            "https://dashscope.aliyuncs.com/compatible-mode/v1": (
                "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
            ),
            "https://open.bigmodel.cn/api/paas/v4": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
            "https://generativelanguage.googleapis.com/v1beta/openai": (
                "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
            ),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(chat_completions_url(raw), expected)

    def test_llm_presets_command_prints_provider_examples(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["llm-presets"])
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("OpenAI-compatible", text)
        self.assertIn("https://api.openai.com/v1", text)
        self.assertIn("https://dashscope.aliyuncs.com/compatible-mode/v1", text)


if __name__ == "__main__":
    unittest.main()
