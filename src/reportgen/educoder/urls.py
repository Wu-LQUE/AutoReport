from __future__ import annotations

import re
from urllib.parse import urlparse, urlunparse


def normalize_educoder_course_url(value: str) -> str:
    raw = value.strip()
    if not raw:
        return ""
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", raw):
        raw = "https://" + raw.lstrip("/")

    parsed = urlparse(raw)
    host = parsed.netloc.lower()
    if "educoder.net" not in host:
        return raw.rstrip("/")

    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) >= 2 and parts[0] == "classrooms":
        path = f"/classrooms/{parts[1]}/shixun_homework"
        return urlunparse((parsed.scheme or "https", parsed.netloc, path, "", "", ""))

    return urlunparse(
        (
            parsed.scheme or "https",
            parsed.netloc,
            parsed.path.rstrip("/"),
            parsed.params,
            parsed.query,
            "",
        )
    )
