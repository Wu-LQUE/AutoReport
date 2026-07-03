from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

from ..models import CourseInfo, Homework


@dataclass
class Link:
    text: str
    href: str


class TextLinkParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.text_parts: list[str] = []
        self.links: list[Link] = []
        self._current_href: str | None = None
        self._current_text: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = {key: value or "" for key, value in attrs}
        if tag in {"script", "style", "noscript"}:
            self._skip_depth += 1
        if tag == "a":
            self._current_href = attrs_dict.get("href", "")
            self._current_text = []
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip_depth:
            self._skip_depth -= 1
        if tag == "a" and self._current_href is not None:
            text = _clean("".join(self._current_text))
            if text:
                self.links.append(Link(text=text, href=urljoin(self.base_url, self._current_href)))
            self._current_href = None
            self._current_text = []
        if tag in {"p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._current_href is not None:
            self._current_text.append(data)
        self.text_parts.append(data)

    @property
    def visible_text(self) -> str:
        lines = [_clean(line) for line in "".join(self.text_parts).splitlines()]
        return "\n".join(line for line in lines if line)


def parse_homework_snapshot(html: str, url: str) -> tuple[CourseInfo, list[Homework], str]:
    parser = TextLinkParser(url)
    parser.feed(html)
    text = parser.visible_text
    course = CourseInfo(url=url, name=_guess_course_name(text), classroom=_guess_classroom(text))
    homeworks = _homeworks_from_links(parser.links, text)
    return course, homeworks, text


def _homeworks_from_links(links: list[Link], page_text: str) -> list[Homework]:
    result: list[Homework] = []
    seen: set[str] = set()
    for link in links:
        if not _looks_like_homework_link(link):
            continue
        title = _normalize_title(link.text)
        if not title or title in seen:
            continue
        seen.add(title)
        status, progress = _nearby_status(title, page_text)
        result.append(
            Homework(
                id=str(len(result) + 1),
                category=_infer_category(title),
                title=title,
                status=status,
                progress=progress,
                work_url=link.href,
                learn_url=link.href,
                raw_url=link.href,
                completed=_is_completed(status, progress),
            )
        )
    return result


def _looks_like_homework_link(link: Link) -> bool:
    href = link.href.lower()
    text = link.text.strip()
    if len(text) < 2 or len(text) > 80:
        return False
    markers = [
        "shixun",
        "homework",
        "student_work",
        "tasks/",
        "classrooms/",
        "courses/",
    ]
    return any(marker in href for marker in markers) and not any(
        noise in text for noise in ["登录", "注册", "首页", "课堂", "实训作业"]
    )


def _nearby_status(title: str, text: str) -> tuple[str, str]:
    index = text.find(title)
    if index == -1:
        return "", ""
    window = text[index:index + 500]
    status = ""
    for token in ["已完成", "已通过", "100%", "已截止", "提交中", "补交中", "未开启", "未完成"]:
        if token in window:
            status = token
            break
    progress_match = re.search(r"(\d+)\s*/\s*(\d+)", window)
    progress = progress_match.group(0).replace(" ", "") if progress_match else ""
    return status, progress


def _is_completed(status: str, progress: str) -> bool:
    if any(token in status for token in ["已完成", "已通过", "100%"]):
        return True
    match = re.fullmatch(r"(\d+)/(\d+)", progress)
    return bool(match and match.group(1) == match.group(2) and match.group(2) != "0")


def _guess_course_name(text: str) -> str:
    for line in text.splitlines()[:40]:
        if any(token in line for token in ["离散数学", "实验", "课程"]) and len(line) <= 80:
            return line
    return ""


def _guess_classroom(text: str) -> str:
    for line in text.splitlines()[:80]:
        if "班" in line and len(line) <= 60:
            return line
    return ""


def _normalize_title(text: str) -> str:
    title = _clean(text)
    title = re.sub(r"^(查看作品|开始学习|继续学习|进入实训|详情)\s*", "", title)
    return title.strip(" -_｜|")


def _infer_category(title: str) -> str:
    mapping = {
        "推理": "数理逻辑",
        "逻辑": "数理逻辑",
        "集合": "集合、关系及函数",
        "关系": "集合、关系及函数",
        "函数": "集合、关系及函数",
        "数论": "初等数论及组合数学",
        "组合": "初等数论及组合数学",
        "图": "图论",
        "树": "图论",
    }
    for key, category in mapping.items():
        if key in title:
            return category
    return ""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
