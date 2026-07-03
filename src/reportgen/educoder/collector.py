from __future__ import annotations

import json
import base64
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..jsonio import write_json
from ..models import ChallengeSubmission, EvidenceRef, ExperimentSubmission, Homework, utc_now_iso
from ..paths import artifacts
from ..progress import ProgressCallback, emit_progress
from .parser import parse_homework_snapshot
from .urls import normalize_educoder_course_url


def collect_educoder(
    course_url: str,
    artifact_root: str | Path = "artifacts",
    username: str | None = None,
    password: str | None = None,
    headless: bool = True,
    profile_dir: str | Path | None = None,
    timeout_ms: int = 60000,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    course_url = normalize_educoder_course_url(course_url)
    collect_start = time.perf_counter()
    emit_progress(progress, "collect", f"Starting EduCoder collection: {course_url}")
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright 未安装。请运行：python -m pip install -e \".[full]\" "
            "并执行 python -m playwright install chromium。"
        ) from exc

    paths = artifacts(artifact_root)
    paths.create()
    network_events: list[dict[str, Any]] = []

    with sync_playwright() as playwright:
        emit_progress(progress, "collect", "Launching browser")
        if profile_dir:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=headless,
                viewport={"width": 1440, "height": 1000},
            )
            browser = None
        else:
            browser = playwright.chromium.launch(headless=headless)
            context = browser.new_context(viewport={"width": 1440, "height": 1000})

        page = context.new_page()

        def capture_response(response: Any) -> None:
            url = response.url
            if "educoder" not in url:
                return
            content_type = response.headers.get("content-type", "")
            event: dict[str, Any] = {
                "url": url,
                "status": response.status,
                "content_type": content_type,
            }
            if "json" in content_type:
                try:
                    body = response.text()
                    if len(body) <= 2_000_000:
                        event["json"] = json.loads(body)
                except Exception:
                    event["json_error"] = "failed_to_read_json"
            network_events.append(event)

        page.on("response", capture_response)

        if username and password:
            _login_if_needed(page, username, password, timeout_ms, course_url, progress=progress)

        emit_progress(progress, "collect", "Opening homework list page")
        page_start = time.perf_counter()
        page.goto(course_url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except PlaywrightTimeoutError:
            pass
        emit_progress(
            progress,
            "collect",
            "Homework list page loaded",
            elapsed_seconds=time.perf_counter() - page_start,
        )

        html = page.content()
        screenshot = paths.screenshots / "course_homework_page.png"
        emit_progress(progress, "collect", "Capturing homework list screenshot")
        page.screenshot(path=str(screenshot), full_page=True)

        raw_html = paths.raw / "homework_list.html"
        raw_text = paths.raw / "homework_list.txt"
        raw_network = paths.raw / "homework_list_network.json"
        raw_html.write_text(html, encoding="utf-8")

        course, homeworks, visible_text = parse_homework_snapshot(html, course_url)
        dom_homeworks = _extract_homeworks_from_dom(page, course_url)
        if dom_homeworks:
            homeworks = dom_homeworks
        api_homeworks = _homeworks_from_network(network_events)
        if api_homeworks:
            homeworks = _homeworks_from_api(api_homeworks, course_url)
        emit_progress(progress, "collect", f"Parsed homework list: {len(homeworks)} item(s)")
        raw_text.write_text(visible_text, encoding="utf-8")

        captured_at = utc_now_iso()
        for homework in homeworks:
            homework.evidence.append(
                EvidenceRef(
                    kind="homework_list_page",
                    path=str(raw_html),
                    url=course_url,
                    note="由 Playwright 渲染页面解析得到。",
                    captured_at=captured_at,
                )
            )

        write_json(raw_network, network_events)
        write_json(paths.course, course.to_dict())
        write_json(paths.homeworks, [homework.to_dict() for homework in homeworks])
        submissions = _collect_submissions(page, api_homeworks, paths, progress=progress)
        write_json(paths.submissions, [submission.to_dict() for submission in submissions])

        context.close()
        if browser:
            browser.close()

    return {
        "course": course.to_dict(),
        "homework_count": len(homeworks),
        "submission_count": len(submissions),
        "raw_html": str(raw_html),
        "screenshot": str(screenshot),
        "network_events": len(network_events),
        "elapsed_seconds": round(time.perf_counter() - collect_start, 3),
    }


def _login_if_needed(
    page: Any,
    username: str,
    password: str,
    timeout_ms: int,
    target_url: str | None = None,
    progress: ProgressCallback | None = None,
) -> None:
    start = time.perf_counter()
    emit_progress(progress, "collect", "Checking EduCoder login")
    page.goto(target_url or "https://www.educoder.net/", wait_until="domcontentloaded", timeout=timeout_ms)
    page.wait_for_timeout(2500)

    login_selectors = [
        "#login",
        "text=登录",
        "text=登录 / 注册",
        "a:has-text('登录')",
        "button:has-text('登录')",
        ".login",
    ]
    for selector in login_selectors:
        locator = page.locator(selector).first
        try:
            if selector == "#login" and locator.is_visible(timeout=1200):
                break
            if locator.is_visible(timeout=1200):
                locator.click(force=True)
                page.wait_for_timeout(1500)
                break
        except Exception:
            continue

    username_selectors = [
        "#login",
        "input[name='login']",
        "input[name='username']",
        "input[name='phone']",
        "input[type='text']",
        "input[placeholder*='手机号']",
        "input[placeholder*='账号']",
    ]
    password_selectors = [
        "#password",
        "input[name='password']",
        "input[type='password']",
        "input[placeholder*='密码']",
    ]

    _fill_first(page, username_selectors, username)
    _fill_first(page, password_selectors, password)

    submit_selectors = [
        ".ant-modal button:has-text('登录')",
        "button:has-text('登录')",
        "text=登录",
        "input[type='submit']",
    ]
    for selector in submit_selectors:
        locator = page.locator(selector).first
        try:
            if locator.is_visible(timeout=1500):
                locator.click()
                page.wait_for_load_state("networkidle", timeout=timeout_ms)
                emit_progress(
                    progress,
                    "collect",
                    "EduCoder login submitted",
                    elapsed_seconds=time.perf_counter() - start,
                )
                return
        except Exception:
            continue
    emit_progress(progress, "collect", "EduCoder login form was not submitted", elapsed_seconds=time.perf_counter() - start)


def _fill_first(page: Any, selectors: list[str], value: str) -> None:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if locator.is_visible(timeout=1500):
                locator.fill(value)
                return
        except Exception:
            continue
    raise RuntimeError(f"未找到可填写的输入框：{selectors[0]}")


def _extract_homeworks_from_dom(page: Any, course_url: str) -> list[Any]:
    rows = page.evaluate(
        """() => Array.from(document.querySelectorAll('[class*="listItem"]')).map((item, index) => {
            const text = (item.innerText || item.textContent || '').trim();
            const titleNode = item.querySelector('[class*="name"]');
            const statusNode = item.querySelector('.tag-style');
            const actionNode = item.querySelector('[class*="actionIcon"]');
            const title = titleNode ? (titleNode.innerText || titleNode.textContent || '').trim() : '';
            const status = statusNode ? (statusNode.innerText || statusNode.textContent || '').trim() : '';
            const action = actionNode ? (actionNode.innerText || actionNode.textContent || '').trim() : '';
            return {index, text, title, status, action};
        }).filter(row => row.title)"""
    )
    homeworks = []
    for row in rows:
        title = row.get("title", "").strip()
        text = row.get("text", "")
        progress = _progress_from_text(text)
        start_time, end_time, resubmit_deadline = _times_from_text(text)
        item = {
            "id": str(row.get("index", len(homeworks)) + 1),
            "category": _category_for_title(title),
            "title": title,
            "status": row.get("status", ""),
            "progress": progress,
            "start_time": start_time,
            "end_time": end_time,
            "resubmit_deadline": resubmit_deadline,
            "work_url": course_url,
            "learn_url": course_url,
            "raw_url": course_url,
            "completed": _is_completed(row.get("status", ""), progress, row.get("action", "")),
            "evidence": [],
        }
        from ..models import Homework

        homeworks.append(Homework.from_dict(item))
    return homeworks


def _progress_from_text(text: str) -> str:
    import re

    match = re.search(r"(\d+)\s*/\s*(\d+)", text)
    return f"{match.group(1)}/{match.group(2)}" if match else ""


def _times_from_text(text: str) -> tuple[str, str, str]:
    import re

    time_pattern = r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?"
    times = re.findall(time_pattern, text)
    resubmit = ""
    if "补交截止时间" in text and times:
        resubmit = times[-1]
        if len(times) >= 3:
            return times[0], times[1], resubmit
    if len(times) >= 2:
        return times[0], times[1], resubmit
    return "", "", resubmit


def _is_completed(status: str, progress: str, action: str) -> bool:
    if "查看作品" in action:
        return True
    if any(token in status for token in ["已完成", "已通过", "已截止"]):
        left, _, right = progress.partition("/")
        return bool(left and left == right)
    return False


def _category_for_title(title: str) -> str:
    if "鸽巢" in title:
        return "初等数论及组合数学"
    if any(key in title for key in ["逻辑", "推理"]):
        return "数理逻辑"
    if any(key in title for key in ["集合", "关系", "函数"]):
        return "集合、关系及函数"
    if any(key in title for key in ["数论", "组合", "素数", "公因数", "除法", "模", "密码", "同余", "计数"]):
        return "初等数论及组合数学"
    if any(key in title for key in ["图", "树"]):
        return "图论"
    return ""


def _homeworks_from_network(network_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for event in reversed(network_events):
        if "homework_commons" not in event.get("url", ""):
            continue
        data = event.get("json")
        if isinstance(data, dict) and isinstance(data.get("homeworks"), list):
            return data["homeworks"]
    return []


def _homeworks_from_api(api_homeworks: list[dict[str, Any]], course_url: str) -> list[Homework]:
    result: list[Homework] = []
    for index, item in enumerate(api_homeworks, start=1):
        title = item.get("name") or item.get("shixun_name") or ""
        status = "、".join(item.get("status") or [])
        checked = item.get("checked_challenge_count") or item.get("challenge_count") or 0
        finished = item.get("finished_challenge_count") or 0
        task_url = ""
        operation = item.get("task_operation") or []
        if len(operation) >= 2:
            task_url = operation[1]
        result.append(
            Homework(
                id=str(item.get("homework_id") or index),
                category=item.get("upper_category_name") or _category_for_title(title),
                title=title,
                status=status,
                progress=f"{finished}/{checked}" if checked else "",
                start_time=item.get("publish_time") or "",
                end_time=item.get("end_time") or "",
                resubmit_deadline="" if item.get("late_time") == "--" else item.get("late_time") or "",
                work_url=_absolute_url(task_url) if task_url else course_url,
                learn_url=_absolute_url(task_url) if task_url else course_url,
                raw_url=course_url,
                completed=bool(checked and finished == checked),
            )
        )
    return result


def _collect_submissions(
    page: Any,
    api_homeworks: list[dict[str, Any]],
    paths: Any,
    progress: ProgressCallback | None = None,
) -> list[ExperimentSubmission]:
    submissions: list[ExperimentSubmission] = []
    if not api_homeworks:
        emit_progress(progress, "collect:submissions", "No API homework list found", current=0, total=0)
        return submissions

    user_login = _get_user_login(page)
    total = len(api_homeworks)
    emit_progress(progress, "collect:submissions", f"Collecting submissions for {total} homework(s)", current=0, total=total)
    for index, item in enumerate(api_homeworks, start=1):
        title = item.get("name") or item.get("shixun_name") or ""
        shixun_identifier = item.get("shixun_identifier")
        homework_id = item.get("homework_id")
        if not title or not shixun_identifier or not homework_id:
            emit_progress(
                progress,
                "collect:submissions",
                f"Skipped homework without executable metadata: {title or homework_id or index}",
                current=index,
                total=total,
            )
            continue
        start = time.perf_counter()
        emit_progress(
            progress,
            "collect:submissions",
            f"Collecting homework: {title}",
            current=index - 1,
            total=total,
        )
        try:
            challenges = _collect_homework_challenges(page, item, paths, user_login, progress=progress)
        except Exception as exc:
            raw_error = paths.raw / f"submission_error_{homework_id}.txt"
            raw_error.write_text(f"{title}\n{exc}", encoding="utf-8")
            challenges = []
        submissions.append(
            ExperimentSubmission(
                homework_title=title,
                chapter=item.get("upper_category_name") or _category_for_title(title),
                source_url=_absolute_url((item.get("task_operation") or ["", ""])[1] or ""),
                challenges=challenges,
                evidence=[
                    EvidenceRef(
                        kind="homework_api",
                        path=str(paths.raw / "homework_list_network.json"),
                        url=f"https://data.educoder.net/api/homework_commons/{homework_id}",
                        captured_at=utc_now_iso(),
                    )
                ],
            )
        )
        emit_progress(
            progress,
            "collect:submissions",
            f"Collected homework: {title} ({len(challenges)} challenge(s))",
            current=index,
            total=total,
            elapsed_seconds=time.perf_counter() - start,
        )
    return submissions


def _collect_homework_challenges(
    page: Any,
    homework: dict[str, Any],
    paths: Any,
    user_login: str,
    progress: ProgressCallback | None = None,
) -> list[ChallengeSubmission]:
    shixun_identifier = homework["shixun_identifier"]
    homework_id = homework["homework_id"]
    exec_url = f"https://data.educoder.net/api/shixuns/{shixun_identifier}/shixun_exec?homework_common_id={homework_id}"
    exec_data = _request_json(page, exec_url)
    game_identifier = exec_data.get("game_identifier")
    if not game_identifier:
        return []

    games: list[dict[str, Any]] = []
    seen: set[str] = set()
    current = game_identifier
    while current and current not in seen:
        seen.add(current)
        task_url = f"https://data.educoder.net/api/tasks/{current}"
        if user_login:
            task_url += f"?zzud={user_login}"
        task_data = _request_json(page, task_url)
        if task_data.get("status") == 404:
            break
        games.append({"identifier": current, "data": task_data})
        current = task_data.get("prev_game")

    games.reverse()
    challenges: list[ChallengeSubmission] = []
    total = len(games)
    title = homework.get("name") or homework.get("shixun_name") or ""
    if total:
        emit_progress(progress, "collect:challenges", f"Collecting challenges: {title}", current=0, total=total)
    for index, game in enumerate(games, start=1):
        identifier = game["identifier"]
        data = game["data"]
        challenge = data.get("challenge") or {}
        game_data = data.get("game") or {}
        start = time.perf_counter()
        code = _fetch_code(page, identifier, challenge, user_login)
        screenshot_path = _capture_game_screenshot(page, identifier, homework, challenge, paths)
        task_path = paths.raw / f"task_{homework_id}_{challenge.get('position', len(challenges) + 1)}.json"
        task_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        code_path = paths.raw / f"code_{homework_id}_{challenge.get('position', len(challenges) + 1)}.txt"
        code_path.write_text(code, encoding="utf-8")
        pass_status = _pass_status(game_data, data.get("test_sets") or [])
        challenges.append(
            ChallengeSubmission(
                challenge_title=challenge.get("subject") or "",
                description=challenge.get("task_pass") or "",
                student_code=code,
                pass_status=pass_status,
                score=str(game_data.get("final_score") or ""),
                screenshot_path=str(screenshot_path),
                core_concepts=[],
                evidence=[
                    EvidenceRef(kind="task_api", path=str(task_path), url=f"https://www.educoder.net/tasks/{identifier}", captured_at=utc_now_iso()),
                    EvidenceRef(kind="student_code", path=str(code_path), url=f"https://www.educoder.net/tasks/{identifier}", captured_at=utc_now_iso()),
                    EvidenceRef(kind="screenshot", path=str(screenshot_path), url=f"https://www.educoder.net/tasks/{identifier}", captured_at=utc_now_iso()),
                ],
            )
        )
        emit_progress(
            progress,
            "collect:challenges",
            f"Collected challenge: {challenge.get('subject') or identifier}",
            current=index,
            total=total,
            elapsed_seconds=time.perf_counter() - start,
        )
    return challenges


def _fetch_code(page: Any, game_identifier: str, challenge: dict[str, Any], user_login: str) -> str:
    raw_path = challenge.get("path") or ""
    code_path = raw_path.split("；")[0].split(";")[0].strip() or "main.py"
    encoded_path = quote(code_path, safe="/.")
    url = f"https://data.educoder.net/api/tasks/{game_identifier}/rep_content?path={encoded_path}&homework_common_id=&exercise_id="
    if user_login:
        url += f"&zzud={user_login}"
    data = _request_json(page, url)
    content = ((data.get("content") or {}).get("content")) or ""
    if not content:
        return ""
    try:
        return base64.b64decode(content).decode("utf-8")
    except UnicodeDecodeError:
        return base64.b64decode(content).decode("utf-8", errors="replace")


def _capture_game_screenshot(page: Any, game_identifier: str, homework: dict[str, Any], challenge: dict[str, Any], paths: Any) -> Path:
    safe_title = _safe_name(homework.get("name") or homework.get("shixun_name") or "homework")
    position = challenge.get("position") or "x"
    target = paths.screenshots / f"{homework.get('homework_id')}_{position}_{safe_title}.png"
    page.goto(f"https://www.educoder.net/tasks/{game_identifier}", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2500)
    page.screenshot(path=str(target), full_page=True)
    return target


def _request_json(page: Any, url: str) -> dict[str, Any]:
    response = page.request.get(url, headers={"Referer": page.url})
    try:
        data = response.json()
    except Exception:
        return {"status": response.status, "body": response.text()}
    return data if isinstance(data, dict) else {"data": data}


def _get_user_login(page: Any) -> str:
    data = _request_json(page, "https://data.educoder.net/api/users/get_user_info.json?course_id=aimfyw6z&school=1")
    return data.get("login") or ""


def _pass_status(game_data: dict[str, Any], test_sets: list[dict[str, Any]]) -> str:
    final_score = game_data.get("final_score")
    status = game_data.get("status")
    if final_score is not None:
        return f"{final_score}%"
    if test_sets and all(item.get("result") for item in test_sets):
        return "100%"
    if status == 2:
        return "已通过"
    return "待确认"


def _safe_name(value: str) -> str:
    value = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", value, flags=re.UNICODE).strip("_")
    return value[:40] or "item"


def _absolute_url(value: str) -> str:
    if value.startswith("http"):
        return value
    if value.startswith("/"):
        return "https://www.educoder.net" + value
    return value
