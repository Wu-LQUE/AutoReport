from __future__ import annotations

import json
import re
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .evidence_images import make_pass_screenshot
from .models import ChapterReport, ChallengeSubmission, ReportData, SectionDraft
from .progress import ProgressCallback, emit_progress


CHAPTER_ORDER = [
    "数理逻辑",
    "集合、关系及函数",
    "初等数论及组合数学",
    "图论",
]

MARKDOWN_SECTION_STOPS = [
    "### 相关知识",
    "## 相关知识",
    "#### 相关知识",
    "### 编程要求",
    "## 编程要求",
    "### 测试说明",
    "## 测试说明",
    "### 评测说明",
]

LLM_SYSTEM_PROMPT = """你是离散数学课程实验报告写作助手。只能依据题面、学生代码和通过状态写作，不编造未给出的实验结果。
输出必须是 JSON，不要 Markdown，不要 [TOC]、#、**、```、反引号等标记。
写作口吻应像学生实验报告：具体、克制、可打印。不要粘贴完整代码，不要出现“完整代码见归档”这类提示。"""


def write_sections(
    report: ReportData,
    required_chapters: list[str] | None = None,
    llm_client: Any | None = None,
    progress: ProgressCallback | None = None,
    llm_workers: int = 3,
) -> ReportData:
    if llm_client is None:
        raise ValueError("LLM client is required for section generation")

    grouped: OrderedDict[str, list[SectionDraft]] = OrderedDict()
    section_tasks: list[tuple[str, SectionDraft, ChallengeSubmission]] = []
    for submission in report.submissions:
        chapter = _normalize_chapter(submission.chapter or _infer_chapter(submission.homework_title))
        for challenge in submission.challenges:
            draft = _base_draft(chapter, submission.homework_title, challenge)
            section_tasks.append((chapter, draft, challenge))

    generated_sections = _generate_section_drafts(
        section_tasks,
        llm_client,
        report,
        progress=progress,
        llm_workers=llm_workers,
    )
    for chapter, draft in generated_sections:
        grouped.setdefault(chapter, []).append(draft)

    chapters = [_chapter_report(title, sections) for title, sections in _ordered_groups(grouped)]
    merged_chapters = []
    for index, chapter in enumerate(chapters, start=1):
        start = time.perf_counter()
        emit_progress(
            progress,
            "llm:chapters",
            f"Generating chapter: {chapter.title}",
            current=index - 1,
            total=len(chapters),
        )
        merged_chapters.append(_merge_chapter_llm(chapter, llm_client, report))
        emit_progress(
            progress,
            "llm:chapters",
            f"Generated chapter: {chapter.title}",
            current=index,
            total=len(chapters),
            elapsed_seconds=time.perf_counter() - start,
        )
    chapters = merged_chapters
    existing = {chapter.title for chapter in chapters}
    for chapter in required_chapters or []:
        if chapter == "总结与课程建议" or chapter in existing:
            continue
        chapters.append(
            ChapterReport(
                title=chapter,
                purpose=f"本章未在 EduCoder 采集结果中发现对应实验记录，提交前需要人工确认是否确有作业。",
                content="本章暂无可写入的题面和关卡记录。",
                process="本章暂无可核验的提交代码、通过状态和截图证明。",
                sections=[],
            )
        )
    report.chapters = chapters
    start = time.perf_counter()
    emit_progress(progress, "llm:summary", "Generating report summary", current=0, total=1)
    _merge_report_llm(report, llm_client)
    emit_progress(
        progress,
        "llm:summary",
        "Generated report summary",
        current=1,
        total=1,
        elapsed_seconds=time.perf_counter() - start,
    )
    return report


def _generate_section_drafts(
    section_tasks: list[tuple[str, SectionDraft, ChallengeSubmission]],
    llm_client: Any,
    report: ReportData,
    *,
    progress: ProgressCallback | None,
    llm_workers: int,
) -> list[tuple[str, SectionDraft]]:
    total = len(section_tasks)
    if total == 0:
        emit_progress(progress, "llm:sections", "No challenge sections to generate", current=0, total=0)
        return []

    workers = max(1, min(int(llm_workers or 1), total))
    emit_progress(
        progress,
        "llm:sections",
        f"Generating {total} challenge sections with {workers} worker(s)",
        current=0,
        total=total,
    )

    if workers == 1:
        results: list[tuple[str, SectionDraft]] = []
        for index, (chapter, draft, challenge) in enumerate(section_tasks, start=1):
            start = time.perf_counter()
            emit_progress(
                progress,
                "llm:sections",
                f"Generating section: {draft.homework_title}/{draft.challenge_title}",
                current=index - 1,
                total=total,
            )
            results.append((chapter, _merge_llm_draft(draft, challenge, llm_client, report)))
            emit_progress(
                progress,
                "llm:sections",
                f"Generated section: {draft.homework_title}/{draft.challenge_title}",
                current=index,
                total=total,
                elapsed_seconds=time.perf_counter() - start,
            )
        return results

    ordered: list[tuple[str, SectionDraft] | None] = [None] * total
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_map = {
            executor.submit(_generate_one_section, chapter, draft, challenge, llm_client, report): (index, draft)
            for index, (chapter, draft, challenge) in enumerate(section_tasks)
        }
        for future in as_completed(future_map):
            index, draft = future_map[future]
            chapter, generated, elapsed = future.result()
            ordered[index] = (chapter, generated)
            done += 1
            emit_progress(
                progress,
                "llm:sections",
                f"Generated section: {draft.homework_title}/{draft.challenge_title}",
                current=done,
                total=total,
                elapsed_seconds=elapsed,
            )

    return [item for item in ordered if item is not None]


def _generate_one_section(
    chapter: str,
    draft: SectionDraft,
    challenge: ChallengeSubmission,
    llm_client: Any,
    report: ReportData,
) -> tuple[str, SectionDraft, float]:
    start = time.perf_counter()
    generated = _merge_llm_draft(draft, challenge, llm_client, report)
    return chapter, generated, time.perf_counter() - start


def _base_draft(chapter: str, homework_title: str, challenge: ChallengeSubmission) -> SectionDraft:
    proof_path = make_pass_screenshot(challenge.screenshot_path)
    return SectionDraft(
        chapter=chapter,
        homework_title=homework_title,
        challenge_title=challenge.challenge_title,
        purpose=_purpose(chapter, homework_title, challenge.challenge_title),
        content=_content(challenge.description, challenge.input_output),
        process=_process(challenge.pass_status, proof_path),
        thinking=_thinking(challenge.student_code, challenge.description),
        core_code=_core_code(challenge.student_code),
        complexity=_complexity_hint(challenge.student_code),
        screenshot_caption=_caption(homework_title, challenge.challenge_title, challenge.pass_status),
        screenshot_path=proof_path,
        needs_attention=not _has_pass_evidence(challenge.pass_status, proof_path),
        evidence_paths=[item.path for item in challenge.evidence if item.path],
    )


def _merge_llm_draft(
    draft: SectionDraft,
    challenge: ChallengeSubmission,
    llm_client: Any,
    report: ReportData,
) -> SectionDraft:
    payload = {
        "chapter": draft.chapter,
        "homework_title": draft.homework_title,
        "challenge_title": draft.challenge_title,
        "task_description": _task_description(challenge.description),
        "pass_status": challenge.pass_status,
        "student_code_excerpt": _code_for_prompt(challenge.student_code),
        "local_code_hint": draft.thinking,
        "local_complexity_hint": draft.complexity,
    }
    user_prompt = (
        "请根据以下 JSON 生成实验报告小节字段。"
        "字段要求：purpose 用 1 句说明本关实验目的；content 用 1-2 句概括任务；thinking 用学生角度说明解题思路；"
        "process 写提交与通过情况；complexity 可写时间/空间复杂度，无法严格判断时写保守估计。"
        "不要返回 Markdown，不要返回完整代码。只返回 JSON，字段为 purpose、content、thinking、process、complexity。\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    try:
        data = llm_client.complete_json(LLM_SYSTEM_PROMPT, user_prompt)
    except Exception as exc:  # pragma: no cover - network and provider failures are environment dependent
        raise RuntimeError(f"LLM section generation failed: {draft.homework_title}/{draft.challenge_title} ({exc})") from exc

    limits = {"purpose": 360, "content": 900, "thinking": 900, "process": 900, "complexity": 180}
    for field_name, limit in limits.items():
        value = _required_generated_text(data, field_name, f"section {draft.homework_title}/{draft.challenge_title}")
        setattr(draft, field_name, _clean_generated_text(value, limit))
    return draft


def _merge_chapter_llm(chapter: ChapterReport, llm_client: Any, report: ReportData) -> ChapterReport:
    payload = {
        "chapter": chapter.title,
        "homeworks": _unique([section.homework_title for section in chapter.sections if section.homework_title]),
        "tasks": [
            {
                "homework": section.homework_title,
                "challenge": section.challenge_title,
                "content": section.content,
                "thinking": section.thinking,
            }
            for section in chapter.sections[:18]
        ],
    }
    user_prompt = (
        "请根据以下 JSON 生成章节级实验目的和实验内容。"
        "purpose 写 1 段，像学生在报告中概括本章为什么做这些实验，要结合具体作业，不要套用“巩固相关概念并训练……”这类模板句。"
        "content 写 1 段，概括本章包含哪些实验方向和主要任务，不要逐条罗列所有关卡。"
        "只返回 JSON，字段为 purpose、content。\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    try:
        data = llm_client.complete_json(LLM_SYSTEM_PROMPT, user_prompt)
    except Exception as exc:  # pragma: no cover - network and provider failures are environment dependent
        raise RuntimeError(f"LLM chapter generation failed: {chapter.title} ({exc})") from exc

    purpose = _required_generated_text(data, "purpose", f"chapter {chapter.title}")
    content = _required_generated_text(data, "content", f"chapter {chapter.title}")
    chapter.purpose = _clean_generated_text(purpose, 520)
    chapter.content = _clean_generated_text(content, 520)
    return chapter


def _merge_report_llm(report: ReportData, llm_client: Any) -> None:
    payload = {
        "course": report.course.name,
        "chapters": [
            {
                "title": chapter.title,
                "homeworks": _unique([section.homework_title for section in chapter.sections if section.homework_title]),
                "challenge_count": len(chapter.sections),
            }
            for chapter in report.chapters
            if chapter.sections
        ],
        "total_homeworks": len(report.homeworks),
        "total_challenges": sum(len(submission.challenges) for submission in report.submissions),
    }
    user_prompt = (
        "请为课程实验报告生成最后的“课程总结”和“问题及建议”。"
        "要求：用第一人称学生口吻，真实、自然、稍微丰富一些；"
        "不要写成系统归档说明，不要出现“本报告整理了多少条记录”这种运维口吻；"
        "可以提到自己在逻辑推理、集合关系、数论组合、图论编程中的收获，也可以诚实写调试、边界条件、截图整理等不足。"
        "summary 约 220-360 字，suggestions 约 180-320 字。"
        "只返回 JSON，字段为 summary、suggestions。\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    try:
        data = llm_client.complete_json(LLM_SYSTEM_PROMPT, user_prompt)
    except Exception as exc:  # pragma: no cover - network and provider failures are environment dependent
        raise RuntimeError(f"LLM summary generation failed: {exc}") from exc

    summary = _required_generated_text(data, "summary", "report summary")
    suggestions = _required_generated_text(data, "suggestions", "report suggestions")
    report.summary = _clean_generated_text(summary, 760)
    report.suggestions = _clean_generated_text(suggestions, 680)


def _required_generated_text(data: dict[str, Any], field_name: str, context: str) -> str:
    value = data.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"LLM response missing non-empty field '{field_name}' for {context}")
    return value


def _ordered_groups(grouped: OrderedDict[str, list[SectionDraft]]) -> list[tuple[str, list[SectionDraft]]]:
    result: list[tuple[str, list[SectionDraft]]] = []
    used: set[str] = set()
    for chapter in CHAPTER_ORDER:
        if chapter in grouped:
            result.append((chapter, grouped[chapter]))
            used.add(chapter)
    for chapter, sections in grouped.items():
        if chapter not in used:
            result.append((chapter, sections))
    return result


def _chapter_report(title: str, sections: list[SectionDraft]) -> ChapterReport:
    homework_titles = _unique([section.homework_title for section in sections if section.homework_title])
    if homework_titles:
        joined = "、".join(homework_titles)
        purpose = f"本章通过“{joined}”等实验巩固{title}相关概念，并训练将离散结构转化为程序判断或计算的能力。"
        content = "本章实验内容包括：" + joined + "。"
    else:
        purpose = f"本章用于巩固{title}相关概念和编程实现方法。"
        content = "本章暂无可写入的 EduCoder 关卡记录。"
    return ChapterReport(title=title, purpose=purpose, content=content, process="", sections=sections)


def _purpose(chapter: str, homework_title: str, challenge_title: str) -> str:
    target = challenge_title or homework_title or "本实验"
    return f"通过“{target}”练习，理解{chapter or '相关章节'}知识点在程序设计中的表达方式，并验证算法实现结果。"


def _content(description: str, input_output: str) -> str:
    text = _task_description(description)
    if input_output:
        io_text = _markdown_to_plain(input_output)
        if io_text:
            text = f"{text} 输入输出要求为：{_clean(io_text, 180)}" if text else f"输入输出要求为：{_clean(io_text, 180)}"
    return text or "未采集到题目说明，提交前需要人工补充。"


def _process(pass_status: str, screenshot_path: str) -> str:
    status = pass_status or "未确认"
    if screenshot_path:
        return f"完成代码后在 EduCoder 上运行评测，页面显示测试结果为 {status}，并保存了通过截图。"
    return f"完成代码后在 EduCoder 上运行评测，当前记录的通过状态为 {status}；截图需要提交前复核。"


def _thinking(code: str, description: str) -> str:
    desc = _task_description(description)
    if not code:
        return "本关先根据题目约束确定输入、输出和判定条件，再补充程序实现。"
    hints = []
    lowered = _code_without_string_literals(code.lower())
    if any(token in lowered for token in ["satisfiable", "simplify_logic", "truth_table", "symbols"]):
        hints.append("把命题公式转化为符号表达式，再利用逻辑化简或可满足性判断验证结论")
    if any(token in lowered for token in ["for ", "while "]):
        hints.append("通过循环遍历输入数据或候选状态")
    if any(token in lowered for token in ["dfs", "bfs", "queue", "stack"]):
        hints.append("使用图遍历维护结点状态")
    if re.search(r"\b(gcd|prime|mod)\b|%", lowered):
        hints.append("围绕整除、同余或质因数关系组织计算")
    if any(token in lowered for token in ["def ", "int main", "void "]):
        hints.append("将核心判断集中在主函数或辅助函数中")
    if not hints:
        hints.append("按照题目条件组织判断和计算逻辑")
    detail = "，".join(_unique(hints[:3]))
    if desc:
        return f"本关先提取题目中的关键条件，再{detail}，最后按要求输出判断结果。"
    return f"解题时先分析输入规模和边界情况，再{detail}，最后输出符合题目格式的结果。"


def _core_code(code: str, max_lines: int = 22, max_chars: int = 1800) -> str:
    if not code:
        return ""
    lines = _trim_blank_edges([line.rstrip() for line in code.strip().splitlines()])
    marked = _begin_end_region(lines)
    if marked:
        return _format_code_selection(marked, max_lines, max_chars)

    lines = _drop_leading_boilerplate(lines)
    if not lines:
        return ""

    selected = _best_code_block(lines, max_lines)
    return _format_code_selection(selected, max_lines, max_chars)


def _complexity_hint(code: str) -> str:
    if not code:
        return ""
    lowered = _code_without_string_literals(code.lower())
    loop_count = len(re.findall(r"\b(for|while)\b", lowered))
    if any(token in lowered for token in ["dfs", "bfs", "queue"]):
        return "主要遍历结点和边，时间复杂度通常可按 O(n+m) 估计，空间复杂度与图和辅助状态数组规模相关。"
    if loop_count >= 2:
        return "代码中包含嵌套循环，时间复杂度通常与两层输入规模乘积相关；空间复杂度主要来自数组或辅助集合。"
    if loop_count == 1:
        return "主要流程包含单层遍历，时间复杂度通常可按 O(n) 估计；空间复杂度取决于保存输入或中间状态的数据结构。"
    return "主要为直接判断或公式计算，时间复杂度通常可按 O(1) 或与输入解析规模相关估计。"


def _caption(homework_title: str, challenge_title: str, pass_status: str) -> str:
    title = challenge_title or homework_title or "实验"
    status = pass_status or "通过状态"
    return f"{title} {status} 测试结果截图"


def _infer_chapter(title: str) -> str:
    mapping = {
        "逻辑": "数理逻辑",
        "推理": "数理逻辑",
        "集合": "集合、关系及函数",
        "关系": "集合、关系及函数",
        "函数": "集合、关系及函数",
        "数论": "初等数论及组合数学",
        "组合": "初等数论及组合数学",
        "图": "图论",
        "树": "图论",
    }
    for key, chapter in mapping.items():
        if key in title:
            return chapter
    return "未分类"


def _normalize_chapter(chapter: str) -> str:
    if chapter in {"集合及其运算", "关系表示及其运算", "函数"}:
        return "集合、关系及函数"
    if chapter in {"初等数论", "组合数学"}:
        return "初等数论及组合数学"
    return chapter


def _has_pass_evidence(pass_status: str, screenshot_path: str) -> bool:
    if not screenshot_path:
        return False
    if any(token in pass_status for token in ["通过", "已完成", "满分"]):
        return True
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", pass_status or "")
    return bool(match and float(match.group(1)) > 0)


def _task_description(text: str, max_chars: int = 360) -> str:
    if not text:
        return ""
    working = text.replace("\r\n", "\n")
    for marker in MARKDOWN_SECTION_STOPS:
        index = working.find(marker)
        if index >= 0:
            working = working[:index]
            break
    plain = _markdown_to_plain(working)
    plain = re.sub(r"^(任务描述|本关任务)\s*[:：]?\s*", "", plain).strip()
    task_match = re.search(r"(本关任务\s*(?:是|为|：|:)?\s*.+)", plain)
    if task_match:
        plain = task_match.group(1).strip()
        plain = re.sub(r"^本关任务\s*(?:是|为|：|:)?\s*", "", plain)
    if not plain:
        return ""
    if not plain.startswith(("本关", "本题", "给定", "要求", "在")):
        plain = "本关任务是" + plain
    return _clean(plain, max_chars)


def _markdown_to_plain(text: str) -> str:
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n")
    cleaned = re.sub(r"\[TOC\]", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"\$\$?", "", cleaned)
    cleaned = cleaned.replace("\\lbrace", "{").replace("\\rbrace", "}")
    cleaned = cleaned.replace("\\lbrack", "[").replace("\\rbrack", "]")
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line or line == "---":
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\d+[.)、]\s*", "", line)
        line = line.replace("**", "").replace("__", "")
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            lines.append(line)
    return _clean(" ".join(lines), 1200)


def _clean_generated_text(text: str, max_chars: int) -> str:
    cleaned = _markdown_to_plain(text)
    cleaned = cleaned.replace("[TOC]", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return _clean(cleaned, max_chars)


def _clean(text: str, max_chars: int) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip(" \n\t。")
    if len(cleaned) > max_chars:
        return cleaned[:max_chars].rstrip(" ，,；;") + "。"
    return cleaned + ("。" if cleaned and cleaned[-1] not in "。！？；" else "")


def _code_for_prompt(code: str, max_chars: int = 2400) -> str:
    if len(code) <= max_chars:
        return code
    return code[:max_chars]


def _drop_leading_boilerplate(lines: list[str]) -> list[str]:
    result = list(lines)
    while result:
        stripped = result[0].strip()
        if not stripped:
            result.pop(0)
            continue
        if stripped.startswith(("import ", "from ", "#include", "using namespace", "/*", "*", "*/")):
            result.pop(0)
            continue
        if stripped.startswith("//") and len(result) > 1:
            result.pop(0)
            continue
        break
    return result


def _begin_end_region(lines: list[str]) -> list[str]:
    start = -1
    end = -1
    for index, line in enumerate(lines):
        if re.search(r"\b(Begin|START)\b", line, flags=re.IGNORECASE):
            start = index + 1
            break
    if start < 0:
        return []
    for index in range(start, len(lines)):
        if re.search(r"\b(End|END)\b", lines[index]):
            end = index
            break
    region = lines[start:end if end >= 0 else len(lines)]
    return _trim_blank_edges(region)


def _format_code_selection(lines: list[str], max_lines: int, max_chars: int) -> str:
    selected = _trim_blank_edges(_drop_leading_boilerplate(list(lines)))
    selected = _trim_to_balanced_selection(selected, max_lines)
    text = "\n".join(selected).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip()
        text = "\n".join(text.splitlines()[:-1] or text.splitlines()).strip()
    return text


def _stop_at_end_marker(lines: list[str]) -> list[str]:
    result: list[str] = []
    for line in lines:
        if re.search(r"\b(End|END)\b", line):
            break
        result.append(line)
    return _trim_blank_edges(result)


def _code_without_string_literals(code: str) -> str:
    code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
    code = re.sub(r"'(?:\\.|[^'\\])*'", "''", code)
    return code


def _best_code_block(lines: list[str], max_lines: int) -> list[str]:
    function_blocks = _function_blocks(lines)
    if function_blocks:
        block = max(function_blocks, key=_score_code_lines)
        if len(block) <= max_lines:
            return block
        nested = _best_nested_block(block, max_lines)
        if nested:
            return nested
        return _best_code_window(block, max_lines)

    nested = _best_nested_block(lines, max_lines)
    if nested:
        return nested
    return _best_code_window(lines, max_lines)


def _function_blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    for index, line in enumerate(lines):
        if _looks_like_python_function(line):
            end = _python_block_end(lines, index)
            blocks.append(_trim_blank_edges(lines[index:end]))
            continue
        if not _looks_like_c_function(line):
            continue
        end = _brace_block_end(lines, index)
        if end > index:
            blocks.append(_trim_blank_edges(lines[index : end + 1]))
    return blocks


def _looks_like_python_function(line: str) -> bool:
    return bool(re.match(r"\s*def\s+\w+\s*\([^)]*\)\s*:", line))


def _looks_like_c_function(line: str) -> bool:
    stripped = line.strip()
    if not stripped or stripped.startswith(("if ", "for ", "while ", "switch ", "else", "do ")):
        return False
    if "{" not in stripped or ")" not in stripped or ";" in stripped.split("{", 1)[0]:
        return False
    return bool(re.match(r"(?:[\w:<>\*&]+\s+)+\*?\w+\s*\([^;]*\)\s*(?:const\s*)?\{", stripped))


def _python_block_end(lines: list[str], start: int) -> int:
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.strip() and len(line) - len(line.lstrip()) <= indent and not line.lstrip().startswith("#"):
            break
        end += 1
    return end


def _brace_block_end(lines: list[str], start: int) -> int:
    depth = 0
    seen_open = False
    for index in range(start, len(lines)):
        cleaned = _code_without_string_literals(lines[index])
        depth += cleaned.count("{")
        if cleaned.count("{"):
            seen_open = True
        depth -= cleaned.count("}")
        if seen_open and depth <= 0:
            return index
    return len(lines) - 1


def _best_nested_block(lines: list[str], max_lines: int) -> list[str]:
    candidates: list[list[str]] = []
    for index, line in enumerate(lines):
        if not re.search(r"\b(for|while|if|switch)\b", line) or "{" not in line:
            continue
        end = _brace_block_end(lines, index)
        block = _trim_blank_edges(lines[index : end + 1])
        if 3 <= len(block) <= max_lines:
            candidates.append(block)
    if not candidates:
        return []
    return max(candidates, key=_score_code_lines)


def _best_code_window(lines: list[str], max_lines: int) -> list[str]:
    if len(lines) <= max_lines:
        return lines
    best_score = -10**9
    best_start = 0
    for start in range(0, max(1, len(lines) - max_lines + 1)):
        window = lines[start : start + max_lines]
        score = _score_code_lines(window)
        if _starts_with_declaration_only(window):
            score -= 12
        if score > best_score:
            best_score = score
            best_start = start
    return _trim_blank_edges(lines[best_start : best_start + max_lines])


def _trim_to_balanced_selection(lines: list[str], max_lines: int) -> list[str]:
    if len(lines) <= max_lines:
        return lines
    nested = _best_nested_block(lines, max_lines)
    if nested:
        return nested
    return _best_code_window(lines, max_lines)


def _score_code_lines(lines: list[str]) -> int:
    text = "\n".join(lines)
    lowered = _code_without_string_literals(text.lower())
    score = 0
    first = lines[0].strip() if lines else ""
    name_match = re.search(r"\b([A-Za-z_]\w*)\s*\(", first)
    if name_match:
        name = name_match.group(1).lower()
        if name in {"solve", "dfs", "bfs", "check", "judge", "work", "compatible_vertex", "check_with_assigned"}:
            score += 18
        if name == "main":
            score -= 5
    score += 5 * len(re.findall(r"\b(for|while)\b", lowered))
    score += 3 * len(re.findall(r"\b(if|else if|switch)\b", lowered))
    score += 2 * len(re.findall(r"\breturn\b", lowered))
    score += 8 * len(re.findall(r"\b(satisfiable|simplify_logic|dfs|bfs|gcd|pow|mod|queue|stack)\b", lowered))
    if 5 <= len(lines) <= 18:
        score += 6
    if _starts_with_declaration_only(lines):
        score -= 10
    score -= max(0, len(lines) - 24)
    return score


def _starts_with_declaration_only(lines: list[str]) -> bool:
    meaningful = [line.strip() for line in lines if line.strip() and not line.strip().startswith("//")]
    if not meaningful:
        return False
    first = meaningful[: min(4, len(meaningful))]
    declarations = 0
    for line in first:
        if re.match(r"(?:const\s+)?(?:int|long long|double|float|char|bool|string|struct)\b", line) and "(" not in line:
            declarations += 1
    return declarations >= max(2, len(first) - 1)


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            result.append(value)
            seen.add(value)
    return result


def _trim_blank_edges(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines
