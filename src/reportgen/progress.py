from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class ProgressEvent:
    stage: str
    message: str
    current: int | None = None
    total: int | None = None
    elapsed_seconds: float | None = None


ProgressCallback = Callable[[ProgressEvent], None]


def emit_progress(
    progress: ProgressCallback | None,
    stage: str,
    message: str,
    *,
    current: int | None = None,
    total: int | None = None,
    elapsed_seconds: float | None = None,
) -> None:
    if progress is None:
        return
    progress(
        ProgressEvent(
            stage=stage,
            message=message,
            current=current,
            total=total,
            elapsed_seconds=elapsed_seconds,
        )
    )


class ConsoleProgress:
    def __call__(self, event: ProgressEvent) -> None:
        parts = [f"[{event.stage}]"]
        if event.total:
            parts.append(f"{_bar(event.current or 0, event.total)} {event.current or 0}/{event.total}")
        parts.append(event.message)
        if event.elapsed_seconds is not None:
            parts.append(f"({event.elapsed_seconds:.1f}s)")
        print(" ".join(parts), flush=True)


def _bar(current: int, total: int, width: int = 18) -> str:
    if total <= 0:
        return "[" + "." * width + "]"
    done = max(0, min(width, round(width * current / total)))
    return "[" + "#" * done + "." * (width - done) + "]"
