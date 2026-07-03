from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse
from typing import Any


DEFAULT_BASE_URL = ""
DEFAULT_MODEL = ""


@dataclass(frozen=True)
class LLMProviderPreset:
    key: str
    name: str
    base_url: str
    example_models: tuple[str, ...]
    note: str = ""


LLM_PROVIDER_PRESETS: tuple[LLMProviderPreset, ...] = (
    LLMProviderPreset("openai", "OpenAI", "https://api.openai.com/v1", ("gpt-4o-mini", "gpt-4.1-mini")),
    LLMProviderPreset("deepseek", "DeepSeek", "https://api.deepseek.com/v1", ("deepseek-chat", "deepseek-reasoner")),
    LLMProviderPreset("dashscope", "阿里云百炼 DashScope", "https://dashscope.aliyuncs.com/compatible-mode/v1", ("qwen-plus", "qwen-turbo")),
    LLMProviderPreset("bigmodel", "智谱 BigModel", "https://open.bigmodel.cn/api/paas/v4", ("glm-4-flash", "glm-4-plus")),
    LLMProviderPreset("moonshot", "Moonshot", "https://api.moonshot.cn/v1", ("moonshot-v1-8k", "moonshot-v1-32k")),
    LLMProviderPreset("siliconflow", "SiliconFlow", "https://api.siliconflow.cn/v1", ("deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-72B-Instruct")),
    LLMProviderPreset("ppio", "PPIO", "https://api.ppio.com/openai/v1", ("deepseek/deepseek-v4-pro",)),
    LLMProviderPreset("gemini-openai", "Google Gemini OpenAI compatibility", "https://generativelanguage.googleapis.com/v1beta/openai", ("gemini-1.5-flash",)),
)


@dataclass
class OpenAICompatibleClient:
    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout: int = 120

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        content = self.complete(system_prompt, user_prompt)
        data = _extract_json_object(content)
        if not isinstance(data, dict):
            raise ValueError("LLM response is not a JSON object")
        return data

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if not self.api_key:
            raise ValueError("missing API key")
        if not self.model:
            raise ValueError("missing model")
        url = chat_completions_url(self.base_url)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        try:
            body = _post_json(url, payload, api_key=self.api_key, timeout=self.timeout)
        except LLMHTTPError as exc:
            if _should_retry_without_response_format(exc):
                fallback_payload = dict(payload)
                fallback_payload.pop("response_format", None)
                try:
                    body = _post_json(url, fallback_payload, api_key=self.api_key, timeout=self.timeout)
                except LLMHTTPError as retry_exc:
                    raise RuntimeError(str(retry_exc)) from retry_exc
            else:
                raise RuntimeError(str(exc)) from exc
        data = json.loads(body)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("LLM response has no choices")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if not content:
            raise RuntimeError("LLM response is empty")
        return content


class LLMHTTPError(RuntimeError):
    def __init__(self, code: int, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"LLM HTTP {code}: {detail[:300]}")


def chat_completions_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    if not base:
        raise ValueError("missing LLM base URL")
    lowered = base.lower()
    if lowered.endswith("/chat/completions"):
        return base

    parsed = urlparse(base)
    path = parsed.path.rstrip("/").lower()
    if re.search(r"/v\d+(?:beta)?$", path):
        return base + "/chat/completions"
    if re.search(r"/v\d+(?:beta)?/openai$", path):
        return base + "/chat/completions"
    if re.search(r"/compatible-mode/v\d+$", path):
        return base + "/chat/completions"
    if re.search(r"/api/paas/v\d+$", path):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def provider_preset_lines() -> list[str]:
    lines: list[str] = []
    for preset in LLM_PROVIDER_PRESETS:
        models = ", ".join(preset.example_models)
        note = f" ({preset.note})" if preset.note else ""
        lines.append(f"{preset.key}: {preset.name}\n  base_url: {preset.base_url}\n  model examples: {models}{note}")
    return lines


def _post_json(url: str, payload: dict[str, Any], *, api_key: str, timeout: int) -> str:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise LLMHTTPError(exc.code, detail) from exc


def _should_retry_without_response_format(exc: LLMHTTPError) -> bool:
    detail = exc.detail.lower()
    return exc.code in {400, 422} and "response_format" in detail


def _extract_json_object(content: str) -> Any:
    text = content.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise
